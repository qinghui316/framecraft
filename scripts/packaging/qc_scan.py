"""技术层巡检：黑帧、冻结、长静音、时长、真峰值与混音凭据。输出 JSON。

用法：python qc_scan.py <成片> [--expect-duration 62.5]
结果是待人工确认的候选：静态图表或章节卡会被报成冻结，讲者停顿会被报成静音。
宣传片传入工程可查布局和文字。原声同步和人物小窗用 av_check.py，口型需实际播放确认。
"""
import argparse
import filecmp
import json
import math
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from promo_evidence import composition_engine, project_digest, storyboard_starts, validate_composition
from state_ctl import ProjectState, atomic_json, file_sha256

from _audio import BGM_MODES, TRUE_PEAK_LIMIT, measure_levels
from _common import ffmpeg_exe, media_info, parse_fps


def scan(path, black_d, freeze_d, silence_d, *, strict_decode=False):
    if not Path(path).is_file():
        sys.exit(f"文件不存在：{path}")
    info = media_info(path)
    if not info["has_video"] or info["duration"] is None:
        sys.exit(f"读不到视频流或时长，无法巡检：{path}")
    flags = ["-xerror", "-abort_on", "empty_output_stream"] if strict_decode else []
    cmd = [ffmpeg_exe(), "-hide_banner", "-nostats", *flags, "-i", str(path),
           "-vf", f"blackdetect=d={black_d}:pix_th=0.10,freezedetect=n=-60dB:d={freeze_d}"]
    if info["has_audio"]:
        cmd += ["-af", f"silencedetect=n=-50dB:d={silence_d}"]
    cmd += ["-f", "null", "-"]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    err = proc.stderr

    black = [{"start": float(s), "end": float(e)} for s, e in
             re.findall(r"black_start:([\d.]+)\s+black_end:([\d.]+)", err)]
    f_starts = [float(x) for x in re.findall(r"freeze_start:\s*([\d.]+)", err)]
    f_ends = [float(x) for x in re.findall(r"freeze_end:\s*([\d.]+)", err)]
    freeze = [{"start": s, "end": f_ends[i] if i < len(f_ends) else info["duration"]}
              for i, s in enumerate(f_starts)]
    s_starts = [float(x) for x in re.findall(r"silence_start:\s*(-?[\d.]+)", err)]
    s_ends = [float(x) for x in re.findall(r"silence_end:\s*([\d.]+)", err)]
    silence = [{"start": max(0.0, s), "end": s_ends[i] if i < len(s_ends) else info["duration"]}
               for i, s in enumerate(s_starts)]
    result = {"path": str(path), "duration": info["duration"], "has_audio": info["has_audio"],
              "black": black, "freeze": freeze, "silence": silence,
              "failures": ["media_scan_failed"] if proc.returncode else []}
    if info["has_audio"]:
        try:
            lufs, peak = measure_levels(path)
        except ValueError:
            result.update(lufs=None, true_peak_db=None, true_peak_pass=False)
            result["failures"].append("audio_measurement_failed")
        else:
            result.update(lufs=lufs, true_peak_db=peak if math.isfinite(peak) else None,
                          true_peak_pass=peak <= TRUE_PEAK_LIMIT)
            if not result["true_peak_pass"]:
                result["failures"].append("true_peak_above_-1.5dBTP")
    return result


def read_record(path):
    try:
        record = json.loads(path.read_text(encoding="utf-8-sig")) if path else None
    except (OSError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}


def nonempty_text(path):
    try:
        return bool(path and path.read_text(encoding="utf-8-sig").strip())
    except (OSError, ValueError):
        return False


def locate_asset(value, roots):
    if not isinstance(value, str) or not value.strip():
        return None
    path = Path(value)
    candidates = [path] if path.is_absolute() else [root / path for root in roots]
    return next((p for p in candidates if p.is_file() and p.stat().st_size > 0), None)


def mixed_source(meta, mode, plan_path, meta_path, video_path):
    if not meta_path or meta.get("bgmMode", mode) != mode:
        return False
    roots = [meta_path.resolve().parent, plan_path.resolve().parent, plan_path.resolve().parent.parent]
    source = locate_asset(meta.get("audioSource") or meta.get("outPath"), roots)
    if not source or source.samefile(video_path):
        return False
    dry_stems = {"merged", "voice", "voice_final", "voice_edit", "dry", "dry_voice", "voice_dry", "narration"}
    if source.stem.lower().replace("-", "_") in dry_stems:
        return False
    dry_paths = [locate_asset(meta.get("voiceSource"), roots)]
    for root in roots:
        dry_paths.extend(root / rel for rel in ("merged.wav", "audio/merged.wav", "out/merged.wav", "public/voice.wav"))
    return (media_info(source)["has_audio"]
            and not any(p and p.is_file() and filecmp.cmp(source, p, shallow=False) for p in dry_paths))


def check_stillness(video, reading, cuts):
    detector = Path(__file__).resolve().with_name("stillness_check.mjs")
    cmd = ["node", str(detector), "--video", str(video), "--json"]
    if reading is not None:
        cmd.append(f"--reading={reading}")
    if cuts is not None:
        cmd.append(f"--cut={cuts}")
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        report = json.loads(proc.stdout)
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}, "stillness_gate_error"
    if not isinstance(report, dict) or type(report.get("ok")) is not bool:
        return {"ok": False, "error": "Invalid stillness detector report"}, "stillness_gate_error"
    if proc.returncode == 0 and report["ok"]:
        return report, None
    if proc.returncode == 2 and not report["ok"]:
        return report, "stillness_gate_failed"
    report["ok"] = False
    report.setdefault("error", proc.stderr.strip() or f"Unexpected detector exit code {proc.returncode}")
    return report, "stillness_gate_error"


def onecut(cli, *args):
    proc = subprocess.run(["node", str(cli), *map(str, args), "--json"], capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    try:
        result = json.loads(proc.stdout)
    except ValueError:
        return {"exitCode": proc.returncode or 1, "result": {"ok": False, "error": proc.stderr.strip() or "Invalid OneCut JSON"}}
    return {"exitCode": proc.returncode, "result": result}


def inspect_composition(cli, directory, digest, text_free, equivalents, gpu, zones, size):
    engine = composition_engine(directory)
    failures = []
    if engine == "onecut":
        zone_flags = ["--zones", zones.resolve()] if zones else []
        measurements = {"check": onecut(cli, "check", directory, *zone_flags)}
        if not text_free:
            run = onecut(cli, "legible", directory, "--size", "x".join(size), *zone_flags,
                         *(["--gpu"] if gpu else []))
            measurements["legible"] = run["result"]
            if run["exitCode"]:
                failures.append("legible_exit")
    elif engine == "remotion":
        measurements = equivalents.get(digest, {})
    else:
        return {}, ["missing_composition_source"]
    try:
        validate_composition(engine, measurements, digest, text_free, directory=directory)
    except (TypeError, ValueError) as exc:
        failures.append(str(exc))
    return measurements, failures


def promo_scan(args):
    cli = Path(__file__).resolve().parents[2] / "vendor/onecut/cli/om.js"
    video = Path(args.video).resolve()
    problems = []
    report = {"failures": problems, "engineChecks": {}, "route": args.route,
              "result": {}, "diagnostics": {}, "exitCode": None}
    try:
        stream = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                 "stream=width,height,avg_frame_rate,duration", "-of", "json", str(video)],
                                capture_output=True, check=True)
        info = json.loads(stream.stdout)["streams"][0]
        size = [str(info["width"]), str(info["height"])]
        fps = float(parse_fps(info["avg_frame_rate"]))
        report.update(size="x".join(size), fps=fps)
        if min(info["width"], info["height"], fps) <= 0:
            problems.append("invalid_video_format")
        if args.expect_size and report["size"] != args.expect_size.lower():
            problems.append("resolution_mismatch")
        if args.expect_fps is not None and not math.isclose(fps, float(args.expect_fps), abs_tol=.001):
            problems.append("frame_rate_mismatch")

        root = args.dir.resolve() if args.dir else None
        state = ProjectState.load(args.state) if args.state else None
        if state:
            if state.data["mode"] != "promo":
                raise ValueError("Promo QA requires promo state")
            inputs = state.promo_inputs(args.target)
            if inputs["files"].get("video", {}).get("path") != str(video):
                problems.append("registered_video_mismatch")
            if any(not item["sha256"] for item in inputs["files"].values()):
                problems.append("missing_registered_input")
            if root and str(root) not in inputs["compositions"]:
                problems.append("composition_source_mismatch")
            if root is None and len(inputs["compositions"]) == 1:
                root = Path(next(iter(inputs["compositions"])))
            if args.target == "master":
                if state.data.get("finalFps") and not math.isclose(fps, state.data["finalFps"], abs_tol=.001):
                    problems.append("frame_rate_mismatch")
                if state.data["durationSec"] and abs(float(info["duration"]) - state.data["durationSec"]) > .1:
                    problems.append("duration_out_of_tolerance")
        else:
            if not root:
                candidates = [video.parent]
                if video.parent.name == "out":
                    candidates.append(video.parent.parent)
                root = next((p for p in candidates if composition_engine(p) == "onecut"), None)
            inputs = {"files": {"video": {"path": str(video), "sha256": file_sha256(video)}},
                      "compositions": {str(root): project_digest(root)} if root else {}}
        engine = composition_engine(root)
        report.update(engine=engine, inputs=inputs)
        equivalents = {}
        for path in args.check_report:
            measured = json.loads(path.read_text(encoding="utf-8-sig"))
            equivalents[measured["compositionSha256"]] = measured
        if equivalents.keys() - set(inputs["compositions"].values()):
            problems.append("composition_source_mismatch")
        extra = [args.zones, args.audio_plan, args.build_meta, args.credits, *args.check_report]
        report["extraInputs"] = {str(path.resolve()): file_sha256(path) for path in extra if path}
        for directory, digest in inputs["compositions"].items():
            text_free = state.composition_text_free(args.target, directory) if state else args.text_free
            checked, issues = inspect_composition(cli, Path(directory), digest, text_free, equivalents,
                                                  args.gpu, args.zones, size)
            report["engineChecks"][directory] = checked
            problems.extend(issues)

        # Craft measurements are useful even when their native verdict is negative.
        flags = ["--no-strict"]
        if engine == "onecut":
            flags += ["--dir", root, "--route", args.route]
        elif args.route != "continuous":
            flags += ["--route", args.route]
        if args.ref:
            flags += ["--ref", args.ref.resolve()]
        if args.read_windows:
            flags += ["--read-windows", args.read_windows.resolve()]
        try:
            if args.storyboard and args.storyboard.is_file():
                beats = storyboard_starts(args.storyboard)
                flags += ["--shots", ",".join(str(start) for start, _ in beats)]
            native = onecut(cli, "qa", video, *flags)
            report.update(native, diagnostics=native["result"])
        except (OSError, ValueError) as exc:
            report["diagnostics"] = {"error": str(exc)}

        if state:
            changed = ProjectState.load(state.path).promo_inputs(args.target) != inputs
        else:
            changed = (file_sha256(video) != inputs["files"]["video"]["sha256"]
                       or (root and project_digest(root) != inputs["compositions"][str(root)]))
        if changed or any(file_sha256(path) != sha for path, sha in report["extraInputs"].items()):
            problems.append("inputs_changed_during_scan")
    except (OSError, ValueError, TypeError, KeyError, IndexError, ZeroDivisionError, subprocess.CalledProcessError) as exc:
        problems.append(str(exc))
    report["ok"] = not problems
    return report


def main():
    ap = argparse.ArgumentParser(description="黑帧／冻结／静音巡检")
    ap.add_argument("video")
    ap.add_argument("--expect-duration", type=float, help="预期成片时长（秒），偏差超过 0.1s 会标出")
    ap.add_argument("--black", type=float, default=0.1, help="黑帧最短时长")
    ap.add_argument("--freeze", type=float, default=1.0, help="冻结最短时长")
    ap.add_argument("--silence", type=float, default=2.0, help="静音最短时长")
    ap.add_argument("--expected-still", default="", help="已知画面变化很小的时段，例如 64-69,110.8-114（逐行打字的界面、片尾定版）")
    ap.add_argument("--audio-plan", type=Path, help="混音计划 JSON")
    ap.add_argument("--build-meta", type=Path, help="记录主混音来源的构建 JSON")
    ap.add_argument("--credits", type=Path, help="音乐署名文件")
    ap.add_argument("--stillness", action="store_true", help="检测静止、构图停滞和硬切，宣传片仅作诊断")
    ap.add_argument("--reading-windows", help="静止门禁的读字时段（秒），例如 1.5-3.2,8-10")
    ap.add_argument("--cuts", help="静止门禁允许的章节切点（秒），例如 15,42.5")
    ap.add_argument("--promo-qa", action="store_true", help="Run the bundled OneCut encoded-film checks")
    ap.add_argument("--expect-size", help="Promo delivery resolution, e.g. 1920x1080")
    ap.add_argument("--expect-fps", type=parse_fps, help="Promo delivery frame rate")
    ap.add_argument("--text-free", action="store_true", help="Composition has no key text")
    ap.add_argument("--ref", type=Path)
    ap.add_argument("--dir", type=Path, help="Final graphics composition directory")
    ap.add_argument("--route", choices=("continuous", "montage", "hybrid"), default="continuous")
    ap.add_argument("--check-report", type=Path, action="append", default=[], help="Repeat per Remotion composition")
    ap.add_argument("--gpu", action="store_true", help="Use GPU for OneCut motion and text sampling")
    ap.add_argument("--state", type=Path)
    ap.add_argument("--target", default="sample", help="Registered sample, segment id or master")
    ap.add_argument("--zones", type=Path, help="Actual overlay rectangles for OneCut check and legible")
    ap.add_argument("--storyboard", type=Path)
    ap.add_argument("--read-windows", type=Path, help="OneCut reading-window JSON")
    ap.add_argument("--promo-qa-out", type=Path, help="Save the combined, fingerprinted QC report")
    a = ap.parse_args()
    if (a.expect_fps is not None or a.expect_size or a.text_free) and not a.promo_qa:
        ap.error("--expect-fps, --expect-size and --text-free require --promo-qa")
    if a.promo_qa_out:
        if not a.promo_qa or a.promo_qa_out.suffix.lower() != ".json":
            ap.error("--promo-qa-out requires --promo-qa and a JSON destination")
        if a.promo_qa_out.exists():
            ap.error("Use a new QA report path to preserve existing evidence")
    r = scan(a.video, a.black, a.freeze, a.silence, strict_decode=a.promo_qa)
    spans = [tuple(float(v) for v in x.split("-")) for x in a.expected_still.split(",") if "-" in x]
    for f in r["freeze"]:
        f["expected"] = any(s0 - 0.3 <= f["start"] and f["end"] <= s1 + 0.3 for s0, s1 in spans)
    r["freeze_unexpected"] = [f for f in r["freeze"] if not f["expected"]]
    if a.expect_duration is not None and r["duration"] is not None:
        r["duration_diff"] = round(r["duration"] - a.expect_duration, 3)
        r["duration_ok"] = abs(r["duration_diff"]) <= 0.1
    failures = r["failures"]
    if r["black"]:
        failures.append("black_segments_detected")
    if r["freeze_unexpected"]:
        failures.append("unexpected_freeze_detected")
    if r.get("duration_ok") is False:
        failures.append("duration_out_of_tolerance")
    if a.audio_plan or a.build_meta or a.credits:
        plan, meta = read_record(a.audio_plan), read_record(a.build_meta)
        mode = plan.get("bgmMode")
        r["audio_plan_pass"] = mode in BGM_MODES
        if mode == "none":
            reason = plan.get("reason")
            r["mix_pass"] = (isinstance(reason, str) and bool(reason.strip())
                             and (not a.build_meta or bool(meta) and meta.get("bgmMode", mode) == mode))
        else:
            r["mix_pass"] = (r["audio_plan_pass"] and r.get("true_peak_db") is not None
                             and mixed_source(meta, mode, a.audio_plan, a.build_meta, a.video))
        if a.promo_qa and meta:
            if meta.get("audioPlanSha256") and (not a.audio_plan or not a.audio_plan.is_file()
                                               or file_sha256(a.audio_plan) != meta["audioPlanSha256"]):
                r["mix_pass"] = False
            if meta.get("outputSha256") and file_sha256(a.video) != meta["outputSha256"]:
                r["mix_pass"] = False
        r["credits_pass"] = plan.get("creditsRequired") is not True or nonempty_text(a.credits)
        if not r["audio_plan_pass"]:
            failures.append("missing_or_invalid_audio_plan")
        elif not r["mix_pass"]:
            failures.append("bgm_not_mixed_into_master" if mode != "none" else "missing_dry_mix_reason_or_inconsistent_metadata")
        if not r["credits_pass"]:
            failures.append("missing_music_credits")
    if a.stillness:
        report, failure = check_stillness(a.video, a.reading_windows, a.cuts)
        r["stillness_report"] = report
        r["stillness_pass"] = failure is None
        if failure and not a.promo_qa:
            failures.append(failure)
    if a.promo_qa:
        r["promo_qa"] = promo_scan(a)
        if a.target in ("sample", "master") and (not r["has_audio"] or r.get("true_peak_db") is None
                                                  or (r.get("lufs") is None or r["lufs"] <= -70)):
            r["promo_qa"]["failures"].append("inaudible_soundtrack")
            r["promo_qa"]["ok"] = False
        if not r["promo_qa"]["ok"]:
            failures.append("promo_qa_failed")
    r["overall_pass"] = not failures
    if a.promo_qa_out:
        atomic_json(a.promo_qa_out, r)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return int(a.promo_qa and not r["overall_pass"])


if __name__ == "__main__":
    sys.exit(main())
