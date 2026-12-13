"""把各段提交到 RunningHub 的数字人应用，按会员并发数并行；有完整的重试与断点续跑。

  python run_avatar.py --workdir <项目目录>                  # 只做检查和预览，不联网、不花钱
  python run_avatar.py --workdir <项目目录> --voice-approved "用户试听后回复的原话" --yes   # 上传文件并提交（会产生费用）
  python run_avatar.py --workdir <项目目录> --yes --only 2   # 只重跑第 2 段，其余沿用已有结果
  python run_avatar.py --workdir <项目目录> --yes --all      # 全部重跑（旧片段都会收进历史，不会丢）

配音试听确认（写在代码里）：第一次提交前，--yes 必须带 --voice-approved，内容是用户试听配音后在对话里回复的原话
（例如“配音可以”；用户一开始就说过“配音不用给我听，直接做”也算，填那句话）。用户还没回复就停下等，不能自己编。
这句话和当时 out/merged.wav 的指纹记进 <项目目录>/voice_review.json；配音没变时之后重跑某几段不用再给，
配音重新合成过（换了语气、改了文案……），旧的确认作废，要请用户再听一次。

历史版本：重跑某段之前，它现在的片段会自动收进 avatar/takes/seg_NN/（连同当时的种子、工作流版本、提示词），
不会被覆盖。想换回以前的版本用 takes.py。
工作流版本：每段都记下提交时的工作流版本标签（check_setup.py --set-workflow 设置）。用户改过云端工作流就先记一个，
同一条片子里混用不同工作流版本生成的片段时，预览会提示。

随机种子：当前应用未开放 --seed。以下种子兼容逻辑仅用于原应用历史项目。

并发数 = min(段数, 会员档位对应并发)，档位用 check_setup.py --set-plan 记录；没记录按 1 路。
超出并发的段在本地排队。实例默认 default；ultra 需要显式 --instance ultra，本技能不会自行升级。

重试与续跑（每一层各管各的，避免重复计费）：
  * 上传、下载：各自重试 3 次（2/4/8 秒退避）。云端已成功时，下载失败只重下，**绝不重新提交**。
  * 提交：遇到明确的并发/排队/限流类拒绝（含 HTTP 429）就等 20 秒再提交，最多 12 次。
  * 轮询：连接错误容忍约 3 分钟；超时（--timeout-min）后**不重新提交**，任务号保留在 result.json 的 pending 里，
    再次运行本脚本会继续等同一个任务。
  * 任务失败：先判断类型。余额不足、参数/权限错误这类重试也没用，直接停下并报告；其余（含显存不足的 805）
    退避 15 秒后重提交，最多 --retries 次（默认 1，失败任务不计费）。
  * 任务号一提交就写入 result.json 的 pending；脚本被中断后重跑，会先续上这些任务，不会全部重新提交。
"""
import argparse
import json
import os
import random
import re
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import _cli  # noqa: E402
import _util  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C
import takes as TK

lock = threading.Lock()
NON_RETRYABLE = re.compile(r"余额不足|余额|欠费|RH币不足|insufficient|balance|arrears|参数错误|invalid ?param|未授权|无权限|unauthorized|forbidden", re.I)
RATE_LIMIT_WORDS = ("并发", "排队", "队列", "限流", "concurr", "queue", "limit", "频繁")


def log(msg):
    with lock:
        print(time.strftime("%H:%M:%S"), msg, flush=True)


class State:
    """result.json：results（已完成）、errors、pending（已提交未完成的任务号）、seeds（每段用的随机种子）。每次变化立即落盘。"""

    def __init__(self, path):
        self.path, self.lk = path, threading.Lock()
        self.d = {"results": {}, "errors": {}, "pending": {}, "seeds": {}}
        if os.path.isfile(path):
            self.d.update(json.load(open(path, encoding="utf-8")))
            for k in ("results", "errors", "pending", "seeds"):
                self.d.setdefault(k, {})

    def _save(self):
        json.dump(self.d, open(self.path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    def set(self, section, i, value):
        with self.lk:
            self.d[section][str(i)] = value
            self._save()

    def drop(self, section, i):
        with self.lk:
            self.d[section].pop(str(i), None)
            self._save()

    def get(self, section, i):
        return self.d[section].get(str(i))


def with_retry(fn, what, tries=3, base=2.0):
    last = None
    for k in range(tries):
        try:
            return fn()
        except PermissionError:
            raise
        except Exception as e:
            last = e
            if k < tries - 1:
                wait = base * (2 ** k)
                log("%s失败（%s），%.0f 秒后重试（%d/%d）" % (what, str(e)[:80], wait, k + 1, tries - 1))
                time.sleep(wait)
    raise RuntimeError("%s重试 %d 次仍失败：%s" % (what, tries, last))


def submit(i, body, key, wait_min=30, application=None):
    """提交；并发名额被占满、排队中被拒时耐心重试（20 秒起，逐步拉长到 60 秒），最多等 wait_min 分钟。"""
    t0, wait = time.time(), 20
    while True:
        st, r = C.http_json("%s/run/ai-app/%s" % (C.BASE, application or C.app_id()), body, key)
        task = r.get("taskId")
        if task and r.get("status") != "FAILED":
            return task
        msg = json.dumps({k: r.get(k) for k in ("status", "errorCode", "errorMessage", "message")}, ensure_ascii=False)
        if st in (401, 403):
            raise PermissionError("密钥被拒绝（HTTP %s）" % st)
        if NON_RETRYABLE.search(msg):
            raise RuntimeError("[不可重试] 提交被拒：" + msg[:300])
        if st == 0 or st >= 500:
            raise RuntimeError("[提交结果未知] 请先到后台核对任务，不能自动重提交：" + msg[:120])
        if st == 429 or any(k in msg for k in RATE_LIMIT_WORDS):
            if time.time() - t0 + wait > wait_min * 60:
                raise RuntimeError("排队等了 %d 分钟还是提交不上（并发名额一直被占着）：%s。稍后重跑同一条命令即可，已成功的段不会重复提交"
                                   % (wait_min, msg[:120]))
            log("[段%d] 名额被占满，排队中（%s），%d 秒后再试；已等 %.0f 分钟，最多等 %d 分钟" % (i, msg[:60], wait, (time.time() - t0) / 60, wait_min))
            time.sleep(wait)
            wait = min(60, wait + 10)
            continue
        raise RuntimeError("提交失败：" + msg[:300])


def poll(i, task, key, timeout_s, interval=10, max_conn_errors=18):
    """返回 ("SUCCESS"|"FAILED"|"TIMEOUT"|"STALE", query_json)。连接错误累计超限抛 RuntimeError（任务保留）。"""
    t0, last, conn = time.time(), None, 0
    while time.time() - t0 < timeout_s:
        st, q = C.http_json(C.BASE + "/query", {"taskId": task}, key)
        if st in (401, 403):
            raise PermissionError("密钥被拒绝（HTTP %s）" % st)
        if st == 0 or st >= 500 or st == 429:
            conn += 1
            if conn > max_conn_errors:
                raise RuntimeError("连续 %d 次查询失败，任务 %s 可能仍在云端，重跑本脚本会继续查它" % (conn, task))
            time.sleep(interval)
            continue
        if st != 200 and 400 <= st < 500:
            return "STALE", q                      # 任务号不存在或已过期
        conn = 0
        s = q.get("status")
        if s != last:
            log("[段%d] 状态 %s" % (i, s))
            last = s
        if s in ("SUCCESS", "FAILED"):
            return s, q
        time.sleep(interval)
    return "TIMEOUT", None


def run_one(seg, prompt, img_val, w, h, key, instance, out_dir, timeout_min, tries, state, interval=10, backoff=15.0, seed=None, meta=None,
            queue_min=30):
    i = seg["i"]
    meta = dict(meta or {})
    for attempt in range(1, tries + 2):
        pend = state.get("pending", i)
        if pend and pend.get("submission_unknown"):
            raise RuntimeError("提交结果未知，请先到 RunningHub 后台核对，保留记录且不重复提交")
        if pend and pend.get("task"):
            task = pend["task"]
            log("[段%d] 续上上次已提交的任务 %s" % (i, task))
        else:
            aud = with_retry(lambda: C.upload(seg["audio"], key), "[段%d] 上传音频" % i)
            ratio = meta.get("ratio") or C.image_ratio({"width": w, "height": h})
            application = meta.get("app_id") or C.app_id()
            body = C.build_request(aud, img_val, prompt, w, h, instance, ratio, seed, application)
            try:
                task = submit(i, body, key, wait_min=queue_min, application=application)
            except RuntimeError as e:
                if "提交结果未知" in str(e):
                    state.set("pending", i, {"submission_unknown": True, "app_id": application,
                                             "ratio": ratio, "prompt": prompt})
                raise
            state.set("pending", i, {"task": task, "instance": instance, "seed": seed, "workflow": meta.get("workflow"),
                                     "app_id": application, "ratio": ratio, "prompt": prompt,
                                     "prompt_sha": meta.get("prompt_sha"), "submitted_at": time.strftime("%Y-%m-%d %H:%M:%S")})
            log("[段%d] 已提交 task %s（第 %d 次，种子 %s）" % (i, task, attempt, seed if seed is not None else "云端控制"))
        outcome, q = poll(i, task, key, timeout_min * 60, interval)
        if outcome == "SUCCESS":
            mp4 = [x for x in (q.get("results") or []) if x.get("outputType") == "mp4" and x.get("url")]
            if not mp4:
                state.drop("pending", i)
                raise RuntimeError("[不可重试] 任务成功但没有 mp4 结果，task %s" % task)
            dst = os.path.join(out_dir, "seg_%02d.mp4" % i)
            # 云端已成功（已计费）：下载失败只重下，绝不重新提交
            with_retry(lambda: urllib.request.urlretrieve(mp4[0]["url"], dst), "[段%d] 下载视频" % i, tries=4)
            log("[段%d] 已保存 %s" % (i, dst))
            resumed = bool(pend and pend.get("task"))
            res = {"i": i, "task": task, "file": dst, "seconds": seg["duration"], "seed": pend.get("seed", seed) if resumed else seed, "usage": q.get("usage"),
                   "workflow": pend.get("workflow", meta.get("workflow")) if resumed else meta.get("workflow"),
                   "app_id": (pend.get("app_id") or C.LEGACY_APP_ID) if resumed else application,
                   "ratio": pend.get("ratio") if resumed else ratio,
                   "prompt_sha": pend.get("prompt_sha") if resumed else meta.get("prompt_sha"),
                   "prompt": pend.get("prompt") if resumed else prompt,
                   "note": meta.get("note", ""), "created": time.strftime("%Y-%m-%d %H:%M:%S")}
            state.set("results", i, res)
            state.drop("pending", i)
            state.drop("errors", i)
            return res
        if outcome == "TIMEOUT":
            raise RuntimeError("[已保留] 超时（%d 分钟），task %s 可能还在云端，重跑本脚本会继续等它，不会重复提交" % (timeout_min, task))
        if outcome == "STALE":
            raise RuntimeError("[已保留] 旧任务 %s 查询不到，请先到后台核对；不会自动重新提交" % task)
        # FAILED
        state.drop("pending", i)
        reason = "errorCode=%s %s | %s" % (q.get("errorCode"), q.get("errorMessage"), json.dumps(q.get("failedReason"), ensure_ascii=False)[:300])
        log("[段%d] 任务失败：%s" % (i, reason[:200]))
        if NON_RETRYABLE.search(reason):
            raise RuntimeError("[不可重试] " + reason)
        if pend and (pend.get("app_id") or C.LEGACY_APP_ID) != (meta.get("app_id") or C.app_id()):
            raise RuntimeError("旧应用任务失败，不能使用当前应用的参数自动重提交：" + reason)
        if attempt <= tries:
            log("[段%d] %.0f 秒后重新提交（失败任务不计费）" % (i, backoff))
            time.sleep(backoff)
            continue
        raise RuntimeError("任务失败，已重试 %d 次：%s" % (tries, reason))
    raise RuntimeError("段%d 没有得到结果" % i)


CANCEL_URL = "https://www.runninghub.cn/task/openapi/cancel"


def cancel_tasks(od, state, only):
    """取消已提交、还没完成的云端任务（result.json 的 pending）。接口：POST /task/openapi/cancel {apiKey, taskId}。"""
    pend = {int(k): v for k, v in state.d.get("pending", {}).items() if v.get("task") and (not only or int(k) in only)}
    if not pend:
        print("没有正在云端跑的任务。")
        _cli.report(cancelled=[], failed_cancel={}, next=None)
        return
    key = C.require_key()
    ok, bad = [], {}
    for i, p in sorted(pend.items()):
        st, r = C.http_json(CANCEL_URL, {"apiKey": key, "taskId": p["task"]}, key)
        if st == 200 and str(r.get("code")) in ("0", "200"):
            ok.append(i)
            state.drop("pending", i)
            print("段%d：已取消任务 %s" % (i, p["task"]))
        else:
            bad[i] = "HTTP %s %s" % (st, json.dumps({k: r.get(k) for k in ("code", "msg", "message")}, ensure_ascii=False)[:200])
            print("段%d：取消失败（%s）。任务号 %s，可以到 RunningHub 后台手动取消" % (i, bad[i], p["task"]))
    _cli.report(cancelled=ok, failed_cancel=bad, next=None if not bad else "到 RunningHub 后台手动取消失败的任务")
    if bad:
        sys.exit(_cli.REMOTE_FAILED)


VOICE_REVIEW = "voice_review.json"


def voice_approval(wd):
    """voice_review.json 里对这一版 out/merged.wav 的确认（用户的原话）；没有或配音变了返回 None"""
    merged = os.path.join(wd, "out", "merged.wav")
    try:
        rec = json.load(open(os.path.join(wd, VOICE_REVIEW), encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if rec.get("approved") and os.path.isfile(merged) and rec.get("audio_sha") == _util.file_sha(merged):
        return rec["approved"]
    return None


def check_voice_approval(wd, text):
    """提交之前核对用户试听过这一版配音：本次给了 --voice-approved（记进 voice_review.json），或者记录里的指纹和现在的
    out/merged.wav 一致。都没有就以 need_user 退出，不提交、不花钱。返回用户的原话。"""
    merged = os.path.join(wd, "out", "merged.wav")
    sha = _util.file_sha(merged) if os.path.isfile(merged) else None
    rp = os.path.join(wd, VOICE_REVIEW)
    text = (text or "").strip()
    if text:
        json.dump({"approved": text, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "audio": os.path.abspath(merged), "audio_sha": sha},
                  open(rp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        _cli.report(voice_approved=text)
        return text
    ok = voice_approval(wd)
    if ok:
        _cli.report(voice_approved=ok)
        return ok
    rec = os.path.isfile(rp)
    why = "配音在用户确认之后重新合成过，旧的确认作废，要请用户再听一次" if rec else "还没有用户试听配音的确认"
    _cli.report(wait_for_user=True, next="停下，不要提交：把 %s 的路径和各段时长、语速发给用户试听，等用户回复。用户确认后再用 "
                "--voice-approved \"用户回复的原话\" --yes 提交（预览里的段数和预计费用一起告诉用户）" % merged)
    _cli.fail(_cli.NEED_USER, "提交生成人物视频之前，要用户先试听配音并确认（%s）。--yes 必须带 --voice-approved \"用户回复的原话\"；"
                              "用户还没回复就停下等，不要自己填。" % why)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--instance", default=C.DEFAULT_INSTANCE, choices=["default", "plus", "ultra"])
    ap.add_argument("--concurrency", type=int)
    ap.add_argument("--only", type=int, nargs="*")
    ap.add_argument("--all", action="store_true", help="全部段重跑（旧片段收进历史）")
    ap.add_argument("--note", default="", help="给这次生成的版本记一句备注，例如“换成中文叙述”")
    ap.add_argument("--seed", help="仅原应用支持。随机种子：整数，或 random（每段各取一个随机数）。不填：没跑过的段用 42；跑过的段沿用上次的种子，"
                                   "但提示词和工作流都没改时自动换随机种子（不然结果一样）")
    ap.add_argument("--retries", type=int, default=1)
    ap.add_argument("--timeout-min", type=int, default=45)
    ap.add_argument("--queue-min", type=int, default=30, help="并发名额被占满时最多排队等几分钟（默认 30）")
    ap.add_argument("--cancel", action="store_true", help="取消已提交、还没完成的云端任务（配合 --only 只取消某几段）")
    ap.add_argument("--voice-approved", default="", help="用户试听配音后回复的原话（第一次提交时 --yes 必须带上）")
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--legacy", action="store_true", help="旧项目：plan.json 里没有音频指纹也继续")
    a = ap.parse_args()
    od = os.path.join(a.workdir, "avatar")
    if a.cancel:
        return cancel_tasks(od, State(os.path.join(od, "result.json")), a.only)
    try:
        has_seed = C.supports_seed()
    except ValueError as e:
        _cli.fail(_cli.USAGE, str(e))
    if a.seed is not None and not has_seed:
        _cli.fail(_cli.USAGE, "当前 AI 应用未开放随机种子，不能使用 --seed；可修改提示词后重跑")
    plan = json.load(open(os.path.join(od, "plan.json"), encoding="utf-8"))
    info = json.load(open(os.path.join(od, "image_info.json"), encoding="utf-8"))
    C.verify_plan_audio(a.workdir, plan, a.legacy)         # 分段之后音频被改过就停下，不提交
    segs = plan["segments"]
    if not has_seed and any(s["duration"] > C.MAX_SEGMENT_SECONDS + 0.001 for s in segs):
        _cli.fail(_cli.ERROR, "当前应用的项目分段上限为 %g 秒，请先重新运行 plan_segments.py 分段" % C.MAX_SEGMENT_SECONDS)
    prompts = {}
    for s in segs:
        p = os.path.join(od, "prompts", "segment_%02d.txt" % s["i"])
        if not os.path.isfile(p):
            _cli.fail(_cli.ERROR, "缺少提示词：%s（先运行 build_prompts.py）" % p)
        prompts[s["i"]] = open(p, encoding="utf-8").read()
    w, h = info["width"], info["height"]
    ratio = C.image_ratio(info)
    conc = min(C.concurrency(a.concurrency), len(segs))
    state = State(os.path.join(od, "result.json"))
    if a.all:
        a.only = [s["i"] for s in segs]
    old_results = {k: dict(v) for k, v in state.d["results"].items()}        # 丢掉之前留一份，收进历史时用
    if a.only is not None and any(state.get("pending", i) for i in a.only):
        _cli.fail(_cli.ERROR, "指定段还有未完成任务，请先续查或取消，再重跑；不会丢弃已有任务号")
    if a.seed not in (None, "random") and not re.fullmatch(r"\d{1,15}", a.seed):
        _cli.fail(_cli.USAGE, "--seed 只能是非负整数或 random")
    done = {int(k): v for k, v in state.d["results"].items() if os.path.isfile(v["file"]) and not (a.only is not None and int(k) in a.only)}
    foreign = {i: v.get("app_id") or C.LEGACY_APP_ID for i, v in done.items()
               if (v.get("app_id") or C.LEGACY_APP_ID) != C.app_id()}
    different_ratio = {i: v["ratio"] for i, v in done.items() if v.get("ratio") and v["ratio"] != ratio}
    todo = [s for s in segs if s["i"] not in done and (a.only is None or s["i"] in a.only)]
    foreign_pending = [s["i"] for s in todo if state.get("pending", s["i"])
                       and (state.get("pending", s["i"]).get("app_id") or C.LEGACY_APP_ID) != C.app_id()]
    if foreign or foreign_pending or different_ratio:
        resumable_only = [s for s in todo if (state.get("pending", s["i"]) or {}).get("task")]
        if not resumable_only:
            _cli.fail(_cli.ERROR, "已有片段来自其他应用或比例不一致（%s），不能自动复用。请新建项目，或明确用 --all 重跑并保存历史版本。"
                      % "、".join(["段%d 应用：%s" % x for x in sorted(foreign.items())] +
                                 ["段%d 比例：%s" % x for x in sorted(different_ratio.items())]))
        print("检测到原应用任务或比例不一致的片段：本次只续查已有任务，不提交新段。历史应用：%s" %
              "、".join(sorted(set(foreign.values()) | {(state.get('pending', i) or {}).get('app_id') or C.LEGACY_APP_ID for i in foreign_pending})))
        todo = resumable_only
    needs_approval = any(not (state.get("pending", s["i"]) or {}).get("task") for s in todo)
    resumable = [s["i"] for s in todo if state.get("pending", s["i"])]
    seeds = {}
    for s in todo:                                         # 已提交未完成的任务沿用它提交时的种子，不受 --seed 影响
        pend = state.get("pending", s["i"]) or {}
        if pend.get("task"):
            seeds[s["i"]] = pend.get("seed", state.get("seeds", s["i"]))
        elif not has_seed:
            seeds[s["i"]] = None
        elif a.seed == "random":
            seeds[s["i"]] = random.randint(1, 2 ** 31 - 1)
        elif a.seed is not None:
            seeds[s["i"]] = int(a.seed)
        else:
            old = state.get("seeds", s["i"])
            seeds[s["i"]] = C.DEFAULT_SEED if old is None else old
    cfg = C.load_config()
    wf_label, wf_at = C.workflow()
    auto_seed = []                                         # 重跑时提示词、工作流、种子都没变：结果会一模一样，自动换随机种子
    for s in todo:
        old = old_results.get(str(s["i"])) or {}
        same = (old.get("prompt_sha") == TK.prompt_sha(prompts[s["i"]]) and (old.get("workflow") or "未记录") == wf_label
                and old.get("seed") == seeds[s["i"]])
        if has_seed and a.seed is None and old and same and not (state.get("pending", s["i"]) or {}).get("task"):
            seeds[s["i"]] = random.randint(1, 2 ** 31 - 1)
            auto_seed.append(s["i"])
    if auto_seed:
        print("段%s 的提示词和工作流都没改、种子也一样，重跑会得到一模一样的结果：已自动换成随机种子。想固定种子就用 --seed <整数>。"
              % "、".join(map(str, auto_seed)))
    to_archive = [s["i"] for s in todo if os.path.isfile(os.path.join(od, "clips", "seg_%02d.mp4" % s["i"]))
                  and not (state.get("pending", s["i"]) or {}).get("task")]
    print("视频比例 %s，本地拼接尺寸 %d×%d，实例 %s，应用 %s" % (ratio, w, h, a.instance, C.app_id()))
    if not has_seed:
        print("当前应用由云端决定原片分辨率和随机种子。")
    print("工作流版本：%s%s" % (wf_label, "（记录于 %s）" % wf_at if wf_at else "（用户改过工作流时用 check_setup.py --set-workflow 记一个）"))
    kept_wf = {k: (v.get("workflow") or "未记录") for k, v in state.d["results"].items()
               if int(k) in done and (v.get("workflow") or "未记录") != wf_label}
    if kept_wf:
        print("注意：沿用的段%s 是在别的工作流版本下生成的（%s），和这次新生成的放在一起，前后画面可能不一致。"
              % ("、".join(sorted(kept_wf, key=int)), "、".join(sorted(set(kept_wf.values())))))
    if to_archive:
        print("段%s 现有的片段会先收进历史版本（takes.py 可以换回来），不会被覆盖。" % "、".join(map(str, to_archive)))
    print("会员档位：%s，并发 %d（共 %d 段，本次处理 %d 段，沿用已有 %d 段）" % (cfg.get("plan", "未记录"), conc, len(segs), len(todo), len(done)))
    if resumable:
        print("其中段%s 有上次已提交、未完成的云端任务，会先续上它们，不会重复提交。" % "、".join(map(str, resumable)))
    if "concurrency" not in cfg and a.concurrency is None:
        print("提示：还没记录会员档位，只按 1 路并发；可用 check_setup.py --set-plan 记录。")
    for s in todo:
        old = state.get("seeds", s["i"])
        note = "" if old is None else ("（和上次相同：输入没改的话结果也会相同）" if old == seeds[s["i"]] else "（上次是 %s）" % old)
        print("  段%d：%.1f 秒  提示词 %d 字  %s  种子 %s%s" % (s["i"], s["duration"], len(prompts[s["i"]]), os.path.basename(s["audio"]), seeds[s["i"]] if seeds[s["i"]] is not None else "云端控制", note))
    if a.instance == "ultra":
        print("注意：ultra 未经用户授权，请确认用户同意后再用。")
    todo_s = sum(s["duration"] for s in todo)
    lo, mid, hi, basis = C.cost_estimate(todo_s)
    if todo:
        if mid is None:
            print(basis)
        else:
            print("预计费用：约 %d RH 币（%d–%d），%s；以 RunningHub 后台为准。" % (mid, lo, hi, basis))
    _cli.report(estimate_coins={"low": lo, "mid": mid, "high": hi, "basis": basis})
    _cli.report(workflow=wf_label, app_id=C.app_id(), ratio=ratio, instance=a.instance, concurrency=conc, total_segments=len(segs),
                todo=[{"i": s["i"], "seconds": s["duration"], "seed": seeds[s["i"]]} for s in todo],
                reused=sorted(i for i in done if i not in foreign and i not in different_ratio),
                historical_segments=sorted(set(foreign) | set(different_ratio)),
                resumable=resumable, will_archive=to_archive, auto_seed=auto_seed,
                todo_seconds=round(sum(s["duration"] for s in todo), 2))
    if not a.yes:
        approved = voice_approval(a.workdir)
        if approved:
            print("配音试听：用户已确认（“%s”）。" % approved)
        elif needs_approval:
            print("配音试听：还没有用户确认这一版配音。提交前先停下，把 out/merged.wav 发给用户试听，和段数、预计费用一起问；"
                  "用户回复确认后用 --voice-approved \"用户回复的原话\" --yes 提交。")
        print("[预览] 没有联网，也没有产生费用。确认后加 --yes。")
        _cli.report(preview=True, voice_approved=approved, wait_for_user=needs_approval and not approved)
        return
    if not todo:
        print("没有需要提交的段。")
        return
    if needs_approval:
        check_voice_approval(a.workdir, a.voice_approved)  # 确认门禁在任何任务记录和片段修改之前
    key = C.require_key()
    os.makedirs(os.path.join(od, "clips"), exist_ok=True)
    img_val = None
    if any(not state.get("pending", s["i"]) for s in todo):
        img_val = with_retry(lambda: C.upload(info["uploaded_image"], key), "上传图片")
        log("图片已上传")
    if a.only is not None:
        for i in a.only:
            state.drop("results", i)
            state.drop("errors", i)
    for s in todo:
        state.set("seeds", s["i"], seeds[s["i"]])
    for i in to_archive:
        n = TK.archive(od, i, old_results.get(str(i)))
        if n:
            log("[段%d] 原来的片段已收进历史版本 %d" % (i, n))
    meta = {"workflow": wf_label, "app_id": C.app_id(), "ratio": ratio, "note": a.note}
    errors = {}
    with ThreadPoolExecutor(max_workers=max(1, conc)) as ex:
        futs = {ex.submit(run_one, s, prompts[s["i"]], img_val, w, h, key, a.instance,
                          os.path.join(od, "clips"), a.timeout_min, a.retries, state, seed=seeds[s["i"]],
                          meta={**meta, "prompt": prompts[s["i"]], "prompt_sha": TK.prompt_sha(prompts[s["i"]])}, queue_min=a.queue_min): s["i"] for s in todo}
        for f, i in futs.items():
            try:
                f.result()
            except PermissionError as e:
                print(str(e), "请重新获取 Key。")
                sys.exit(_cli.KEY_REJECTED)
            except Exception as e:
                errors[i] = str(e)
                state.set("errors", i, str(e))
    results = {int(k): v for k, v in state.d["results"].items()}
    totals = {"consumeMoney": 0.0, "consumeCoins": 0.0, "thirdPartyConsumeMoney": 0.0}
    counts = dict.fromkeys(totals, 0)
    known = 0
    print("\n=== 汇总 ===")
    for i in sorted(results):
        u = results[i].get("usage") or {}
        shown = []
        for field, unit in (("consumeMoney", "元运行费"), ("consumeCoins", "RH 币"), ("thirdPartyConsumeMoney", "元三方服务费")):
            if u.get(field) not in (None, ""):
                try:
                    totals[field] += float(u[field])
                    counts[field] += 1
                    shown.append("%s %s" % (u[field], unit))
                except (ValueError, TypeError):
                    pass
        known += bool(shown)
        shown = "，".join(shown) or "接口没返回"
        print("段%d：成功 费用=%s 用时=%ss" % (i, shown, u.get("taskCostTime")))
    for i in sorted(errors):
        print("段%d：失败 → %s" % (i, errors[i][:300]))
    if results and known == 0:      # 有的账号或应用的接口不返回费用：合计不是 0 元，是不知道
        print("本次费用：接口没有返回费用，不能按 0 元算——请在 RunningHub 后台查看。")
    elif known < len(results):
        print("只有 %d/%d 段返回了费用，未报告的部分未知，以后台为准。" % (known, len(results)))
    if known:
        print("本次已知费用：" + "，".join("%s %s" % (round(totals[f], 4), unit) for f, unit in
              (("consumeMoney", "元运行费"), ("consumeCoins", "RH 币"), ("thirdPartyConsumeMoney", "元三方服务费")) if counts[f]))
    _cli.report(preview=False, done=sorted(results), failed={str(k): v[:300] for k, v in errors.items()},
                cost_known=round(totals["consumeMoney"], 4) if counts["consumeMoney"] else None,
                coins_known=round(totals["consumeCoins"], 4) if counts["consumeCoins"] else None,
                third_party_cost_known=round(totals["thirdPartyConsumeMoney"], 4) if counts["thirdPartyConsumeMoney"] else None,
                cost_reported_segments=known,
                result_json=os.path.join(od, "result.json"))
    if errors:
        print("有失败的段，未拼接。排查后重跑本脚本即可：已成功的段不会重复提交，仍在云端的任务会被续上；"
              "想强制重做某段用 --only <段号>。不要自行换更大的实例。")
        sys.exit(_cli.REMOTE_FAILED)


if __name__ == "__main__":
    _cli.run(main)
