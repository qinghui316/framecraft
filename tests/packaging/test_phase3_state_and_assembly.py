"""Offline Phase 3 tests. Run directly with Python or collect with pytest."""

import hashlib
import json
import math
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

SKILL = Path(__file__).resolve().parents[2]
PACKAGING = SKILL / "scripts" / "packaging"
STATE = SKILL / "scripts" / "state_ctl.py"
ASSEMBLE = PACKAGING / "assemble_segments.py"


def run(*args, expect=0, **kwargs):
    proc = subprocess.run(list(map(str, args)), capture_output=True, **kwargs)
    assert proc.returncode == expect, (proc.args, proc.returncode, proc.stdout.decode("utf-8", "replace"),
                                       proc.stderr.decode("utf-8", "replace"))
    return proc


def python_json(script, *args, expect=0):
    return json.loads(run(sys.executable, "-B", script, *args, expect=expect).stdout)


def state(project, command, *args, expect=0):
    return python_json(STATE, command, "--project", project, *args, expect=expect)


def register(project, name, start, end, video=None, tool="external", *, expect=0):
    return state(project, "register-segment", "--id", name, "--start", start, "--end", end,
                 "--tool", tool, "--hook", "画面接力", "--handoff-in", "上段", "--handoff-out", "下段",
                 *([] if video is None else ["--video", video]), expect=expect)


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def file(path, contents="初始内容"):
    path.write_text(contents, encoding="utf-8")
    return path


def test_state_lifecycle_and_stale_reviews():
    with tempfile.TemporaryDirectory(prefix="oldx-state-") as directory:
        project = Path(directory) / "中文 项目"
        initialized = state(project, "init", "--mode", "longform", "--title", "动力，来自哪里？", "--duration", 6)
        assert initialized["title"] == "动力，来自哪里？"
        state_path = project / "state.json"
        initial = state_path.read_bytes()
        assert initial.startswith(b"{") and initialized["title"].encode("utf-8") in initial
        assert state(project, "init", "--mode", "promo", "--title", "duplicate", expect=1)["ok"] is False
        assert state_path.read_bytes() == initial

        missing = project / "missing.png"
        assert state(project, "set-reference", "--path", missing, "--role", "style",
                     "--notes", "找不到", expect=1)["ok"] is False
        reference = file(project / "参考素材.png")
        record = state(project, "set-reference", "--path", reference, "--role", "style", "--notes", "保留构图")
        assert record["sha256"] == hashlib.sha256(reference.read_bytes()).hexdigest()
        assert state(project, "next")["nextAction"]["target"] == "reference"
        script = file(project / "口播稿.md")
        sample = file(project / "sample.mp4")
        first = file(project / "甲.mp4")
        second = file(project / "乙.mp4")
        register(project, "b", 3, 6, tool="live-capture")
        register(project, "a", 0, 2.5, first, "onecut")
        manifest_path = project / "渲染清单.json"
        assert "gap" in state(project, "manifest", "--out", manifest_path, expect=1)["error"]
        assert "overlaps" in register(project, "collision", 2, 4, expect=1)["error"]
        assert "greater than" in register(project, "bad", 0, 0, expect=1)["error"]
        register(project, "a", 0, 3, first, "onecut")
        assert "Register the current video" in state(project, "manifest", "--out", manifest_path, expect=1)["error"]
        register(project, "b", 3, 6, second, "live-capture")
        manifest = state(project, "manifest", "--out", manifest_path)
        assert json.loads(manifest_path.read_text(encoding="utf-8")) == manifest
        assert [item["id"] for item in manifest["segments"]] == ["a", "b"]
        assert manifest["segmentCuts"] == [3] and manifest["durationSec"] == 6
        assert manifest["segments"][0]["videoPath"] == str(first.resolve())

        def approve(target, *args):
            return state(project, "approve", "--target", target, "--evidence", "已核对当前版本", *args)

        for target in ("reference", "sample", "a", "b", "master"):
            approve(target)
        approve("script", "--path", script)
        assert state(project, "next")["nextAction"]["action"] == "assemble"
        master = file(project / "成片.mp4")
        approve("master", "--path", master)
        report_path = write_json(project / "审片.json", {"passed": True})
        state(project, "record-qa", "--target", "a", "--kind", "stillness", "--passed", "true",
              "--report", report_path, "--summary", "构图持续变化")
        state(project, "record-qa", "--target", "master", "--kind", "qc", "--passed", "false",
              "--report", report_path)
        status = state(project, "status")
        assert (status["mode"], status["title"], status["segmentCount"], status["readyCount"]) == (
            "longform", initialized["title"], 2, 2)
        assert status["qa"]["passed"] == status["qa"]["failed"] == 1
        assert status["nextAction"]["kind"] == "qc"
        assert state(project, "next")["nextAction"] == status["nextAction"]
        state(project, "record-qa", "--target", "master", "--kind", "qc", "--passed", "true",
              "--report", report_path)
        assert state(project, "next")["nextAction"]["action"] == "done"

        file(master, "新总装")
        status = state(project, "status")
        assert status["approvals"]["master"]["stale"] and status["qa"]["targets"]["master"]["qc"]["stale"]
        approve("master")
        file(reference, "改过的参考")
        file(script, "修过的文案")
        sample.unlink()
        file(first, "重渲的片段")
        status = state(project, "status")
        assert status["readyCount"] == 1
        assert all(status["approvals"][key]["stale"] for key in ("reference", "script", "sample", "a", "master"))
        assert not status["approvals"]["b"]["stale"]
        assert status["qa"]["stale"] == 2
        assert state(project, "manifest", "--out", manifest_path, expect=1)["ok"] is False
        assert json.loads(manifest_path.read_text(encoding="utf-8")) == manifest
        register(project, "a", 0, 3, first, "onecut")
        assert state(project, "status")["readyCount"] == 2
        assert state(project, "status")["approvals"]["master"]["stale"]
        assert state(project, "manifest", "--out", manifest_path)["segments"][0]["sha256"] != manifest["segments"][0]["sha256"]
    print("State: timeline and hashes verified; edited or deleted inputs invalidate approvals and QA.")


def ffmpeg(*args, **kwargs):
    return run("ffmpeg", "-hide_banner", "-loglevel", "error", *args, **kwargs).stdout


def media_streams(path):
    return json.loads(run("ffprobe", "-v", "error", "-show_streams", "-of", "json", path).stdout)["streams"]


def synthetic(path, width, height, fps, duration=3, second=False):
    frames = bytearray()
    for index in range(round(fps * duration)):
        phase = 2 * math.pi * index / fps / 1.75
        image = np.full((180, 320), 181 if second else 44, dtype=np.uint8)
        if second:
            x = round(242 + 29 * math.sin(phase))
            y = round(80 + 15 * math.cos(phase))
            cv2.circle(image, (x, y), round(37 + 10 * math.cos(phase)), 35, -1)
            cv2.line(image, (x - 26, y + 13), (x + 26, y - 13), 250, 7)
        else:
            x = round(44 + 29 * math.sin(phase))
            y = round(31 + 18 * math.cos(phase))
            cv2.rectangle(image, (x, y), (x + round(94 + 13 * math.cos(phase)), y + 79), 224, -1)
            cv2.circle(image, (x + 32, y + 38), 18, 102, -1)
        frames.extend(image.tobytes())
    ffmpeg("-f", "rawvideo", "-pixel_format", "gray", "-video_size", "320x180", "-framerate", fps,
           "-i", "pipe:0", "-vf", f"scale={width}:{height},setsar=1", "-threads", 4,
           "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", path, input=frames)
    return path


def tone(path, frequency):
    ffmpeg("-f", "lavfi", "-i", f"sine=frequency={frequency}:sample_rate=48000:duration=6", path)
    return path


def test_heterogeneous_assembly_chinese_overlays_and_qc():
    with tempfile.TemporaryDirectory(prefix="oldx-heterogeneous-") as directory:
        project = Path(directory) / "中文 '装配' 项目"
        project.mkdir()
        voice = tone(project / "merged.wav", 330)
        music = tone(project / "配乐.wav", 160)
        plan = write_json(project / "audio-plan.json", {"bgmMode": "custom", "file": music.name, "voiceSource": voice.name})
        mixed = project / "master-mix.wav"
        mix = python_json(PACKAGING / "audio_mix.py", "--plan", plan, "--voice", voice, "--out", mixed)
        assert mix["durationSec"] == 6 and mix["truePeakDb"] <= -2
        state(project, "init", "--mode", "longform", "--title", "两段拼装", "--duration", 6, "--audio-plan", plan)
        first = synthetic(project / "片段 一.mp4", 1280, 720, 24, duration=3.25)
        second = synthetic(project / "片段 二.mp4", 1920, 1080, 30, second=True)
        register(project, "one", 0, 3, first, "ai-video")
        register(project, "two", 3, 6, second, "remotion")
        manifest = project / "render-manifest.json"
        state(project, "manifest", "--out", manifest)
        captions = write_json(project / "字幕.json", [
            {"text": "你好，世界！", "start": 0.5, "end": 2.5},
            {"text": "剪辑之后，继续。", "start": 2.8, "end": 5.5},
        ])
        chapters = write_json(project / "章节.json", [
            {"title": "第一章：移动", "start": 0},
            {"name": "第二章：交接", "at": 3},
        ])
        master = project / "成片.mp4"
        meta_path = project / "master-build-meta.json"
        meta = python_json(ASSEMBLE, "--state", project / "state.json", "--out", master, "--audio", mixed,
                           "--captions", captions, "--chapters", chapters)
        assert json.loads(meta_path.read_text(encoding="utf-8")) == meta
        assert meta["videoMode"] == "normalized" and meta["segmentCount"] == 2 and meta["segmentCuts"] == [3]
        assert meta["bgmMode"] == "custom" and Path(meta["audioSource"]) == mixed and meta["durationSec"] == 6
        assert meta["segmentHashes"] == {"one": hashlib.sha256(first.read_bytes()).hexdigest(),
                                         "two": hashlib.sha256(second.read_bytes()).hexdigest()}
        video, audio = sorted(media_streams(master), key=lambda stream: stream["codec_type"], reverse=True)
        assert (video["width"], video["height"], video["avg_frame_rate"], video["pix_fmt"]) == (1920, 1080, "30/1", "yuv420p")
        av_delta = abs(float(video["duration"]) - float(audio["duration"]))
        assert av_delta <= 0.05
        # Sample the second segment after the cut. The bright glyphs and dark
        # footer both differ from the source background at their own heights.
        raw = ffmpeg("-ss", "4", "-i", master, "-map", "0:v:0", "-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo", "-")
        frame = np.frombuffer(raw, np.uint8).reshape(1080, 1920)
        assert np.count_nonzero(frame[896:1016, 700:1220] > 240) > 100
        assert frame[1040, 100] < 40 and frame[1025, 100] > 170
        assert frame[1034, 100] > 100 and frame[1034, 1700] < 40
        assert np.count_nonzero(frame[1032:1080, 700:1220] > 240) > 100
        cuts = ",".join(map(str, meta["segmentCuts"]))
        qc = python_json(PACKAGING / "qc_scan.py", master, "--audio-plan", plan, "--build-meta", meta_path,
                         "--stillness", "--cuts", cuts, "--expect-duration", 6)
        assert qc["overall_pass"], qc
        report = qc["stillness_report"]
        detected, = report["hardCuts"]["detections"]
        assert detected["registered"] and abs(detected["t"] - 3) <= 1 / 30
        assert report["composition"]["holdShare"] <= report["composition"]["maxShare"]
        direct = json.loads(run("node", PACKAGING / "stillness_check.mjs", "--video", master,
                                "--manifest", manifest, "--json").stdout)
        assert direct["hardCuts"] == report["hardCuts"]
        state(project, "record-qa", "--target", "master", "--path", master, "--kind", "qc", "--passed", "true",
              "--report", write_json(project / "qc.json", qc))
        for target in ("one", "two", "master"):
            state(project, "approve", "--target", target, "--evidence", "离线样片已核对")
        assert state(project, "next")["nextAction"]["action"] == "done"
        register(project, "one", 0, 3, first, "external")
        state(project, "approve", "--target", "one", "--evidence", "重新确认片段来源")
        assert state(project, "next")["nextAction"]["action"] == "assemble"
        print(f"Assembly: 1920x1080 @30fps, A/V delta {av_delta:.3f}s, cut {detected['t']}s registered, "
              f"composition holds {report['composition']['holdShare']:.1%}, overall_pass={qc['overall_pass']}.")


def test_stream_copy_and_dry_voice_guard():
    with tempfile.TemporaryDirectory(prefix="oldx-copy-") as directory:
        project = Path(directory)
        video = synthetic(project / "clip.mp4", 320, 180, 30, duration=31 / 30)
        digest = hashlib.sha256(video.read_bytes()).hexdigest()
        manifest = write_json(project / "manifest.json", {
            "segments": [{"id": f"s{index}", "startSec": index * 31 / 30, "endSec": (index + 1) * 31 / 30,
                          "tool": "external", "videoPath": video.name, "sha256": digest} for index in range(3)],
            "segmentCuts": [31 / 30, 62 / 30], "durationSec": 3.1,
        })
        voice = tone(project / "merged.wav", 330)
        renamed = Path(shutil.copyfile(voice, project / "renamed-mix.wav"))
        plan = write_json(project / "audio-plan.json", {"bgmMode": "custom"})
        master = project / "master.mp4"
        meta_path = project / "custom-meta.json"
        command = (sys.executable, "-B", ASSEMBLE, "--manifest", manifest, "--size", "320x180",
                   "--out", master, "--meta-out", meta_path)
        for dry in (voice, renamed):
            result = run(*command, "--audio-plan", plan, "--audio", dry, expect=1)
            assert b"dry voice" in result.stderr
            assert not master.exists() and not meta_path.exists()
        assert b"requires --audio" in run(*command, "--audio-plan", plan, expect=1).stderr
        silent = json.loads(run(*command).stdout)
        assert silent["videoMode"] == "copy" and silent["audioSource"] is None
        stream, = media_streams(master)
        assert stream["avg_frame_rate"] == "30/1" and float(stream["duration"]) == 3.1
        source_payload = ffmpeg("-i", video, "-map", "0:v:0", "-c:v", "copy", "-f", "h264", "-")
        master_payload = ffmpeg("-i", master, "-map", "0:v:0", "-c:v", "copy", "-f", "h264", "-")
        assert master_payload == source_payload * 3
        ass = file(project / "字幕 '成稿'.ass", """[Script Info]
ScriptType: v4.00+
PlayResX: 320
PlayResY: 180
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, Alignment
Style: Default,Microsoft YaHei,22,&H00FFFFFF,5
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:03.10,Default,,0,0,0,,你好，世界！
""")
        allowed = json.loads(run(*command, "--audio-plan", plan, "--audio", voice,
                                 "--allow-dry-voice", "--ass", ass).stdout)
        assert allowed["allowDryVoice"] and allowed["videoMode"] == "normalized"
        assert allowed["bgmMode"] == "custom" and len(media_streams(master)) == 2
        assert json.loads(meta_path.read_bytes()) == allowed
    print("Fast path: packet payload preserved. Dry original and renamed copy rejected; explicit dry override accepted.")


if __name__ == "__main__":
    tests = (test_state_lifecycle_and_stale_reviews, test_heterogeneous_assembly_chinese_overlays_and_qc,
             test_stream_copy_and_dry_voice_guard)
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    print(f"{len(tests)}/{len(tests)} passed")
