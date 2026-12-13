"""Offline check of PCM size fields and transport after shell capture."""
import base64
import io
from pathlib import Path
import subprocess
import sys
import wave

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/packaging/audio_preview.py"


def test_listening_copy(tmp_path):
    source = tmp_path / "试听.wav"
    with wave.open(str(source), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(b"\x00\x00" * 8000 + b"\x00\x08" * 8000)
    original = source.read_bytes()

    def run(*args):
        return subprocess.run([sys.executable, str(SCRIPT), str(source), *args], capture_output=True)

    result = run("--start", ".5", "--duration", ".25", "--base64")
    assert result.returncode == 0, result.stderr
    data = base64.b64decode(result.stdout.strip(), validate=True)
    assert int.from_bytes(data[4:8], "little") == len(data) - 8
    with wave.open(io.BytesIO(data)) as wav:
        assert wav.getnframes() == 4000
        assert wav.readframes(4000) == b"\x00\x08" * 4000
    target = tmp_path / "stereo.wav"
    assert run("--stereo", "--out", str(target)).returncode == 0
    with wave.open(str(target)) as wav:
        assert (wav.getnchannels(), wav.getframerate(), wav.getnframes()) == (2, 48000, 48000)
    assert run("--out", str(source)).returncode != 0
    assert source.read_bytes() == original
    assert run("--start", "5", "--base64").returncode != 0
    assert run("--duration", "nan", "--base64").returncode != 0
