"""Return one short, seekable PCM WAV for listening to a local media file."""
import argparse
import base64
import io
import math
from pathlib import Path
import wave

from _audio import ffmpeg


def preview(path, start, duration, stereo=False):
    if not path.is_file():
        raise ValueError(f"Local input file required: {path}")
    if not (math.isfinite(start) and start >= 0 and 0 < duration <= 30):
        raise ValueError("Use a nonnegative start and a duration in (0, 30] seconds.")
    channels, rate = (2, 48000) if stereo else (1, 16000)
    pcm, _ = ffmpeg("-nostdin", "-ss", start, "-i", path.resolve(), "-map", "0:a:0",
                    "-t", duration, "-ac", channels, "-ar", rate, "-f", "s16le", "pipe:1")
    if not pcm:
        raise ValueError("The selected interval contains no audio samples.")
    # A seekable buffer lets wave write final RIFF/data sizes even when stdout is a pipe.
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setparams((channels, 2, rate, 0, "NONE", "not compressed"))
        wav.writeframes(pcm)
    return buffer.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--start", type=float, default=0)
    parser.add_argument("--duration", type=float, help="Seconds, default 6 mono or 3 stereo")
    parser.add_argument("--stereo", action="store_true", help="48 kHz stereo for detailed checks")
    dest = parser.add_mutually_exclusive_group(required=True)
    dest.add_argument("--base64", action="store_true", help="Print bare WAV base64 for a native audio block")
    dest.add_argument("--out", type=Path, help="New .wav file")
    args = parser.parse_args()
    try:
        duration = args.duration if args.duration is not None else (3 if args.stereo else 6)
        data = preview(args.input, args.start, duration, args.stereo)
        if args.base64:
            print(base64.b64encode(data).decode("ascii"))
        else:
            if args.out.suffix.lower() != ".wav":
                raise ValueError("Choose a new .wav output path.")
            with args.out.open("xb") as out:
                out.write(data)
    except (ValueError, OSError, wave.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
