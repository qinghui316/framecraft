"""Shared 48 kHz stereo PCM and EBU R128 helpers."""

import math
import re
import subprocess

import numpy as np

from _common import ffmpeg_exe

SR = 48000
BGM_MODES = ("pool", "custom", "composed", "none")
TRUE_PEAK_LIMIT = -1.5


def ffmpeg(*args, pcm=None):
    raw = None if pcm is None else memoryview(np.ascontiguousarray(pcm, dtype="<f4")).cast("B")
    result = subprocess.run([ffmpeg_exe(), "-hide_banner", "-nostats", "-loglevel", "info", *map(str, args)],
                            input=raw, capture_output=True)
    if result.returncode:
        raise ValueError(result.stderr.decode("utf-8", "replace").strip())
    return result.stdout, result.stderr.decode("utf-8", "replace")


def pcm_input():
    return ("-f", "f32le", "-ar", SR, "-ac", 2, "-i", "pipe:0")


def decode_stereo(path, audio_filter=None):
    filters = ("-af", audio_filter) if audio_filter else ()
    raw, _ = ffmpeg("-i", path, "-map", "0:a:0", *filters, "-ac", 2, "-ar", SR, "-f", "f32le", "pipe:1")
    if not raw:
        raise ValueError(f"Empty audio: {path}")
    return np.frombuffer(raw, dtype="<f4").reshape(-1, 2)


def measure_levels(path=None, *, pcm=None, true_peak=True):
    """Measure unpadded LUFS and, optionally, true peak with sub-0.1 dB precision."""
    inputs = ("-i", path) if pcm is None else pcm_input()
    filters = "ebur128@loudness=framelog=verbose"
    if true_peak:
        # Flush the last partial 100 ms block through the peak meter. Padding comes
        # after the loudness meter, so integrated LUFS uses only the original samples.
        filters += (",apad=pad_dur=0.1,ebur128=peak=true:metadata=1:framelog=verbose,"
                    "ametadata=mode=print:key=lavfi.r128.true_peak:file=-")
    raw, log = ffmpeg(*inputs, "-map", "0:a:0", "-af", filters, "-f", "null", "-", pcm=pcm)
    loudness = re.search(r"ebur128@loudness[^\n]+Summary:\s+Integrated loudness:\s+I:\s+(-?[\d.]+)\s+LUFS", log)
    if not loudness:
        raise ValueError("FFmpeg did not report integrated loudness")
    peak_db = None
    if true_peak:
        peaks = re.findall(rb"lavfi\.r128\.true_peak=([\d.eE+-]+)", raw)
        if not peaks:
            raise ValueError("FFmpeg did not report true peak")
        peak = max(map(float, peaks))
        peak_db = 20 * math.log10(peak) if peak > 0 else -math.inf
    return float(loudness[1]), peak_db


def loop_track(track, start, length, crossfade):
    """Fill a sample window, wrapping with a stereo equal-power crossfade."""
    available = track[start:]
    if not len(available):
        raise ValueError("Audio offset reaches or exceeds the usable source length")
    if len(available) >= length:
        return available[:length].copy()
    output = np.empty((length, 2), dtype=np.float32)
    used = len(available)
    output[:used] = available
    crossfade = min(crossfade, used // 2, len(track) // 2)
    theta = np.linspace(0, np.pi / 2, crossfade, dtype=np.float32)[:, None]
    fade_out, fade_in = np.cos(theta), np.sin(theta)
    while used < length:
        if crossfade:
            output[used - crossfade:used] *= fade_out
            output[used - crossfade:used] += track[:crossfade] * fade_in
        count = min(length - used, len(track) - crossfade)
        output[used:used + count] = track[crossfade:crossfade + count]
        used += count
    return output
