"""Assemble a frame-aligned master MP4 from heterogeneous local video segments."""

import argparse
import filecmp
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
from fractions import Fraction
from pathlib import Path

from _audio import BGM_MODES
from _common import ffmpeg_exe, parse_fps, publish_staged_file

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from state_ctl import ProjectState, atomic_json, file_sha256, read_json, timeline, timeline_sha256, validate_span

SYNC_TOLERANCE = 0.05
DRY_STEMS = {"merged", "voice", "voice_final", "voice_edit", "dry", "dry_voice", "voice_dry", "narration"}


def media_command(executable, *args, cwd=None):
    command = [executable, "-v", "error", *map(str, args)]
    proc = subprocess.run(command, cwd=cwd, capture_output=True, encoding="utf-8", errors="replace")
    if proc.returncode:
        raise ValueError(f"{Path(executable).name}: {proc.stderr.strip()}")
    return proc.stdout


def probe(path, ffprobe):
    out = media_command(ffprobe, "-protocol_whitelist", "file,pipe", "-show_streams",
                        "-show_data_hash", "sha256", "-of", "json", path)
    streams = json.loads(out)["streams"]
    return {kind: next((stream for stream in streams if stream["codec_type"] == kind
                        and not stream.get("disposition", {}).get("attached_pic")), None)
            for kind in ("video", "audio")}


def duration(stream):
    if not stream:
        raise ValueError("Expected media stream is missing")
    value = stream.get("duration")
    result = float(value) if value not in (None, "N/A") else 0
    if not math.isfinite(result) or result <= 0:
        raise ValueError("Expected media stream has no positive duration")
    return result


def load_segments(args):
    source = (args.manifest or args.state).resolve()
    if args.state:
        state = ProjectState.load(source)
        manifest = state.manifest()
        plan = state.data["audioPlan"]
        plan = source.parent / plan if plan else None
    else:
        manifest = read_json(source)
        plan = manifest.get("audioPlan") if manifest.get("mode") == "promo" else None
        plan = source.parent / plan if plan else None
    if (manifest.get("mode") == "promo" and not args.allow_draft and plan and args.audio_plan
            and plan.resolve() != args.audio_plan.resolve()):
        raise ValueError("Audio plan does not match the timeline")
    segments, cuts, total = timeline(manifest["segments"], manifest["durationSec"])
    declared_cuts = manifest.get("segmentCuts", cuts)
    if len(declared_cuts) != len(cuts) or any(not math.isclose(float(a), b, rel_tol=0, abs_tol=1e-8)
                                              for a, b in zip(declared_cuts, cuts)):
        raise ValueError("Manifest segmentCuts do not match its timeline")
    for segment in segments:
        path = (source.parent / segment["videoPath"]).resolve()
        if not path.is_file() or file_sha256(path) != segment["sha256"]:
            raise ValueError(f"Missing or changed segment video: {path}")
        segment["videoPath"] = path
    return segments, cuts, total, args.audio_plan or plan, manifest


def audio_input(path, plan, roots, allow_dry):
    mode = "none"
    voice_source = None
    if plan is not None:
        config = read_json(plan)
        mode = config["bgmMode"]
        if mode not in BGM_MODES:
            raise ValueError(f"Invalid bgmMode: {mode!r}")
        if mode != "none" and path is None:
            raise ValueError("The BGM audio plan requires --audio with a master mix")
        voice_source = config.get("voiceSource")
        roots = [plan.parent.resolve(), plan.parent.resolve().parent, *roots]
    if path is not None:
        path = path.resolve()
        if not path.is_file():
            raise ValueError(f"Audio file does not exist: {path}")
    if mode != "none" and not allow_dry:
        dry_names = {f"{stem}.wav" for name in DRY_STEMS for stem in (name, name.replace("_", "-"))}
        dry_paths = {root / folder / name
                     for root in {*roots, path.parent}
                     for folder in ("", "audio", "out", "public", "avatar")
                     for name in dry_names}
        if voice_source:
            dry_paths.update(root / voice_source for root in roots)
        if (path.stem.lower().replace("-", "_") in DRY_STEMS
                or any(dry.is_file() and filecmp.cmp(path, dry, shallow=False) for dry in dry_paths)):
            raise ValueError("BGM is enabled but --audio is dry voice. Supply the master mix or --allow-dry-voice.")
    return path, mode, voice_source


def ass_time(seconds):
    whole, centiseconds = divmod(round(seconds * 100), 100)
    minutes, second = divmod(whole, 60)
    hour, minute = divmod(minutes, 60)
    return f"{hour}:{minute:02d}:{second:02d}.{centiseconds:02d}"


def ass_text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Overlay text must be a non-empty string")
    # Quote tag delimiters and keep literal backslashes from becoming ASS line breaks.
    value = value.replace("\\", "\\\u2060").replace("{", r"\{").replace("}", r"\}")
    return r"\N".join(value.splitlines())


def write_overlay(path, captions, chapters, total):
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Captions,Microsoft YaHei,44,&H00FFFFFF,&H00FFFFFF,&H000E1014,&H00000000,-1,0,0,0,100,100,0,0,1,3,0,5,96,96,0,1
Style: Chapter,Microsoft YaHei,28,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,96,96,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []

    def add(layer, start, end, style, text):
        start, end = validate_span(start, end)
        if end > total + 1e-8:
            raise ValueError(f"{style} ends at {end:g}s after the {total:g}s master")
        events.append(f"Dialogue: {layer},{ass_time(start)},{ass_time(end)},{style},,0,0,0,,{text}\n")

    if captions is not None:
        for cue in read_json(captions):
            add(1, cue["start"], cue["end"], "Captions",
                r"{\pos(960,956)\clip(0,896,1920,1016)}" + ass_text(cue["text"]))
    if chapters is not None:
        cues = [(float(cue.get("start", cue.get("at", cue.get("startSec")))), cue) for cue in read_json(chapters)]
        cues.sort(key=lambda item: item[0])
        if cues:
            add(0, 0, total, "Chapter", r"{\an7\pos(0,1032)\c&H181410&\p1}m 0 0 l 1920 0 1920 48 0 48{\p0}")
        for index, (start, cue) in enumerate(cues):
            next_start = cues[index + 1][0] if index + 1 < len(cues) else total
            end = float(cue.get("end", cue.get("endSec", next_start)))
            if end > next_start + 1e-8:
                raise ValueError("Chapter intervals overlap")
            add(1, start, end, "Chapter",
                r"{\pos(960,1056)\clip(0,1032,1920,1080)}" + ass_text(cue.get("text", cue.get("title", cue.get("name")))))
        if cues:
            # The clip edge advances over the whole master while each label follows its own chapter.
            add(1, 0, total, "Chapter", r"{\an7\pos(0,1032)\clip(0,1032,0,1036)\t(\clip(0,1032,1920,1036))"
                r"\c&H79B7F0&\p1}m 0 0 l 1920 0 1920 4 0 4{\p0}")
    path.write_text(header + "".join(events), encoding="utf-8")


def copy_compatible(streams, size, fps, expected_durations):
    fields = ("codec_name", "codec_tag_string", "pix_fmt", "time_base", "extradata_hash", "sample_aspect_ratio")
    rate = f"{fps.numerator}/{fps.denominator}"
    for stream, expected in zip(streams, expected_durations):
        if ((stream["width"], stream["height"]) != size or stream["pix_fmt"] != "yuv420p"
                or not stream.get("codec_name") or not stream.get("extradata_hash")
                or stream.get("sample_aspect_ratio") not in ("1:1", None)
                or any(data.get("rotation") for data in stream.get("side_data_list", []))
                or not stream.get("nb_frames", "").isdigit()
                or int(stream["nb_frames"]) != round(expected * fps)
                or stream.get("start_time") != "0.000000" or abs(duration(stream) - expected) > 0.001
                or stream.get("avg_frame_rate") != rate or stream.get("r_frame_rate") != rate
                or any(stream.get(key) != streams[0].get(key) for key in fields)):
            return False
    return True


def render_parts(encode, segments, streams, frames, size, fps, overlay, copy):
    width, height = size
    for index, (segment, stream, first, last) in enumerate(zip(segments, streams, frames, frames[1:])):
        frame_count = last - first
        expected = float(frame_count / fps)
        requested = float(segment["endSec"]) - float(segment["startSec"])
        if frame_count <= 0 or abs(expected - requested) > SYNC_TOLERANCE + 1e-8:
            raise ValueError(f"Segment {segment['id']} cannot align to {fps} fps within {SYNC_TOLERANCE}s")
        if duration(stream) < expected - SYNC_TOLERANCE - 1e-8:
            raise ValueError(f"Segment {segment['id']} is shorter than its {expected:g}s timeline slot")
        args = ["-i", segment["videoPath"], "-map", f"0:{stream['index']}", "-an"]
        if copy:
            args += ["-c:v", "copy"]
        else:
            filters = ["setpts=PTS-STARTPTS", f"fps={fps}:start_time=0",
                       f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2:reset_sar=1",
                       f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2", "setsar=1",
                       f"tpad=stop_mode=clone:stop_duration={SYNC_TOLERANCE + float(1 / fps):.9f}",
                       f"trim=end_frame={frame_count}"]
            if overlay:
                # Work from a fixed relative filename so Windows drives, backslashes,
                # apostrophes and Unicode directory names never enter the filter grammar.
                filters += [f"setpts=PTS+{first}", "ass=overlay.ass", f"setpts=PTS-{first}"]
            args += ["-vf", ",".join(filters), "-c:v", "libx264", "-preset", "fast",
                     "-crf", "18", "-pix_fmt", "yuv420p", "-bf", "0", "-video_track_timescale", str(fps.numerator)]
        encode(*args, "-movie_timescale", "1000000", f"part-{index}.mp4")


def assemble(args):
    source = (args.state or args.manifest).resolve()
    source_sha = file_sha256(source)
    segments, cuts, total, plan, manifest = load_segments(args)
    final_promo = manifest.get("mode") == "promo" and not args.allow_draft
    out = args.out.resolve()
    meta_out = (args.meta_out or out.with_name("master-build-meta.json")).resolve()
    inputs = [source, *(segment["videoPath"] for segment in segments),
              *(path.resolve() for path in (args.audio, plan, args.ass, args.captions, args.chapters, args.mix_receipt) if path)]
    if out == meta_out or any(path in (out, meta_out) for path in inputs):
        raise ValueError("Master and metadata outputs must be distinct from each other and all inputs")
    if out.is_dir() or meta_out.is_dir():
        raise ValueError("Master and metadata outputs must be file paths")
    if args.ass and (args.captions or args.chapters):
        raise ValueError("Use --ass or generated overlays from --captions/--chapters")
    plan_sha = file_sha256(plan) if plan else None
    audio, mode, voice_source = audio_input(args.audio, plan, [source.parent, out.parent], args.allow_dry_voice)
    size = tuple(map(int, args.size.lower().split("x")))
    delivery_rate = manifest.get("finalFps") if final_promo else None
    fps = parse_fps(str(args.fps or delivery_rate or (60 if final_promo and args.state else 30)))
    if delivery_rate and fps != parse_fps(str(delivery_rate)):
        raise ValueError("Requested fps differs from registered promo delivery rate")
    if len(size) != 2 or any(value < 2 or value % 2 for value in size) or fps <= 0:
        raise ValueError("--size must be two positive even dimensions (e.g. 1920x1080) and --fps positive")
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise ValueError("ffprobe was not found on PATH")
    ffmpeg = ffmpeg_exe()
    streams = [probe(segment["videoPath"], ffprobe)["video"] for segment in segments]
    if any(stream is None for stream in streams):
        raise ValueError("All segments must have a video stream")
    assembly_inputs = {}
    if final_promo:
        assembly_inputs = {str(path.resolve()): file_sha256(path) for path in
                           (args.audio, args.captions, args.chapters, args.ass) if path}
        if args.mix_receipt:
            receipt = read_json(args.mix_receipt)
            if (not audio or not plan or receipt.get("plan") != str(plan.resolve())
                    or receipt.get("outputSha256") != assembly_inputs[str(audio)]
                    or receipt.get("inputs", {}).get(str(plan.resolve())) != plan_sha
                    or any(file_sha256(path) != sha for path, sha in receipt["inputs"].items())):
                raise ValueError("Mix receipt does not match the registered plan, inputs and audio output")
            assembly_inputs.update(receipt["inputs"])
            assembly_inputs[str(args.mix_receipt.resolve())] = file_sha256(args.mix_receipt)
    if final_promo and (delivery_rate or args.state) and any(parse_fps(stream["avg_frame_rate"]) != fps for stream in streams):
        raise ValueError("Render each promo segment at final fps before assembly")
    if final_promo and audio is None:
        raise ValueError("Final promo requires --audio with the master mix")
    frames = [round(Fraction(str(time)) * fps) for time in (0, *cuts, total)]
    expected_duration = float(frames[-1] / fps)
    if abs(total - expected_duration) > SYNC_TOLERANCE + 1e-8:
        raise ValueError(f"Master duration cannot align to {fps} fps within {SYNC_TOLERANCE}s")
    overlay = bool(args.ass or args.captions or args.chapters)
    copy = not overlay and copy_compatible(streams, size, fps,
                                           [float((b - a) / fps) for a, b in zip(frames, frames[1:])])
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".oldx-assembly-", dir=out.parent) as directory:
        work = Path(directory)

        def encode(*flags):
            return media_command(ffmpeg, "-nostdin", "-xerror", "-filter_threads", "2",
                                 "-protocol_whitelist", "file,pipe", *flags, cwd=work)

        if args.ass:
            shutil.copyfile(args.ass, work / "overlay.ass")
        elif overlay:
            write_overlay(work / "overlay.ass", args.captions, args.chapters, total)
        render_parts(encode, segments, streams, frames, size, fps, overlay, copy)
        # Concat's clock is microseconds. Round absolute boundaries before
        # subtracting so consecutive fractional-frame slots cannot drift.
        offsets = [round(frame / fps * 1_000_000) for frame in frames]
        (work / "parts.txt").write_text(
            "".join(f"file part-{i}.mp4\nduration {(b - a) / 1_000_000:.6f}\n"
                    for i, (a, b) in enumerate(zip(offsets, offsets[1:]))), encoding="utf-8")
        flags = ["-f", "concat", "-safe", "1", "-i", "parts.txt"]
        if audio:
            flags += ["-protocol_whitelist", "file,pipe", "-i", audio, "-map", "1:a:0", "-c:a", "aac", "-b:a", "256k",
                      "-af", f"asetpts=PTS-STARTPTS,apad,atrim=duration={expected_duration:.9f}"]
        staged = work / "master.mp4"
        encode(*flags, "-map", "0:v:0", "-c:v", "copy", "-movie_timescale", "1000000",
               "-movflags", "+faststart", staged.name)
        master_streams = probe(staged, ffprobe)
        actual = duration(master_streams["video"])
        av_delta = abs(duration(master_streams["audio"]) - actual) if audio else 0
        if (abs(actual - expected_duration) > 0.001 or abs(actual - total) > SYNC_TOLERANCE + 1e-8
                or av_delta > SYNC_TOLERANCE + 1e-8
                or parse_fps(master_streams["video"]["avg_frame_rate"]) != fps
                or (master_streams["video"]["width"], master_streams["video"]["height"]) != size):
            raise ValueError(f"Master verification failed: video {actual:.6f}s, expected {total:.6f}s, "
                             f"A/V difference {av_delta:.6f}s")
        for segment in segments:
            if file_sha256(segment["videoPath"]) != segment["sha256"]:
                raise ValueError(f"Segment changed during assembly: {segment['videoPath']}")
        if plan and file_sha256(plan) != plan_sha:
            raise ValueError(f"Audio plan changed during assembly: {plan}")
        if file_sha256(source) != source_sha:
            raise ValueError("Timeline input changed during assembly")
        meta = {"output": out.as_posix(), "outputSha256": file_sha256(staged),
                "timelineSha256": timeline_sha256(segments), "audioPlanSha256": plan_sha,
                "audioSource": audio.as_posix() if audio else None,
                "voiceSource": voice_source, "bgmMode": mode, "allowDryVoice": args.allow_dry_voice,
                "videoMode": "copy" if copy else "normalized", "segmentCount": len(segments),
                "segmentCuts": [float(frame / fps) for frame in frames[1:-1]],
                "segmentHashes": {segment["id"]: segment["sha256"] for segment in segments},
                "durationSec": actual}
        if final_promo:
            if any(file_sha256(path) != sha for path, sha in assembly_inputs.items()):
                raise ValueError("Final audio or overlays changed during assembly")
            meta.update(assemblyInputs=assembly_inputs, finalFps=float(fps))
        meta_out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".oldx-meta-", dir=meta_out.parent) as meta_dir:
            staged_meta = Path(meta_dir) / meta_out.name
            atomic_json(staged_meta, meta)
            publish_staged_file(staged, out)
            publish_staged_file(staged_meta, meta_out)
    return meta


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--manifest", type=Path)
    source.add_argument("--state", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    for name in ("audio", "audio-plan", "captions", "ass", "chapters", "meta-out"):
        parser.add_argument(f"--{name}", type=Path)
    parser.add_argument("--size", default="1920x1080")
    parser.add_argument("--fps", help="Promo state defaults to its delivery rate or 60 fps. Other builds default to 30 fps")
    parser.add_argument("--mix-receipt", type=Path, help="Audio mix input and output fingerprints")
    parser.add_argument("--allow-draft", action="store_true", help="Assemble a preview")
    parser.add_argument("--require-final-gates", action="store_true", help="Accepted for compatibility only")
    parser.add_argument("--allow-dry-voice", action="store_true")
    args = parser.parse_args()
    try:
        result = assemble(args)
    except (OSError, TypeError, ValueError, KeyError, ZeroDivisionError) as exc:
        parser.exit(1, f"Assembly failed: {exc}\n")
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
