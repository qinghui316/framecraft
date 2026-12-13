"""把一条口播的素材放进 Remotion 工程（由 assets/remotion-template 复制出来的目录）。

  python remotion_prepare.py <工程目录> --presenter 人物.mp4 --voice 原声.wav --words words.json [--subs subs.json] [--copy 文案.txt]
  python remotion_prepare.py <工程目录> --mode longform --voice 原声.wav --words words.json
  python remotion_prepare.py <工程目录> --mode promo --duration 20 [--bgm 音乐.mp3]

做四件事：
- 人物视频复制到 public/presenter.mp4；原声转成双声道 48k 写到 public/voice.wav
  （单声道文件进了 Remotion 会被压低 3 分贝，所以原声和音效都存成双声道）；
- 逐词时间复制到 src/data/words.json；
- 字幕写成 src/data/captions.json（没给 --subs 就现生成：有 --copy 用 captions_from_copy.py 按原文一句一条、保留标点；没有才用 subs_from_words.py）；
- 画面尺寸、帧率、时长、音效音量写进 src/data/film.json。音效音量按原声的典型峰值算：
  音效文件的峰值都是 1，乘上这个音量后比人声低 --sfx-db 分贝（默认 15）。
  画面尺寸：--size 1920x1080 指定成片尺寸（竖屏人物做横屏片时必须给）；不给时沿用 film.json 里已有的尺寸，
  都没有才用人物视频的尺寸。重跑不会再把画面改回人物视频的尺寸。
- 字幕：src/data/captions.locked 存在（或给了 --keep-captions）时不重新生成，手改过的 captions.json 保留；
  逐词时间里带 edit.gaps（timeline_edit.py 产出）时，标了 hide_captions 的空档里不显示字幕。
- 帧率：--fps 60 指定成片帧率并记进 film.json（lockFps），以后重跑不会被改回人物视频的帧率（实测改成 60 后重跑被打回 24）。
- 锁定的字幕：captions.locked 存在时保留手改的 captions.json，但逐词时间变了（例如 timeline_edit 删插了空档）字幕的时间就全错了，
  所以生成字幕时把逐词时间的指纹记进 captions.meta.json，锁定时发现指纹对不上就在输出里报 captions_stale（不自动覆盖）。
- 背景音乐（--bgm 音乐文件）：从 --bgm-offset 秒处截成成片长度，写到 public/bgm.wav；音乐比成片短时自动按小节接长
  （开头原样、中段整小节循环、曲子原本的结尾对成片结尾，接缝处 0.25 秒等功率交叉淡化，最后 1.5 秒淡出）；音量写进 film.json 的 bgmGain，
  让音乐比人声低 --bgm-db 分贝（默认 12；以前默认 18，用户反馈太小）；用 librosa 测节拍写进 src/data/beats.json
  （tempo、beats、downbeats，成片时间轴上的秒）。工程里 lib/beats 的 snap/bar/beatInfo 读它。
人物与长片模式在 public/sfx 下没有音效文件时合成一套（落定、提示、划过、敲键）；public/fonts/sub.ttf 不存在时复制一个字幕字体进去
（--font 指定，否则在本机找阿里巴巴普惠体，再不行用黑体）。
"""
import argparse
import hashlib
import json
import math
import shutil
import subprocess
import sys
import wave
from pathlib import Path

import cv2
import numpy as np
from scipy import signal

from _audio import SR, decode_stereo, loop_track
from _common import ffmpeg_exe

HERE = Path(__file__).parent
DEFAULT_VOICE_PEAK = 0.25


def _env(n, attack=0.004, decay=18.0):
    t = np.arange(n) / SR
    return np.minimum(1, t / attack) * np.exp(-decay * t)


def sfx_pop():
    n = int(0.09 * SR)
    t = np.arange(n) / SR
    f = 620 * np.exp(-14 * t) + 190
    return np.sin(2 * np.pi * np.cumsum(f) / SR) * _env(n, decay=34)


def sfx_ding():
    n = int(0.42 * SR)
    t = np.arange(n) / SR
    return (np.sin(2 * np.pi * 1318 * t) + 0.45 * np.sin(2 * np.pi * 2637 * t)) * _env(n, decay=9)


def sfx_whoosh(up):
    n = int(0.3 * SR)
    noise = np.random.default_rng(7).standard_normal(n)
    out, lo = np.zeros(n), 0.0
    for i in range(n):                                    # 一阶低通，截止频率随时间扫动
        p = i / n if up else 1 - i / n
        lo += (0.02 + 0.22 * p) * (noise[i] - lo)
        out[i] = lo
    return out * np.sin(np.pi * np.arange(n) / n) ** 1.5


def sfx_key(seed):
    n = int(0.03 * SR)
    rng = np.random.default_rng(seed)
    t = np.arange(n) / SR
    return (rng.standard_normal(n) * 0.5 + np.sin(2 * np.pi * (1900 + 300 * rng.random()) * t)) * _env(n, attack=0.001, decay=160)


def write_sfx(folder):
    folder.mkdir(parents=True, exist_ok=True)
    made = []
    sounds = {"pop": sfx_pop(), "ding": sfx_ding(), "whoosh_in": sfx_whoosh(True), "whoosh_out": sfx_whoosh(False),
              "key0": sfx_key(0), "key1": sfx_key(1), "key2": sfx_key(2)}
    highpass = signal.butter(2, 180, btype="highpass", fs=SR, output="sos")
    for name, x in sounds.items():
        f = folder / f"{name}.wav"
        if f.exists():
            continue
        x = signal.sosfilt(highpass, x)
        x = x / (np.abs(x).max() + 1e-9)                   # 峰值统一成 1，响度在工程里用音量控制
        x = np.concatenate([x, np.zeros(int(0.05 * SR))])
        o = wave.open(str(f), "wb")
        o.setnchannels(2), o.setsampwidth(2), o.setframerate(SR)
        o.writeframes(np.repeat((x * 32767).astype(np.int16), 2).tobytes())
        o.close()
        made.append(name)
    return made


def voice_peak(path):
    w = wave.open(str(path))
    if w.getsampwidth() != 2:
        sys.exit("原声需要是 16 位 wav")
    x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    w.close()
    return float(np.percentile(np.abs(x), 99.5))          # 人声的典型峰值


def _rms_active(x):
    fr = 2048
    e = np.array([np.sqrt(np.mean(x[i:i + fr] ** 2)) for i in range(0, max(1, len(x) - fr), fr)])
    e = e[e > np.percentile(e, 40)] if len(e) > 10 else e
    return float(np.sqrt(np.mean(e ** 2))) + 1e-9


def loop_bed(src, duration, offset):
    """音乐比成片短时按小节接长：返回 (双声道 float 数组, 说明)；够长或测不出节拍时返回 None"""
    try:
        import librosa
    except ImportError:
        return None
    y, sr = librosa.load(str(src), sr=SR, mono=False)
    y = np.atleast_2d(y).T[int(offset * SR):]
    if len(y) / SR >= duration + 1:
        return None
    tempo, bt = librosa.beat.beat_track(y=librosa.to_mono(y.T), sr=SR, units="time")
    tempo = float(np.atleast_1d(tempo)[0])
    if tempo <= 0 or len(bt) < 16:
        return None
    bar, b0, X = 4 * 60 / tempo, float(bt[0]), int(0.25 * SR)
    nbars = int((len(y) / SR - b0) / bar)
    B = lambda n: int((b0 + n * bar) * SR)
    head_end, loop_a = max(4, int(nbars * 0.7)), max(2, int(nbars * 0.25))
    head, loop = y[:B(head_end)], y[B(loop_a):B(head_end)]
    best = None
    for k in range(0, 40):
        for n in range(loop_a + 1, nbars):
            tot = (len(head) + k * len(loop) + len(y) - B(n) - (k + 1) * X) / SR
            if tot <= duration + 1 and (best is None or duration + 1 - tot < best[0]):
                best = (duration + 1 - tot, k, n)
    if best is None:
        return None
    _, k, n = best
    t = np.linspace(0, np.pi / 2, X)[:, None]
    bed = head
    for p in [loop] * k + [y[B(n):]]:
        bed = np.concatenate([bed[:-X], bed[-X:] * np.cos(t) + p[:X] * np.sin(t), p[X:]])
    need = int((duration + 1) * SR)
    bed = np.concatenate([bed, np.zeros((max(0, need - len(bed)), bed.shape[1]))])[:need]
    f = int(1.5 * SR)
    bed[-f:] *= np.linspace(1, 0, f)[:, None]
    if bed.shape[1] == 1:
        bed = np.repeat(bed, 2, 1)
    return bed, f"音乐 {len(y) / SR:.1f} 秒比成片短，按小节（{tempo:.1f} BPM）循环中段 {k} 次接到 {duration:.1f} 秒，结尾用曲子原本的收尾"


def _beat_diagnostics(audio, beat_times, tempo, phase, duration):
    metrics = {"lowBandPhaseOffsetMs": None, "phaseWarning": None, "breaks": [], "dropouts": []}
    if tempo <= 0 or len(beat_times) < 4:
        return metrics
    hop = 0.005
    duration = min(duration, len(audio) / SR)
    audio = audio[:round(duration * SR)]
    frames = len(audio) // round(hop * SR)
    if frames < 10:
        return metrics

    def frame_power(samples):
        bins = samples.reshape(frames, -1)
        return np.einsum("ij,ij->i", bins, bins) / bins.shape[1]

    audio = audio[:frames * round(hop * SR)]
    full_power = frame_power(audio)
    low_sr = SR // 6
    low_audio = signal.resample_poly(audio, 1, 6)
    lowpass = signal.butter(3, 150, btype="lowpass", fs=low_sr, output="sos")
    low_power = frame_power(signal.sosfiltfilt(lowpass, low_audio))

    # 拍点缺失时按相邻的拍距补齐网格。长静音不会把后续小节编号向前挤。
    step = 60 / tempo
    intervals = np.diff(beat_times)
    counts = np.maximum(1, np.rint(intervals / step).astype(int))
    indices = np.r_[0, np.cumsum(counts)]
    step = float(np.polyfit(indices, beat_times, 1)[0])
    origin = float(np.median(beat_times - indices * step))
    phase_index = indices[phase]
    first_index = int(np.floor(-origin / step)) - 1
    last_index = int(np.ceil((duration - origin) / step)) + 1
    grid_indices = np.arange(first_index, last_index + 1)
    grid = origin + grid_indices * step

    def onset(power):
        smoothed = np.convolve(np.sqrt(power), [0.25, 0.5, 0.25], mode="same")
        return np.maximum(0, np.diff(smoothed, prepend=smoothed[0]))

    full_onset, low_onset = onset(full_power), onset(low_power)
    radius = round(min(0.16, step / 3) / hop)
    peaks = []
    for at in grid:
        center = round(at / hop)
        lo, hi = center - radius, center + radius + 1
        if lo < 1 or hi > frames:
            continue
        a = lo + int(np.argmax(full_onset[lo:hi]))
        b = lo + int(np.argmax(low_onset[lo:hi]))
        peaks.append((a - center, b - a, full_onset[a], low_onset[b]))

    if peaks:
        peaks = np.asarray(peaks)
        full_floor, low_floor = np.maximum(1e-6, 0.2 * np.percentile(peaks[:, 2:], 75, axis=0))
        strong = peaks[:, 2] > full_floor
        if np.any(strong):
            # 以全频起音分隔相邻拍的能量，保留起音前一个采样格。
            grid += (float(np.median(peaks[strong, 0])) - 1) * hop
        shared = strong & (peaks[:, 3] > low_floor)
        if shared.sum() >= 3:
            lag = peaks[shared, 1] * hop
            lag = (lag + step / 2) % step - step / 2
            offset_ms = round(float(np.median(lag)) * 1000, 1)
            metrics["lowBandPhaseOffsetMs"] = offset_ms
            if abs(offset_ms) > 20:
                direction = "滞后" if offset_ms > 0 else "提前"
                metrics["phaseWarning"] = f"150 Hz 以下低频起音比全频起音{direction} {abs(offset_ms):.1f} ms，超过 20 ms。"

    edges = np.clip(np.rint(grid / hop).astype(int), 0, frames)
    lengths = np.diff(edges)
    cumulative = np.r_[0, np.cumsum(full_power, dtype=np.float64)]
    energy = np.diff(cumulative[edges])
    complete = (grid[:-1] >= 0) & (grid[1:] <= frames * hop) & (lengths > 0)
    power = energy / np.maximum(1, lengths)
    if not np.any(complete):
        return metrics
    loud = complete & (power > max(1e-12, np.percentile(power[complete], 75) * 10 ** (-8 / 10)))
    starts = np.flatnonzero(loud[:-1] & loud[1:])
    if not len(starts):
        return metrics
    body_start, body_end = int(starts[0]), int(starts[-1]) + 2
    reference = float(np.median(power[body_start:body_end][loud[body_start:body_end]]))

    bars = [i for i in range(len(power) - 3)
            if (grid_indices[i] - phase_index) % 4 == 0 and complete[i:i + 4].all()]
    body_bars = [(bar, energy[i:i + 4].sum() / lengths[i:i + 4].sum()) for bar, i in enumerate(bars)
                 if body_start <= i and i + 4 <= body_end]
    if body_bars:
        bar_reference = np.median([p for _, p in body_bars])
        if bar_reference > 1e-12:
            metrics["breaks"] = [bar for bar, p in body_bars if p <= bar_reference * 10 ** (-2.5 / 10)]

    quiet = power <= reference * 10 ** (-13 / 10)
    i = body_start + 1
    tail = bars[-1] if bars else len(power) - 4
    recovery = reference * 10 ** (-6 / 10)
    while i < min(tail, body_end):
        if not quiet[i]:
            i += 1
            continue
        start = i
        while i < body_end and quiet[i]:
            i += 1
        if (1 <= i - start <= 8 and i <= tail and i < body_end
                and power[start - 1] >= recovery and power[i] >= recovery):
            metrics["dropouts"].append({"start": round(float(grid[start]), 3),
                                        "end": round(float(grid[i]), 3), "beats": i - start})
    return metrics


def prepare_bgm(src, out_wav, beats_json, offset, duration, voice_wav, below_db):
    """截音乐（太短就按小节接长）、算音量（比人声低 below_db 分贝）、测节拍。返回 (bgmGain, beats, 接长说明)"""
    if voice_wav is None:
        track = decode_stereo(src)
        start, length = round(offset * SR), round(duration * SR)
        bed = loop_track(track, start, length, SR // 4)
        note = "等功率循环补足配乐时长" if len(track) - start < length else None
        looped = (bed, note)
    else:
        looped = loop_bed(src, duration, offset)
    if looped:
        bed, note = looped
        o = wave.open(str(out_wav), "wb")
        o.setnchannels(2), o.setsampwidth(2), o.setframerate(SR)
        o.writeframes((np.clip(bed, -1, 1) * 32767).astype(np.int16).tobytes())
        o.close()
        src, offset = out_wav, 0.0          # 节拍按接长后的音乐测，直接对齐成片
    else:
        note = None
        subprocess.run([ffmpeg_exe(), "-v", "error", "-y", "-ss", f"{offset:.3f}", "-i", str(src), "-t", f"{duration + 1:.3f}",
                        "-ac", "2", "-ar", str(SR), "-c:a", "pcm_s16le", str(out_wav)], check=True)
    def read(p):
        w = wave.open(str(p))
        x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
        ch = w.getnchannels()
        w.close()
        return x.reshape(-1, ch).mean(1)
    rendered = read(out_wav)
    gain = 1.0 if voice_wav is None else _rms_active(read(voice_wav)) / _rms_active(rendered) * 10 ** (-below_db / 20)
    beats = {"tempo": 0, "offset": offset, "beats": [], "downbeats": [],
             "lowBandPhaseOffsetMs": None, "phaseWarning": None, "breaks": [], "dropouts": []}
    try:
        import librosa
        y, sr = librosa.load(str(src), sr=22050, mono=True)
        tempo, bt = librosa.beat.beat_track(y=y, sr=sr, units="time")
        on = librosa.onset.onset_strength(y=y, sr=sr)
        ot = librosa.times_like(on, sr=sr)
        strength = np.interp(bt, ot, on)
        phase = int(np.argmax([strength[i::4].mean() for i in range(4)])) if len(bt) >= 8 else 0
        to_film = lambda xs: [round(float(v) - offset, 3) for v in xs if 0 <= float(v) - offset <= duration + 1]
        tempo = float(np.atleast_1d(tempo)[0])
        beats.update(tempo=round(tempo, 1), beats=to_film(bt), downbeats=to_film(bt[phase::4]))
    except Exception as e:                                   # 没装 librosa 也能用，只是没有节拍
        beats["error"] = f"节拍没测出来：{e}"
    else:
        beats.update(_beat_diagnostics(rendered, bt - offset, tempo, phase, duration))
    beats_json.write_text(json.dumps(beats, ensure_ascii=False), encoding="utf-8")
    return round(gain, 4), beats, note


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("project")
    ap.add_argument("--mode", choices=("avatar", "longform", "promo"), default="avatar")
    ap.add_argument("--duration", type=float, help="无配音 promo 的成片时长（秒）")
    ap.add_argument("--presenter")
    ap.add_argument("--voice")
    ap.add_argument("--words")
    ap.add_argument("--subs")
    ap.add_argument("--copy")
    ap.add_argument("--max-chars", type=int, help="字幕一条最多多少字（按原文做时默认 22，横屏；竖屏用 14 左右）")
    ap.add_argument("--sfx-db", type=float, default=15.0)
    ap.add_argument("--font", help="字幕字体文件（ttf/otf）")
    ap.add_argument("--size", help="成片尺寸，例如 1920x1080（竖屏人物做横屏片时必须给）")
    ap.add_argument("--fps", type=int, help="成片帧率，例如 60（记进 film.json，重跑不会被改回人物视频的帧率）")
    ap.add_argument("--keep-captions", action="store_true", help="不重新生成字幕，保留手改过的 captions.json")
    ap.add_argument("--bgm", help="背景音乐文件")
    ap.add_argument("--bgm-db", type=float, default=12.0, help="音乐比人声低多少分贝（默认 12）")
    ap.add_argument("--bgm-offset", type=float, default=0.0, help="从音乐的第几秒开始用（让音乐的高潮对上某句话）")
    a = ap.parse_args()

    has_presenter, has_voice = a.mode == "avatar", bool(a.voice)
    if has_presenter and not a.presenter:
        ap.error("avatar 需要 --presenter")
    if a.mode != "promo" and not (has_voice and a.words):
        ap.error(f"{a.mode} 需要 --voice 和 --words")
    if a.mode == "promo" and bool(a.words) != has_voice:
        ap.error("promo 的 --voice 和 --words 必须同时提供")
    if not has_voice and (a.duration is None or not math.isfinite(a.duration) or a.duration <= 0):
        ap.error("无配音的 promo 需要大于 0 的 --duration")
    if a.duration is not None and has_voice:
        ap.error("--duration 仅用于无配音的 promo")
    if not has_voice and (not math.isfinite(a.bgm_offset) or a.bgm_offset < 0):
        ap.error("--bgm-offset 必须是非负秒数")

    proj = Path(a.project)
    pub, data = proj / "public", proj / "src" / "data"
    if not (proj / "package.json").is_file():
        sys.exit(f"{proj} 不是 Remotion 工程目录（先把 assets/remotion-template 复制过来）")
    pub.mkdir(exist_ok=True), data.mkdir(parents=True, exist_ok=True)
    film_path = data / "film.json"
    film = json.loads(film_path.read_text(encoding="utf-8")) if film_path.is_file() else {}
    if film.get("mode", "avatar") != a.mode:
        film.pop("lockSize", None)
        film.pop("lockFps", None)
    if has_presenter:
        shutil.copy2(a.presenter, pub / "presenter.mp4")
    voice_wav = pub / "voice.wav" if has_voice else None
    if has_voice:
        cmd = [ffmpeg_exe(), "-v", "error", "-y", "-i", a.voice]
        if has_presenter:
            cmd += ["-af", "pan=stereo|c0=c0|c1=c0"]
        else:
            cmd += ["-ac", "2"]
        subprocess.run([*cmd, "-ar", str(SR), "-c:a", "pcm_s16le", str(voice_wav)], check=True)
    words = json.loads(Path(a.words).read_text(encoding="utf-8-sig")) if has_voice else []
    if isinstance(words, list):
        words = {"words": words}
    (data / "words.json").write_text(json.dumps({"words": words["words"], **({"edit": words["edit"]} if words.get("edit") else {})}, ensure_ascii=False), encoding="utf-8")

    keep = has_voice and film.get("hasVoice") is not False and (a.keep_captions or (data / "captions.locked").exists())
    captions_path = data / "captions.json"
    words_sha = hashlib.sha1(json.dumps(words["words"], sort_keys=True).encode("utf-8")).hexdigest()[:12]
    meta_path = data / "captions.meta.json"
    old_sha = json.loads(meta_path.read_text(encoding="utf-8")).get("words_sha") if meta_path.is_file() else None
    captions_stale = bool(keep and captions_path.is_file() and old_sha and old_sha != words_sha)
    subs_path = Path(a.subs) if a.subs else data / "_subs.json"
    if keep and captions_path.is_file():
        caps = json.loads(captions_path.read_text(encoding="utf-8"))
    else:
        subs = []
        if has_voice:
            if not a.subs:
                if a.copy:      # 有原文案：一句一条、保留标点
                    cmd = [sys.executable, str(HERE / "captions_from_copy.py"), a.words, "--copy", a.copy, "--out", str(subs_path), "--max-chars", str(a.max_chars or 22)]
                else:           # 按识别结果和停顿分行
                    cmd = [sys.executable, str(HERE / "subs_from_words.py"), a.words, "--out", str(subs_path), "--max-chars", str(a.max_chars or 15)]
                subprocess.run(cmd, check=True, capture_output=True)
            subs = json.loads(subs_path.read_text(encoding="utf-8"))
            if not a.subs:
                subs_path.unlink()
        caps = [{"text": s["text"], "startMs": round(s["start"] * 1000), "endMs": round(s["end"] * 1000), "timestampMs": None,
                 "confidence": None} for s in subs]
        # 标了 hide_captions 的空档（插外部片段时）里不显示字幕：跨进空档的那条截到空档开始
        for g in (words.get("edit") or {}).get("gaps", []):
            if g.get("hide_captions"):
                gs, ge = g["start"] * 1000, g["end"] * 1000
                for c in caps:
                    if c["startMs"] < gs < c["endMs"]:
                        c["endMs"] = round(gs - 30)
                caps = [c for c in caps if not (gs <= c["startMs"] < ge)]
        captions_path.write_text(json.dumps(caps, ensure_ascii=False, indent=1), encoding="utf-8")
        meta_path.write_text(json.dumps({"words_sha": words_sha}), encoding="utf-8")

    duration, peak = a.duration, DEFAULT_VOICE_PEAK
    if has_voice:
        with wave.open(str(voice_wav)) as w:
            duration = w.getnframes() / w.getframerate()
        peak = voice_peak(voice_wav)
    base_width, base_height, base_fps = 1920, 1080, 30
    if has_presenter:
        cap = cv2.VideoCapture(str(a.presenter))
        base_width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        base_height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        source_fps = cap.get(cv2.CAP_PROP_FPS)
        frames = cap.get(cv2.CAP_PROP_FRAME_COUNT)
        cap.release()
        if source_fps <= 0:
            sys.exit(f"无法读取人物视频帧率：{a.presenter}")
        base_fps = round(source_fps)
        duration = min(duration, frames / source_fps)
        film["presenter"] = {"width": base_width, "height": base_height}
    else:
        film.pop("presenter", None)
    if a.size:
        sw, sh = (int(v) for v in a.size.lower().split("x"))
    elif film.get("width") and film.get("lockSize"):
        sw, sh = film["width"], film["height"]
    else:
        sw, sh = base_width, base_height
    fps = a.fps or (film.get("fps") if film.get("lockFps") else None) or base_fps
    sfx_gain = round(peak * 10 ** (-a.sfx_db / 20), 4)
    film.update(mode=a.mode, hasPresenter=has_presenter, hasVoice=has_voice,
                width=sw, height=sh, lockSize=bool(a.size or film.get("lockSize")), fps=fps,
                lockFps=bool(a.fps or film.get("lockFps")), duration=round(duration, 3),
                sfxVolume=sfx_gain, sfxGain=sfx_gain)
    film_path.write_text(json.dumps(film, ensure_ascii=False, indent=1), encoding="utf-8")
    if a.bgm:
        film["bgmGain"], beats, bgm_note = prepare_bgm(a.bgm, pub / "bgm.wav", data / "beats.json", a.bgm_offset, film["duration"], voice_wav, a.bgm_db)
        film["bgm"] = {"file": Path(a.bgm).name, "offset": a.bgm_offset, "belowVoiceDb": a.bgm_db, "tempo": beats.get("tempo"), **({"looped": bgm_note} if bgm_note else {})}
        film_path.write_text(json.dumps(film, ensure_ascii=False, indent=1), encoding="utf-8")
    elif not (data / "beats.json").exists():
        (data / "beats.json").write_text(json.dumps({"tempo": 0, "offset": 0, "beats": [], "downbeats": []}), encoding="utf-8")
    if not (data / "aliases.json").exists():
        (data / "aliases.json").write_text("{}", encoding="utf-8")
    made = [] if a.mode == "promo" else write_sfx(pub / "sfx")
    font = pub / "fonts" / "sub.ttf"
    if a.font or (has_voice and not font.exists()):
        home = Path.home() / "AppData/Local/Microsoft/Windows/Fonts"
        cands = [a.font] if a.font else [home / "AlibabaPuHuiTi-3-85-Bold.ttf", "C:/Windows/Fonts/AlibabaPuHuiTi-3-85-Bold.ttf", "C:/Windows/Fonts/simhei.ttf"]
        src = next((Path(c) for c in cands if c and Path(c).is_file()), None)
        if src is None:
            sys.exit("找不到字幕字体，用 --font 指定一个 ttf/otf 文件")
        font.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, font)
        film["subtitleFont"] = src.name
    if captions_stale:
        print("注意：captions.locked 锁定的字幕是按旧的逐词时间做的（逐词时间已经变了，多半是空档改过），字幕时间会对不上。"
              "删掉 src/data/captions.locked 重跑让它重新生成，再把手改的地方重新改一遍。", file=sys.stderr)
    print(json.dumps({"film": film, "captions": len(caps), "captions_kept": bool(keep), "captions_stale": captions_stale, "voice_peak": round(peak, 4), "sfx_below_voice_db": a.sfx_db,
                      "sfx_made": made, "font": film.get("subtitleFont")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
