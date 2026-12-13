"""按段并发合成配音，并拼成一条：<workdir>/out/merged.wav + 每段 seg_NN.wav + timeline.json。

  python synth.py --workdir 配音
  python synth.py --workdir 配音 --paragraphs 配音/paragraphs.json --workers 6 --gap 0.3

要点（都来自实测）：
  * 最多 6 路并发；相邻提交至少间隔 0.5 秒。瞬间同时提交 6 路只会放行约 3 路，其余 429；错开就全过。
  * 429、连接错误、5xx 自动退避重试，最多 6 次；只重试失败的那一段。
  * 每段结果按 文字+音色+指令 缓存在 cache/，改一段只重跑那一段。
  * 某段被接口以"过长"拒绝时，只在该段内部按句号对半拆再合成，并在结果里说明。
  * 固定参数在 common.py：模型、指令（语速较快、不要播音腔）、48k wav。
  * 情绪标签只用一个：以问号结尾的句子前加 QUESTION_TAG（让问句带疑问语气），只加在发给接口的文字里。
  * 标签有时会引出文案里没有的语气词（嘿、哼、哎……）：合并之前对每段识别一次，把多出来的这一声剪掉（fillers.py）；--keep-fillers 不剪。
  * 不做整体调速：配音就是合成出来的原速。后面的对齐、分段、生成都会核对音频指纹，合成之后再改音频会被拦下。
"""
import argparse
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import wave
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import _cli  # noqa: E402
import _util  # noqa: E402

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C
import delivery_plan as D
import doubao as B

_lock = threading.Lock()
_next_submit = [0.0]
FATAL = {401, 403}


def pace():
    """全局节流：相邻两次提交至少间隔 SUBMIT_INTERVAL 秒（含重试）。"""
    with _lock:
        now = time.time()
        t = max(now, _next_submit[0])
        _next_submit[0] = t + C.SUBMIT_INTERVAL
    if t > now:
        time.sleep(t - now)


def cache_key(text, voice):
    h = hashlib.sha256("|".join([C.MODEL, voice, C.INSTRUCTION, str(C.SAMPLE_RATE), text]).encode("utf-8"))
    return h.hexdigest()[:16]


def request_cache_key(body):
    """Key the final wire request, including every per-group control."""
    return D.digest({"url": C.TTS_URL, "body": body})[:16]


def record_usage(path, body, status, data, label):
    if not path:
        return
    inp = body["input"]
    row = {"time": datetime.now().astimezone().isoformat(), "stage": "synth", "group": label,
           "model": body["model"], "status": status, "request_id": data.get("request_id"),
           "usage": data.get("usage"), "code": data.get("code"),
           "request_sha": request_cache_key(body),
           "parameters": {k: v for k, v in inp.items() if k != "text"},
           "text_sha": hashlib.sha256(inp["text"].encode("utf-8")).hexdigest()}
    with _lock:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def split_half(text):
    """在句末标点处对半拆（用于被接口拒绝过长的段）；找不到句末标点返回 None。"""
    marks = [m.end() for m in re.finditer(r"[。！？!?；;\n]", text)]
    marks = [m for m in marks if 20 < m < len(text) - 20]
    if not marks:
        return None
    mid = min(marks, key=lambda m: abs(m - len(text) / 2))
    return text[:mid], text[mid:]


EMOTIONS = []      # 这个项目的情绪标签规则，main() 里从 <workdir>/emotions.json 读入
TAGGED = {}        # 段落原文 -> 加好所有标签的文字（见 common.apply_carry）


def speakable(t):
    """只改发给接口的文字、不改文案：换行前没有标点的（标题行）补一个句号，不然标题和下一行连成一句、中间没有停顿；
    行首的列表序号“1. ”改成“1、”，免得念成“一点”。"""
    t = re.sub(r"(?m)^(\s*(?:\[[a-z_]+\])?\s*)(\d{1,2})[.．]\s*", r"\1\2、", t.strip())
    t = re.sub(r"(\S)\s*\n\s*", lambda m: _join_line(m.group(1)), t)
    return t.replace("\n", "")


def _join_line(c):
    """换行处怎么接：中文标点直接接；英文标点后补一个空格（英文句子之间要有空格）；没有标点的补句号，英文行补“. ”。"""
    if c in "。！？，、；：…”」』）":
        return c
    if c in ".!?,;:)]\"'":
        return c + " "
    return c + (". " if ord(c) < 128 else "。")


def build_text(raw):
    """发给合成接口的文字：段首沿用的标签 + 问句标签 + 情绪标签。不改文案本身。"""
    return speakable(TAGGED.get(raw) or C.tag_emotions(C.tag_questions(raw), EMOTIONS)).strip()


class Locked(Exception):
    pass


def safe_write_wav(path, x, sr):
    """先写临时文件再替换。目标被别的程序占用（多半是播放器）时重试几次；还不行就另存为 *_新.wav 并报 Locked。"""
    tmp = path + ".tmp"
    write_wav(tmp, x, sr)
    for _ in range(6):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(1.5)
    alt = path[:-4] + "_新.wav"
    os.replace(tmp, alt)
    raise Locked("%s 被其他程序占用（多半是播放器），新的已另存为 %s。关掉播放器后重跑同一条命令即可（都已缓存，几秒钟）" % (path, alt))


def archive_previous(out, fp):
    """重新合成出了不同的结果时，把上一版存到 <out>_prev/<时间>/，免得覆盖掉用户还想对比的版本。"""
    old = os.path.join(out, "merged.wav")
    if not os.path.isfile(old):
        return None
    try:
        with open(os.path.join(out, "timeline.json"), encoding="utf-8") as f:
            prev = json.load(f).get("fingerprint")
    except (OSError, ValueError):
        prev = None
    if prev == fp:
        return None
    dest = os.path.join(os.path.dirname(out), os.path.basename(out) + "_prev", datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    os.makedirs(dest, exist_ok=True)
    for name in ("merged.wav", "timeline.json", "delivery-plan.json"):
        if os.path.isfile(os.path.join(out, name)):
            shutil.copy2(os.path.join(out, name), os.path.join(dest, name))
    for name in ("words.json", "verify.json"):                     # 这两份属于旧音频，留在原处会误导后面的步骤
        if os.path.isfile(os.path.join(out, name)):
            shutil.move(os.path.join(out, name), os.path.join(dest, name))
    prune_previous(os.path.dirname(dest))
    return dest


KEEP_PREV = 3        # 旧配音最多留几版：再早的删掉（缓存还在，按原来的设置重合成不花钱）


def prune_previous(root, keep=KEEP_PREV):
    """<out>_prev/ 下只留最近 keep 版，免得反复试听调整时越攒越多"""
    try:
        olds = sorted(d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d)))
    except OSError:
        return []
    gone = olds[:-keep] if len(olds) > keep else []
    for d in gone:
        shutil.rmtree(os.path.join(root, d), ignore_errors=True)
    if gone:
        print("旧配音只留最近 %d 版，删掉了更早的 %d 版：%s" % (keep, len(gone), "、".join(gone)))
    return gone


class Fatal(Exception):
    pass


def synth_text(text, voice, key, cache_dir, label, depth=0, request=None, receipt=None):
    """合成一段文字，返回规范化后的 wav 路径。可能返回拼接过的拆半结果。"""
    n_chars = len(text.replace("\n", "").strip())
    if request is None:
        text = build_text(text)
        body = {"model": C.MODEL, "input": {"text": text, "voice": voice, "format": "wav",
                                           "sample_rate": C.SAMPLE_RATE, "instruction": C.INSTRUCTION}}
        ck = cache_key(text, voice)  # Preserve legacy paid caches.
    else:
        body = {"model": request["model"], "input": dict(request["input"])}
        text = body["input"]["text"]
        ck = request_cache_key(body)
    out = os.path.join(cache_dir, ck + ".wav")
    if os.path.isfile(out):
        print("[%s] 命中缓存" % label, flush=True)
        return out, [], True
    for attempt in range(1, C.MAX_TRIES + 1):
        pace()
        t0 = time.time()
        status, data = C.post_json(C.TTS_URL, body, key)
        record_usage(receipt, body, status, data, label)
        url = ((data.get("output") or {}).get("audio") or {}).get("url") if status == 200 else None
        if url:
            raw = os.path.join(cache_dir, ck + ".raw.wav")
            C.download(url, raw)
            C.to_pcm_wav(raw, out)
            os.remove(raw)
            print("[%s] 完成（%d 字，%.1fs，第 %d 次尝试）" % (label, n_chars, time.time() - t0, attempt), flush=True)
            return out, [], False
        msg = (data.get("message") or "")[:160]
        if status in FATAL:
            raise Fatal("密钥被拒绝（HTTP %s）。请重新获取 API Key：%s" % (status, C.KEY_PAGE))
        too_long = status == 400 and re.search(r"length|long|exceed|too|超|长度|限制", msg, re.I)
        if too_long and depth < 3:
            halves = split_half(text)
            if halves:
                print("[%s] 接口以过长拒绝，改为按句对半拆分" % label, flush=True)
                parts, notes = [], ["%s 过长被拆成两半" % label]
                for j, h in enumerate(halves):
                    if request is None:
                        p, n, _ = synth_text(h, voice, key, cache_dir, "%s.%d" % (label, j + 1), depth + 1)
                    else:
                        child = {"model": body["model"], "input": dict(body["input"], text=h)}
                        if j:
                            tags = re.findall(r"\[[a-z][a-z ]*\]", halves[0])
                            if tags and not h.lstrip().startswith("["):
                                child["input"]["text"] = tags[-1] + h
                        p, n, _ = synth_text(h, voice, key, cache_dir, "%s.%d" % (label, j + 1),
                                             depth + 1, request=child, receipt=receipt)
                    parts.append(p)
                    notes += n
                joined = os.path.join(cache_dir, ck + ".wav")
                concat_wavs(parts, joined, gap=0.0)
                return joined, notes, False
        if status in (429, 0) or status >= 500:
            wait = min(2.0 * attempt, 15.0) + random.random()
            print("[%s] HTTP %s %s，%.1fs 后重试（%d/%d）" % (label, status, msg[:40], wait, attempt, C.MAX_TRIES), flush=True)
            time.sleep(wait)
            continue
        raise RuntimeError("%s 失败：HTTP %s %s" % (label, status, msg))
    raise RuntimeError("%s 重试 %d 次仍失败" % (label, C.MAX_TRIES))


def synth_doubao(body, key, cache_dir, label, receipt, depth=0):
    ck = B.cache_key(body)
    out = os.path.join(cache_dir, ck + ".wav")
    if os.path.isfile(out):
        print("[%s] 命中豆包缓存" % label, flush=True)
        return out, [], True
    text = body["req_params"]["text"]
    for attempt in range(3):
        pace()
        try:
            pcm, count, request_id = B.synthesize(body, key)
        except B.Error as e:
            if e.status in FATAL:
                raise Fatal(str(e)) from None
            halves = split_half(text) if e.too_long and depth < 3 else None
            if halves:
                parts, notes = [], ["%s 过长被豆包按句拆成两半" % label]
                for j, half in enumerate(halves, 1):
                    child = {"req_params": dict(body["req_params"], text=half)}
                    part, details, _ = synth_doubao(child, key, cache_dir, f"{label}.{j}", receipt, depth + 1)
                    parts.append(part)
                    notes.extend(details)
                tmp = out + ".tmp"
                concat_wavs(parts, tmp)
                os.replace(tmp, out)
                return out, notes, False
            if e.retry and attempt < 2:
                print(f"[{label}] {e}，稍后重试", flush=True)
                time.sleep(2 * (attempt + 1))
                continue
            raise
        # 服务端流按 PCM 分片返回。只有拿到完成帧才生成 WAV 和缓存。
        safe_write_wav(out, np.frombuffer(pcm, dtype="<i2"), C.SAMPLE_RATE)
        row = {"time": datetime.now().astimezone().isoformat(), "stage": "synth", "group": label,
               "provider": B.PROVIDER, "resource_id": B.RESOURCE, "model": B.MODEL,
               "status": 200, "request_id": request_id, "usage": {"text_words": count},
               "request_sha": ck, "text_sha": hashlib.sha256(text.encode("utf-8")).hexdigest()}
        with _lock, open(receipt, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"[{label}] 豆包合成完成（{len(text)} 字）", flush=True)
        return out, [], False


def read_wav(path):
    w = wave.open(path)
    try:
        assert w.getsampwidth() == 2 and w.getnchannels() == 1, "只支持 16bit 单声道"
        return np.frombuffer(w.readframes(w.getnframes()), np.int16), w.getframerate()
    finally:
        w.close()


def write_wav(path, x, sr):
    w = wave.open(path, "wb")
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(sr)
    w.writeframes(np.asarray(x, np.int16).tobytes())
    w.close()


def trim(x, sr):
    """去掉首尾多余静音：保留开头 60ms、结尾 120ms 的自然余量。"""
    a = np.abs(x.astype(np.float32))
    if a.max() <= 0:
        return x, 0
    idx = np.where(a > 0.01 * a.max())[0]
    s = max(0, idx[0] - int(0.06 * sr))
    e = min(len(x), idx[-1] + int(0.12 * sr))
    return x[s:e], s


def concat_wavs(paths, dst, gap=0.0):
    parts, sr = [], C.SAMPLE_RATE
    for i, p in enumerate(paths):
        x, sr = read_wav(p)
        if i and gap > 0:
            parts.append(np.zeros(int(gap * sr), np.int16))
        parts.append(x)
    write_wav(dst, np.concatenate(parts), sr)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--paragraphs")
    ap.add_argument("--provider", choices=("bailian", B.PROVIDER), default="bailian")
    ap.add_argument("--speaker-id", help="豆包声音复刻 2.0 的音色 ID；默认读本机豆包音色配置")
    ap.add_argument("--workers", type=int, default=C.WORKERS)
    ap.add_argument("--gap", type=float, default=None, help="组间秒数；默认使用分组方案 gap，旧任务为 0.3")
    ap.add_argument("--yes", action="store_true", help="确认合成（联网，会产生费用）。不加就只预览：打印每段实际发给接口的文字，不联网")
    ap.add_argument("--keep-fillers", action="store_true", help="不剪标签引出来的多余语气词（默认会剪，见 fillers.py）")
    ap.add_argument("--variant", help="另出一版：结果写到 out_<名字>/，不覆盖 out/；后面的对齐和核对加 --out out_<名字>")
    a = ap.parse_args()
    wd = a.workdir
    doubao = a.provider == B.PROVIDER
    if a.speaker_id is not None and not doubao:
        ap.error("--speaker-id 只用于 --provider doubao")
    if a.variant is not None and not re.fullmatch(r"[\w-]+", a.variant):
        ap.error("--variant 只接受字母、数字、下划线、连接符")
    pj = a.paragraphs or os.path.join(wd, "paragraphs.json")
    if not os.path.isfile(pj):
        sys.exit("没有 paragraphs.json：请先完成拆段并通过 split_check.py")
    if doubao:
        voice_data, voice = {}, B.speaker_id(a.speaker_id)
    else:
        vj = os.path.join(wd, "voice.json")
        if not os.path.isfile(vj):
            sys.exit("没有 voice.json：请先运行 clone_voice.py")
        with open(vj, encoding="utf-8") as f:
            voice_data = json.load(f)
        voice = voice_data["voice_id"]
    with open(pj, encoding="utf-8") as f:
        paragraph_data = json.load(f)
    paras = paragraph_data["paragraphs"]
    try:
        plan = D.load(wd)
        if plan and not D.check_paragraphs(plan, paragraph_data):
            raise ValueError("拆段与 delivery-plan.json 不一致，先运行 split_text.py --workdir %s" % wd)
        if plan and a.paragraphs and os.path.abspath(pj) != os.path.abspath(os.path.join(wd, "paragraphs.json")):
            raise ValueError("分组方案需要使用本项目 paragraphs.json")
        if plan and voice_data.get("model") not in (None, C.MODEL):
            raise ValueError("音色绑定模型与当前合成模型不同，请选择匹配的音色")
        gap = a.gap if a.gap is not None else (plan["gap"] if plan else C.GAP_SECONDS)
        if not np.isfinite(gap) or not 0 <= gap <= 5:
            raise ValueError("--gap 必须在 0–5 秒内")
    except (ValueError, OSError) as e:
        _cli.fail(_cli.USAGE, str(e))
    EMOTIONS.clear()
    TAGGED.clear()
    ej = os.path.join(wd, "emotions.json")
    if not doubao and not plan and os.path.isfile(ej):
        emo = json.load(open(ej, encoding="utf-8"))
        EMOTIONS[:] = emo.get("tags", [])
        if emo.get("instruction"):
            C.INSTRUCTION = emo["instruction"]
        if "question_tag" in emo:                           # 写成 "" 就连问句的标签也不加
            C.QUESTION_TAG = emo["question_tag"]
        used = sum(C.tag_emotions(p, EMOTIONS).count("[") - p.count("[") for p in paras)
        carry = emo.get("carry", "auto")                    # auto 段首必补、段内隔 carry_gap 字补一个（默认）/ sentence 逐句 / paragraph 只段首 / off 不沿用
        for p, t in zip(paras, C.apply_carry(paras, EMOTIONS, carry, emo.get("start_tag", "[excited]"), int(emo.get("carry_gap", 80)))):
            TAGGED[p] = t
        total = sum(len(re.findall(r"\[[a-z_]+\]", t)) for t in TAGGED.values())
        miss = [r["at"] for r in EMOTIONS if not any(r["at"] in p for p in paras)]
        print("情绪标签 %d 条规则，用上 %d 条；沿用方式 %s，发给接口的标签共 %d 个%s" % (len(EMOTIONS), used, carry, total, "；没匹配上：%s" % miss if miss else ""), flush=True)
        for p in paras:
            for frag in C.tags_not_at_sentence_start(C.tag_emotions(p, EMOTIONS)):
                print("注意：这处标签不在句首，容易被念出来：…%s…" % frag, flush=True)
    requests = []
    if doubao:
        requests = [B.request_body(p.strip(), voice, plan["groups"][i]["params"] if plan else None)
                    for i, p in enumerate(paras)]
        keys = [B.cache_key(r) for r in requests]
        print("豆包声音复刻 2.0 标准版：发送原文；使用分组数值参数，不发送百炼语气指令、标签和 seed。")
    elif plan:
        for g in plan["groups"]:
            requests.append({"model": C.MODEL, "input": {"text": speakable(g["tagged_text"]),
                             "voice": voice, "format": "wav", "sample_rate": C.SAMPLE_RATE,
                             "instruction": g["instruction"], **g["params"]}})
        print("使用 delivery-plan.json：%d 个语义组，各组独立 instruction 和参数" % len(requests))
    if not doubao:
        keys = [request_cache_key(r) for r in requests] if plan else [cache_key(build_text(p), voice) for p in paras]
    if not a.yes:
        cache_dir = os.path.join(wd, "cache")
        hits = [i for i, ck in enumerate(keys, 1) if os.path.isfile(os.path.join(cache_dir, ck + ".wav"))]
        for i, p in enumerate(paras, 1):
            sent = requests[i - 1]["req_params"] if doubao else (requests[i - 1]["input"] if plan else {"text": build_text(p)})
            print("\n--- 段%d（%d 字）%s---\n%s" % (i, len(p), "（已缓存，不用重新合成）" if i in hits else "", sent["text"]))
            if plan or doubao:
                print("参数：" + json.dumps({k: v for k, v in sent.items() if k != "text"}, ensure_ascii=False))
        need = [i for i in range(1, len(paras) + 1) if i not in hits]
        instruction = "使用各组音频参数" if doubao else ("见各组参数" if plan else C.INSTRUCTION)
        print("\n[预览] 没有联网，没有合成。%s；组间间隔 %.3fs" % (instruction, gap))
        print("要合成 %d 段、%d 字（%d 段已缓存）。确认后加 --yes。" % (len(need), sum(len(paras[i - 1]) for i in need), len(hits)))
        _cli.report(preview=True, segments=len(paras), to_synthesize=need, cached=hits,
                    chars_to_synthesize=sum(len(paras[i - 1]) for i in need),
                    instruction=None if plan or doubao else C.INSTRUCTION, delivery_plan=bool(plan), requests=requests, gap=gap,
                    provider=a.provider)
        if doubao or a.variant:
            flags = (f' --provider doubao --speaker-id "{voice}"' if doubao else "")
            flags += f" --variant {a.variant}" if a.variant else ""
            _cli.report(next=f'确认后：python scripts/voice/synth.py --workdir "{wd}"{flags} --yes')
        return
    key = B.require_key() if doubao else C.require_key()
    cache = os.path.join(wd, "cache")
    out = os.path.join(wd, "out" + ("_" + a.variant if a.variant else ""))
    os.makedirs(cache, exist_ok=True)
    os.makedirs(out, exist_ok=True)
    workers = 1 if doubao else max(1, min(a.workers, C.WORKERS, len(paras)))
    print("共 %d 段，并发 %d，提交间隔 %.1fs" % (len(paras), workers, C.SUBMIT_INTERVAL), flush=True)
    nq = 0
    if not doubao:
        nq = (sum(r["input"]["text"].count("[curious]") for r in requests) if plan else
              (sum(C.tag_questions(p).count(C.QUESTION_TAG) for p in paras) if C.QUESTION_TAG else 0))
        print(("显式疑问标签 %d 处" % nq) if plan else
              ("问句 %d 个%s" % (nq, "，句前加标签 %s" % C.QUESTION_TAG if nq else "")), flush=True)

    t0 = time.time()
    notes, cached = [], 0
    results = [None] * len(paras)
    errors = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        def jobs():
            shared = {}
            if doubao:
                # 每次只提交一段，鉴权失败时没有排队请求会继续发送。
                for i, body in enumerate(requests):
                    if keys[i] not in shared:
                        shared[keys[i]] = ex.submit(synth_doubao, body, key, cache, "段%d" % (i + 1),
                                                    os.path.join(wd, "usage-tts.jsonl"))
                    yield shared[keys[i]], i
                return
            futs = []
            for i, p in enumerate(paras):
                if plan:
                    if keys[i] not in shared:
                        shared[keys[i]] = ex.submit(synth_text, p, voice, key, cache, "段%d" % (i + 1),
                                                    request=requests[i], receipt=os.path.join(wd, "usage-tts.jsonl"))
                    futs.append((shared[keys[i]], i))
                else:
                    futs.append((ex.submit(synth_text, p, voice, key, cache, "段%d" % (i + 1)), i))
            yield from futs

        for f, i in jobs():
            try:
                path, n, hit = f.result()
                results[i] = path
                notes += n
                cached += hit
            except Fatal as e:
                _cli.fail(_cli.KEY_REJECTED, str(e))
            except Exception as e:
                errors.append("段%d：%s" % (i + 1, e))
    if errors:
        print("以下段落失败，未拼接（其余段已缓存，重跑只会补失败的）：")
        for e in errors:
            print("  ", e)
        _cli.report(failed_segments=errors)
        sys.exit(_cli.REMOTE_FAILED)

    if not doubao and not a.keep_fillers:
        import fillers
        def _clean(i):
            return fillers.clean(results[i], paras[i], key, cache, "段%d" % (i + 1), write_wav, read_wav)
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futures = {}
            for i, path in enumerate(results):
                if path not in futures:
                    futures[path] = ex.submit(_clean, i)
            cleaned = [futures[path].result() for path in results]
        results = [c[0] for c in cleaned]
        for c in cleaned:
            notes += ["剪掉多余语气词 " + n for n in c[1]]

    gap_key = ("%.9g" % gap) if plan or doubao else ("%.2f" % gap)
    fp = hashlib.sha256("|".join(os.path.basename(p) for p in results).encode()).hexdigest()[:16] + "|" + gap_key
    try:
        arch = archive_previous(out, fp)
        if arch:
            print("上一版已存到：", arch, flush=True)
    except OSError as e:
        print("注意：旧版本没能存档（%s），继续" % e, flush=True)
    segs, merged, t = [], [], 0.0
    sr = C.SAMPLE_RATE
    for i, (p, txt) in enumerate(zip(results, paras), 1):
        x, sr = read_wav(p)
        sp = os.path.join(out, "seg_%02d.wav" % i)
        safe_write_wav(sp, x, sr)
        x, cut = trim(x, sr)
        if merged:
            merged.append(np.zeros(int(gap * sr), np.int16))
            t += int(gap * sr) / sr
        start = t
        merged.append(x)
        t += len(x) / sr
        segs.append({"i": i, "chars": len(re.sub(r"\s+", "", txt)), "start": round(start, 3), "end": round(t, 3),
                     "trim_start": round(cut / sr, 3), "text": txt, "audio_sha": _util.file_sha(sp)})
        if doubao:
            segs[-1].update({"delivery": {k: v for k, v in requests[i - 1]["req_params"].items() if k != "text"},
                             "tags": [], "request_sha": keys[i - 1]})
        elif plan:
            segs[-1].update({"delivery": {k: v for k, v in requests[i - 1]["input"].items() if k != "text"},
                             "tags": plan["groups"][i - 1]["tags"], "request_sha": keys[i - 1]})
    try:
        safe_write_wav(os.path.join(out, "merged.wav"), np.concatenate(merged), sr)
    except Locked as e:
        print("\n" + str(e))
        _cli.report(locked=os.path.join(out, "merged.wav"))
        sys.exit(_cli.FILE_LOCKED)
    with open(os.path.join(out, "timeline.json"), "w", encoding="utf-8") as f:
        json.dump({"voice_id": voice, "provider": a.provider, "model": B.MODEL if doubao else C.MODEL,
                   **({"resource_id": B.RESOURCE} if doubao else {}),
                   "instruction": None if plan or doubao else C.INSTRUCTION,
                   "delivery_plan_sha": plan["sha"] if plan else None,
                   "question_tag": "" if plan or doubao else C.QUESTION_TAG, "questions": nq, "gap": gap, "fingerprint": fp,
                   "audio_sha": _util.file_sha(os.path.join(out, "merged.wav")),
                   "total_seconds": round(t, 3), "segments": segs}, f, ensure_ascii=False, indent=1)
    if plan:
        shutil.copy2(os.path.join(wd, D.FILENAME), os.path.join(out, D.FILENAME))
    if not a.variant:
        C.update_meta(wd, voice_id=voice, voice_provider=a.provider, audio=os.path.join(out, "merged.wav"), total_seconds=round(t, 3),
                      segments=len(paras))
    print("\n完成：%d 段，合计 %.1f 秒，耗时 %.1fs（命中缓存 %d 段）" % (len(paras), t, time.time() - t0, cached))
    print("合并文件：", os.path.join(out, "merged.wav"))
    for n in notes:
        print("注意：", n)
    _cli.report(merged=os.path.join(out, "merged.wav"), timeline=os.path.join(out, "timeline.json"),
                segments=len(paras), total_seconds=round(t, 3), cached=cached, notes=notes, provider=a.provider)
    if a.variant:
        _cli.report(next=f'python scripts/voice/align_words.py --workdir "{wd}" --out out_{a.variant} --yes')


if __name__ == "__main__":
    _cli.run(main)
