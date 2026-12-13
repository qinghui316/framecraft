"""Estimate a four-beat grid and map the dynamics of an audio or video track."""

import argparse
import json
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np
from scipy import signal


RATE = 22050
HOP = 256
ONSET_RATE = RATE / HOP
PITCHES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
KEY_PROFILES = {
    "major": [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88],
    "minor": [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17],
}


def decode(path):
    decoded = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "1", "-ar", str(RATE),
         "-f", "f32le", "-"],
        capture_output=True,
    )
    if decoded.returncode:
        raise ValueError(decoded.stderr.decode("utf-8", errors="replace").strip())
    samples = np.frombuffer(decoded.stdout, dtype="<f4")
    if not len(samples):
        raise ValueError("the audio stream is empty")
    return samples


def onset_envelopes(samples):
    padded = np.pad(samples, (0, max(0, 1024 - len(samples))))
    frequencies, _, spectrum = signal.stft(padded, RATE, nperseg=1024, noverlap=1024 - HOP)
    magnitude = np.log1p(1000 * np.abs(spectrum))
    flux = np.maximum(np.diff(magnitude, axis=1, prepend=0), 0)
    return flux.sum(axis=0), flux[frequencies < 150].sum(axis=0)


def beat_fold(onsets, bpm, divisions=160):
    period = ONSET_RATE * 60 / bpm
    # Bound the phase search for very slow explicit tempos and very short tracks.
    phases = np.linspace(0, min(period, len(onsets) - 1), divisions, endpoint=False)
    times = phases[:, None] + period * np.arange(int((len(onsets) - 1) / period) + 1)
    valid = times < len(onsets) - 1
    values = np.interp(times, np.arange(len(onsets)), onsets) * valid
    means = values.sum(axis=1) / np.maximum(1, valid.sum(axis=1))
    best = int(np.argmax(means))
    return float(means[best]), float(phases[best] / ONSET_RATE)


def estimate_tempo(onsets):
    centered = onsets - onsets.mean()
    correlation = signal.correlate(centered, centered, method="fft")[len(centered) - 1:]
    if len(correlation) < ONSET_RATE or correlation[0] <= 1e-8:
        return None
    correlation /= correlation[0]
    tempos = np.arange(60, 181, 0.25)
    lags = 60 * ONSET_RATE / tempos
    axis = np.arange(len(correlation))
    periodicity = sum(weight * np.interp(lags * multiple, axis, correlation, right=0)
                      for multiple, weight in [(1, 0.65), (2, 0.25), (3, 0.10)])
    if np.max(periodicity) < 0.12:
        return None
    center = tempos[int(np.argmax(periodicity))]
    refined = np.arange(center - 1, center + 1.01, 0.05)
    best = max(refined, key=lambda bpm: beat_fold(onsets, bpm, divisions=48)[0])
    return round(float(best), 2)


def phase(onsets, bpm):
    _, start = beat_fold(onsets, bpm)
    # Keep a beat whose onset straddles the beginning in bar zero.
    return 0.0 if 60 / bpm - start < HOP * 2 / RATE else start


def band(samples, low, high):
    sos = signal.butter(4, [low, high], "bandpass", fs=RATE, output="sos")
    return signal.sosfilt(sos, samples)


def levels(samples, start, span, count):
    edges = np.rint((start + span * np.arange(count + 1)) * RATE).astype(int)
    power = np.concatenate(([0], np.cumsum(np.square(samples, dtype=np.float64))))
    return 10 * np.log10(np.diff(power[edges]) / np.maximum(1, np.diff(edges)) + 1e-10)


def dropout_ranges(beat_levels, body_db, start, beat, first):
    quiet = beat_levels < body_db - 15
    quiet[:first * 4] = False
    edges = np.flatnonzero(np.diff(np.r_[False, quiet, False]))
    return [[round(start + beat * left, 4), round(start + beat * right, 4)]
            for left, right in edges.reshape(-1, 2) if left > 0 and right < len(quiet)]


def estimate_key(samples):
    if len(samples) < 1024 or np.max(np.abs(samples)) < 1e-5:
        return None, None
    frequencies, _, spectrum = signal.stft(samples, RATE, nperseg=min(8192, len(samples)))
    band_mask = (frequencies >= 60) & (frequencies <= 2000)
    notes = np.rint(12 * np.log2(frequencies[band_mask] / 261.6256)).astype(int) % 12
    magnitudes = np.abs(spectrum[band_mask]).mean(axis=1)
    chroma = np.bincount(notes, weights=magnitudes, minlength=12)
    if np.std(chroma) < 1e-8:
        return None, None
    score, key = max((float(np.corrcoef(np.roll(profile, note), chroma)[0, 1]), f"{pitch} {mode}")
                     for note, pitch in enumerate(PITCHES) for mode, profile in KEY_PROFILES.items())
    return key, round(score, 3)


def write_clicks(samples, duration, grid, directory):
    directory.mkdir(parents=True, exist_ok=True)
    beat = grid["barSec"] / 4
    start = grid["beat0"] + (grid["firstFullBar"] or 0) * grid["barSec"]
    stop = min(duration, start + 64 * beat)
    excerpt = samples[round(start * RATE):round(stop * RATE)]
    time = np.arange(round(0.025 * RATE)) / RATE
    beats = {
        frequency: 0.5 * np.sin(2 * np.pi * frequency * time) * np.exp(-time / 0.006)
        for frequency in (1600, 2400)
    }
    paths = {}
    for name, origin in (("full", grid["beat0"]), ("low", grid["beat0Low"])):
        origin = grid["beat0"] if origin is None else origin
        first = int(np.ceil((start - origin - 0.5 / RATE) / beat))
        audio = excerpt.copy() * 0.7
        for i in range(64):
            offset = max(0, round((origin + (first + i) * beat - start) * RATE))
            if offset >= len(audio):
                break
            click = beats[2400 if i % 4 == 0 else 1600]
            size = min(len(click), len(audio) - offset)
            audio[offset:offset + size] += click[:size]
        path = directory / f"click_{name}.wav"
        with wave.open(str(path), "wb") as out:
            out.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
            out.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
        paths[name] = str(path)
    return paths


def analyze(samples, bpm, bars):
    duration = len(samples) / RATE
    full, low = onset_envelopes(samples)
    bpm = bpm if bpm is not None else estimate_tempo(full)
    result = dict(durationSec=round(duration, 4), bpm=bpm, beat0=None, beat0Low=None, lowOffsetMs=None,
                  phaseWarning=False, barSec=None, firstFullBar=None, heaviest8Bars=None, breaks=[], dropouts=[], bars=[])
    key_samples = samples
    if bpm is not None:
        beat = 60 / bpm
        bar = 4 * beat
        start = phase(full, bpm)
        low_start = phase(low, bpm) if np.max(low) > 1e-3 else None
        offset = None if low_start is None else ((low_start - start + beat / 2) % beat - beat / 2) * 1000
        count = max(0, int(np.floor((duration - start + 0.5 / RATE) / bar)))
        result.update(beat0=start, beat0Low=low_start, lowOffsetMs=None if offset is None else round(offset, 1),
                      phaseWarning=offset is not None and abs(offset) > 20, barSec=bar, barCount=count)
        if count:
            full_db = levels(samples, start, bar, count)
            sub_db = levels(band(samples, 30, 120), start, bar, count)
            hats_db = levels(band(samples, 4000, 10000), start, bar, count)
            body_db = float(np.percentile(full_db, 65))
            first = next((i for i, db in enumerate(full_db) if db >= body_db - 1.5), 0)
            window = min(8, count - first)
            heaviest = max(range(first, count - window + 1),
                           key=lambda i: float((full_db[i:i + window] + 0.5 * sub_db[i:i + window]).mean()))
            beat_db = levels(samples, start, beat, 4 * count)
            result.update(
                firstFullBar=first, heaviest8Bars=heaviest,
                breaks=[i for i in range(first + 1, count) if full_db[i] < body_db - 2.5],
                dropouts=dropout_ranges(beat_db, body_db, start, beat, first),
                bars=[dict(bar=i, fromSec=round(start + i * bar, 4), levelDb=round(float(full_db[i]), 1),
                           subDb=round(float(sub_db[i]), 1), hatsDb=round(float(hats_db[i]), 1))
                      for i in range(min(bars, count))],
            )
            key_samples = samples[round((start + heaviest * bar) * RATE):round((start + (heaviest + window) * bar) * RATE)]
    result["key"], result["keyConfidence"] = estimate_key(key_samples)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("track", type=Path)
    parser.add_argument("--bpm", type=float)
    parser.add_argument("--bars", type=int, default=64)
    parser.add_argument("--click", type=Path)
    args = parser.parse_args()
    try:
        samples = decode(args.track)
        result = analyze(samples, args.bpm, args.bars)
        if args.click:
            if result["bpm"] is None:
                raise ValueError("no regular beat detected for the click tracks; supply --bpm to set the grid")
            result["click"] = write_clicks(samples, len(samples) / RATE, result, args.click)
    except (OSError, ValueError) as error:
        sys.exit(str(error))
    for key in ("beat0", "beat0Low", "barSec"):
        if result[key] is not None:
            result[key] = round(result[key], 5)
    result["file"] = str(args.track)
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
