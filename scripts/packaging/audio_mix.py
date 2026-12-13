"""Render a 48 kHz stereo master from narration, scored music, and Foley cues."""

import argparse
import json
import math
import sys
import tempfile
from collections import Counter
from functools import lru_cache
from pathlib import Path

import numpy as np

from _audio import BGM_MODES, SR, TRUE_PEAK_LIMIT, decode_stereo, ffmpeg, loop_track, measure_levels, pcm_input
from _common import publish_staged_file

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from state_ctl import atomic_json, file_sha256

VOCAL_NOTCH = "equalizer=f=2200:t=q:w=1.2:g=-3"
RATE_CYCLE = (0.965, 1.02, 0.985, 1.04, 0.975, 1.01)
PAN_CYCLE = (-0.22, 0.20, -0.14, 0.22)


def finite(value):
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("Audio plan numbers must be finite")
    return value


def samples(seconds):
    seconds = finite(seconds)
    if seconds < 0:
        raise ValueError("Audio times must be non-negative")
    return round(seconds * SR)


def gain(db):
    return 10 ** (finite(db) / 20)


def input_file(name, *roots):
    path = Path(name)
    candidates = (path,) if path.is_absolute() else tuple(root / path for root in roots)
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise FileNotFoundError(f"Audio file not found: {name}")


def library_dir(plan, key, default, project):
    path = Path(plan.get(key, Path.home() / ".onecut" / default)).expanduser()
    return project / path


def fade(n):
    phase = np.linspace(0, np.pi / 2, n, dtype=np.float32)[:, None]
    return np.sin(phase), np.cos(phase)


def normalize(clip, target):
    measured, _ = measure_levels(pcm=clip, true_peak=False)
    return gain(finite(target) - measured) if measured > -70 else 1.0


def add_music(master, plan, project, has_voice, resolve_file=input_file):
    total = len(master)
    segments = plan.get("segments")
    if segments is None and plan.get("file"):
        segments = [{**plan, "startSec": 0, "endSec": total / SR}]
    if not segments:
        raise ValueError(f"{plan['bgmMode']} requires a music file or segments")

    windows = []
    for segment in segments:
        start, end = samples(segment["startSec"]), samples(segment["endSec"])
        if end <= start:
            raise ValueError("Music endSec must be greater than startSec")
        if start < total:
            windows.append((start, min(end, total), segment))
    if not windows:
        raise ValueError("No music segments intersect the timeline")
    windows.sort(key=lambda window: window[0])

    crossfade = samples(plan.get("crossfadeSec", 3.5))
    overlaps = [0]
    for (start, end, _), (next_start, next_end, _) in zip(windows, windows[1:]):
        if next_start < end:
            raise ValueError("Music segments must not overlap. Use crossfadeSec at adjacent cuts.")
        overlaps.append(min(crossfade, (end - start) // 2, (next_end - next_start) // 2) if end == next_start else 0)
    overlaps.append(0)

    pool = library_dir(plan, "poolDir", "music", project)
    notch = plan.get("vocalNotchFilter", VOCAL_NOTCH if has_voice else None)

    @lru_cache(maxsize=2)
    def load(path):
        return decode_stereo(path, notch)

    for index, (start, end, segment) in enumerate(windows):
        source = resolve_file(segment["file"], pool, project)
        track = load(source)
        tail = samples(segment.get("trimTailSec", plan.get("trimTailSec", 0)))
        if tail:
            track = track[:-tail]
        nominal_length = end - start
        fade_in, fade_out = overlaps[index:index + 2]
        clip = loop_track(track, samples(segment.get("offsetSec", 0)), nominal_length + fade_out,
                          samples(segment.get("loopCrossfadeSec", plan.get("loopCrossfadeSec", 0.25))))
        target = segment.get("targetLufs", plan.get("targetBgmLufs", -30 if has_voice else -16))
        clip *= normalize(clip[:nominal_length], target)
        if fade_in:
            clip[:fade_in] *= fade(fade_in)[0]
        if fade_out:
            clip[-fade_out:] *= fade(fade_out)[1]

        lead = min(nominal_length, samples(segment.get("fadeInStartSec", 0)))
        attack = min(nominal_length - lead, samples(segment.get("fadeInDurSec", 0)))
        release = min(len(clip), samples(segment.get("fadeOutDurSec", 0)))
        clip[:lead] = 0
        if attack:
            clip[lead:lead + attack] *= fade(attack)[0]
        if release:
            clip[-release:] *= fade(release)[1]
        master[start:end + fade_out] += clip


def dropout_windows(spans):
    if not isinstance(spans, list):
        raise ValueError("dropouts must be an array")
    for span in spans:
        if not isinstance(span, dict):
            raise ValueError("Each dropout must be an object")
        start, end = finite(span["fromSec"]), finite(span["toSec"])
        if start < 0 or end <= start:
            raise ValueError("Music dropout times must satisfy 0 <= fromSec < toSec")
        depth = finite(span.get("gainDb", -14))
        if depth > 0:
            raise ValueError("Music dropout gainDb must be nonpositive")
        mute = span.get("mute", False)
        if not isinstance(mute, bool):
            raise ValueError("Music dropout mute must be a boolean")
        yield samples(start), samples(end), samples(span.get("fadeSec", 0.085)), 0.0 if mute else gain(depth)


def apply_dropouts(music, windows):
    envelope = np.ones(len(music), dtype=np.float32)
    for start, end, ramp, floor in windows:
        first, last = max(0, start - ramp), min(len(music), end + ramp)
        if end == start or last <= first:
            continue
        region = envelope[first:last]
        if ramp:
            indices = np.arange(first, last)
            edge = np.maximum(0, np.maximum(start - indices, indices - end)) / ramp
            curve = floor + (1 - floor) * (1 - np.cos(np.pi * edge)) / 2
        else:
            curve = floor
        # Overlapping windows take the strongest attenuation at each sample.
        np.minimum(region, curve, out=region)
    music *= envelope[:, None]


def prepare_foley(path, spec, highpass, presence_lift=0):
    filters = f"highpass=f={highpass}:poles=2,highpass=f={highpass}:poles=2"
    if presence_lift:
        filters += f",treble=g={presence_lift}:f=3000"
    clip = decode_stereo(path, filters)
    limit = min(len(clip), samples(spec.get("maxSec", 0.4)))
    if limit == 0:
        raise ValueError("Foley maxSec must allow at least one sample")
    window = min(limit, samples(spec.get("extractPeakWindowSec", 0)))
    if window:
        energy = np.r_[0, np.cumsum(np.sum(clip ** 2, axis=1), dtype=np.float64)]
        start = int(np.argmax(energy[window:] - energy[:-window]))
        clip = clip[start:start + window].copy()
    else:
        audible = np.flatnonzero(np.max(np.abs(clip), axis=1) > 0.003)
        start = max(0, audible[0] - samples(0.004)) if len(audible) else 0
        clip = clip[start:start + limit].copy()
    edge = min(len(clip) // 3, samples(0.09 if window else 0.015))
    if edge:
        fade_in, fade_out = fade(edge)
        clip[:edge] *= fade_in ** 2
        clip[-edge:] *= fade_out ** 2
    peak = np.abs(clip).max()
    if peak > 1e-6:
        clip *= 0.7 / peak
    return clip


def validate_foley_source(spec, require_recorded):
    declared = any(key in spec for key in ("sourceType", "source", "license"))
    if not declared and not require_recorded:
        return
    if spec.get("sourceType") not in ("recorded", "synthetic", "library"):
        raise ValueError("Foley sourceType must be recorded, synthetic or library")
    if require_recorded and spec["sourceType"] != "recorded":
        raise ValueError("Foley plan calls for recorded sources")
    for key in ("source", "license"):
        if not isinstance(spec.get(key), str) or not spec[key].strip():
            raise ValueError(f"Foley provenance requires {key}")


def add_foley(master, plan, project, event_data, resolve_file=input_file):
    config = plan.get("foley", {})
    if not config.get("enabled", True):
        return []
    if isinstance(event_data, dict):
        event_data = event_data["events"]
    events = []
    for event in event_data:
        if isinstance(event, dict):
            pan = finite(event["pan"]) if "pan" in event else None
            if pan is not None and not -1 <= pan <= 1:
                raise ValueError("Foley event pan must be in [-1, 1]")
            events.append((samples(event["timeSec"]), event["kind"], pan))
        else:
            events.append((samples(event[0]), event[1], None))
    if not events:
        return []
    events.sort(key=lambda event: event[0])
    mapping = config.get("mapping", {})
    library = library_dir(plan, "sfxDir", "sfx", project)
    highpass = finite(config.get("highpassHz", 220))
    presence_lift = finite(config.get("presenceLiftDb", 0))
    room_delay = samples(finite(config.get("roomDelayMs", 14)) / 1000)
    room_gain = finite(config.get("roomGain", 0.18))
    min_gap = samples(config.get("minGapSec", 0.12))
    bank, counts = {}, Counter()
    placed, last = [], -min_gap
    for start, kind, pan in events:
        if start >= len(master) or start - last < min_gap:
            continue
        if kind not in mapping:
            raise ValueError(f"Foley kind is not mapped: {kind}")
        spec = mapping[kind]
        if kind not in bank:
            validate_foley_source(spec, config.get("requireRecorded", False))
            bank[kind] = [prepare_foley(resolve_file(name, library, project), spec, highpass, presence_lift)
                          for name in spec["files"]]
        clips = bank[kind]
        if not clips:
            raise ValueError(f"Foley kind has no files: {kind}")
        clip = clips[counts[kind] % len(clips)]
        counts[kind] += 1
        rate = RATE_CYCLE[len(placed) % len(RATE_CYCLE)]
        original = np.arange(len(clip))
        positions = np.linspace(0, len(clip) - 1, max(1, round(len(clip) / rate)))
        clip = np.column_stack([np.interp(positions, original, channel) for channel in clip.T])
        # The legacy cycle uses half-depth balance. Explicit pans use the full range.
        if pan is None:
            pan = PAN_CYCLE[len(placed) % len(PAN_CYCLE)] / 2
        level = finite(spec.get("gain", 0.08))
        end = min(len(master), start + len(clip))
        master[start:end] += clip[:end - start] * (level * (1 - max(pan, 0)), level * (1 + min(pan, 0)))
        reflection = start + room_delay
        if reflection < len(master):
            end = min(len(master), reflection + len(clip))
            master[reflection:end] += clip[:end - reflection, ::-1] * (level * room_gain)
        placed.append(start)
        last = start
    return placed


def limit_master(master, out, plan):
    target = min(TRUE_PEAK_LIMIT, finite(plan.get("targetTruePeakCeilingDb", -2)))
    ceiling = min(gain(target), finite(plan.get("limiterCeiling", 1)))
    if ceiling <= 0:
        raise ValueError("limiterCeiling must be positive")
    target = 20 * math.log10(ceiling)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".audio-mix-", dir=out.parent) as temp:
        staged = Path(temp) / "limited.wav"
        # 4x oversampling catches inter-sample peaks. Latency compensation
        # keeps the narration and effects aligned to the original frame clock.
        filters = (f"aresample={4 * SR},alimiter=limit={max(0.0625, ceiling):.9f}:attack=5:release=80:"
                   f"level=false:latency=true,aresample={SR},apad=whole_len={len(master)},atrim=end_sample={len(master)}")
        ffmpeg(*pcm_input(), "-af", filters, "-c:a", "pcm_s16le", staged, pcm=master)
        lufs, peak = measure_levels(staged)
        if peak > target:
            # The final downsampling and quantization can reintroduce a small overshoot.
            corrected = Path(temp) / "corrected.wav"
            ffmpeg("-i", staged, "-af", f"volume={target - peak - 0.05:.8f}dB", "-c:a", "pcm_s16le", corrected)
            staged = corrected
            lufs, peak = measure_levels(staged)
        if peak > target:
            raise ValueError(f"Exported true peak {peak:.3f} dBTP exceeds {target:.3f} dBTP")
        publish_staged_file(staged, out)
    return lufs, peak if math.isfinite(peak) else None


def onset_band_stats(music, foley, placed):
    """Pre-limiter stereo bus energy at placed cues, including music ducking and Foley overlap."""
    length = samples(0.060)
    hann = np.hanning(length)[:, None]
    hz = np.fft.rfftfreq(length, 1 / SR)
    band = (hz >= 1000) & (hz <= 6000)
    onsets = []
    for start in placed:
        available = min(length, len(music) - start)
        powers = []
        for bus in (music, foley):
            signal = bus[start:start + available] * hann[:available]
            spectrum = np.fft.rfft(signal, n=length, axis=0)
            powers.append(np.sum(np.abs(spectrum[band]) ** 2))
        bed, effect = powers
        delta = round(10 * math.log10(effect / bed), 2) if bed and effect else None
        onsets.append({"timeSec": start / SR, "samplesUsed": available, "foleyMinusMusicDb": delta})
    return {"windowMs": 60, "bandHz": [1000, 6000], "window": "hann", "onsets": onsets}


def event_window_stats(windows, music, foley, placed, onset_band=None):
    if not windows:
        raise ValueError("--window-stats requires reviewWindows in the audio plan")
    if onset_band is None:
        onset_band = onset_band_stats(music, foley, placed)
    report = []
    for window in windows:
        start, end = samples(window["fromSec"]), samples(window["toSec"])
        if not (0 <= start < end <= len(foley)):
            raise ValueError("Review window lies outside the mix")
        onsets = [onset for t, onset in zip(placed, onset_band["onsets"]) if start <= t < end]
        entry = {**window, "eventCount": len(onsets), "onsets": onsets}
        for name, bus in (("music", music), ("foley", foley)):
            power = np.mean(np.square(bus[start:end], dtype=np.float64))
            entry[name + "RmsDbfs"] = round(10 * math.log10(power), 2) if power else None
        report.append(entry)
    return report


def mix(plan_path, out, voice_path=None, duration=None, events_path=None, window_stats=False, receipt=None):
    inputs = {}

    def resolve_file(name, *roots):
        path = input_file(name, *roots)
        if receipt and str(path) not in inputs:
            if path in (out.resolve(), receipt.resolve()):
                raise ValueError("Mix output would overwrite an audio input")
            inputs[str(path)] = file_sha256(path)
        return path

    if receipt and (receipt.exists() or receipt.resolve() == out.resolve()):
        raise ValueError("Use a new, separate JSON path for the mix receipt")
    plan_path = resolve_file(plan_path, Path.cwd())
    if events_path:
        events_path = resolve_file(events_path, Path.cwd())
    project = plan_path.resolve().parent
    plan = json.loads(plan_path.read_text(encoding="utf-8-sig"))
    mode = plan.get("bgmMode")
    if mode not in BGM_MODES:
        raise ValueError("bgmMode must be pool, custom, composed, or none")
    if voice_path is None and duration is None:
        raise ValueError("--duration is required without --voice")
    voice = decode_stereo(resolve_file(voice_path, Path.cwd())) if voice_path is not None else None
    total = samples(duration) if duration is not None else len(voice)
    if total <= 0:
        raise ValueError("The mix must have a positive duration")
    windows = list(dropout_windows(plan.get("dropouts", [])))
    master = np.zeros((total, 2), dtype=np.float32)
    if voice is not None:
        used = min(len(voice), total)
        clip = voice[:used]
        volume = normalize(clip, plan.get("targetVoiceLufs", -16)) * gain(plan.get("voiceLiftDb", 0))
        np.multiply(clip, volume, out=master[:used])
        del clip, voice
    music = np.zeros_like(master) if windows or window_stats else master
    if mode != "none":
        add_music(music, plan, project, has_voice=voice_path is not None, resolve_file=resolve_file)
        if windows:
            apply_dropouts(music, windows)
        if music is not master:
            master += music
    event_data = (json.loads(events_path.read_text(encoding="utf-8-sig")) if events_path
                  else plan.get("foley", {}).get("events", []))
    foley = np.zeros_like(master) if window_stats else master
    placed = add_foley(foley, plan, project, event_data, resolve_file)
    result = {}
    if window_stats:
        master += foley
        result["onsetBand"] = onset_band_stats(music, foley, placed)
        result["eventWindows"] = event_window_stats(plan.get("reviewWindows"), music, foley, placed, result["onsetBand"])
    lufs, peak = limit_master(master, out, plan)
    if receipt:
        if any(file_sha256(path) != sha for path, sha in inputs.items()):
            raise ValueError("Audio input changed during mix; repeat the mix")
        atomic_json(receipt, {"plan": str(plan_path), "inputs": inputs, "outputSha256": file_sha256(out)})
    return {**result, "outPath": str(out.resolve()), "durationSec": total / SR, "lufs": lufs, "truePeakDb": peak,
            "bgmMode": mode, "foleyCount": len(placed)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--voice", type=Path)
    parser.add_argument("--duration", type=float)
    parser.add_argument("--events", type=Path)
    parser.add_argument("--window-stats", action="store_true", help="Measure pre-limiter music and Foley in reviewWindows")
    parser.add_argument("--receipt", type=Path, help="Save input and output hashes for final assembly")
    args = parser.parse_args()
    try:
        result = mix(args.plan, args.out, args.voice, args.duration, args.events, args.window_stats, args.receipt)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"Audio mix failed: {exc}\n")
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
