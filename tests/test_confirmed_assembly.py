"""Offline regression checks for preserving confirmed audio and an approved opening."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import wave

import numpy as np

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS / "voice"))
sys.path.insert(0, str(SCRIPTS))
import _util
import assemble_audio as assembly

spec = importlib.util.spec_from_file_location("avatar_finalize", SCRIPTS / "avatar/finalize.py")
finalize = importlib.util.module_from_spec(spec)
spec.loader.exec_module(finalize)
SR = 48000


def write_wav(path, samples):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(SR)
        f.writeframes(np.asarray(samples, dtype=np.int16).tobytes())


def dump(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def tone(seconds, freq=220):
    return (np.sin(np.arange(round(seconds * SR)) * 2 * np.pi * freq / SR) * 9000).astype(np.int16)


class ConfirmedAssemblyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.sources = []
        self.chunks = []
        for i, text in enumerate(("第一句。", "第二句。")):
            source = self.root / f"source{i}"
            out = source / "out"
            samples = np.concatenate((tone(.8, 220+i*40), np.zeros(round(.2*SR), dtype=np.int16)))
            write_wav(out / "merged.wav", samples)
            write_wav(out / "seg_01.wav", samples)
            sha = _util.file_sha(str(out / "merged.wav"))
            segment = {"i": 1, "start": 0, "end": 1, "text": text, "audio_sha": sha}
            dump(out / "timeline.json", {"audio_sha": sha, "total_seconds": 1, "voice_id": "approved-voice", "segments": [segment]})
            dump(out / "words.json", {"audio_sha": sha, "total_seconds": 1,
                 "segments": [{"i": 1, "start": 0, "end": 1, "asr_text": text}],
                 "words": [{"seg": 1, "word": text[:-1], "text": text, "start": 0, "end": .8}]})
            self.sources.append(source)
            self.chunks.append(samples)
        self.wd = self.root / "target"
        self.wd.mkdir()
        (self.wd / "copy.txt").write_text("第一句。\n第二句。", encoding="utf-8")
        self.expected = self.root / "confirmed.wav"
        write_wav(self.expected, np.concatenate((self.chunks[0], np.zeros(round(.3*SR), dtype=np.int16), self.chunks[1])))

    def tearDown(self):
        self.temp.cleanup()

    def test_pcm_is_identical_and_alignment_shifts_by_measured_samples(self):
        result = assembly.assemble(self.wd, self.sources, self.expected)
        self.assertTrue(result["pcm_match"])
        self.assertEqual(assembly.pcm(self.expected), assembly.pcm(self.wd / "out/merged.wav"))
        words = assembly.read(self.wd / "out/words.json")
        self.assertEqual(words["words"][1]["start"], 1.3)
        self.assertEqual(words["words"][1]["end"], 2.1)
        self.assertEqual(words["words"][1]["seg"], 2)
        self.assertEqual(words["audio_sha"], _util.file_sha(str(self.expected)))

    def test_wrong_gap_or_changed_pcm_rejected_before_output(self):
        with self.assertRaisesRegex(ValueError, "exactly match"):
            assembly.assemble(self.wd, self.sources, self.expected, gap=.2)
        self.assertFalse((self.wd / "out").exists())

    def test_missing_source_fingerprint_rejected(self):
        path = self.sources[0] / "out/words.json"
        data = assembly.read(path)
        del data["audio_sha"]
        dump(path, data)
        with self.assertRaisesRegex(ValueError, "fingerprint is missing"):
            assembly.assemble(self.wd, self.sources, self.expected)

    def test_omitted_text_rejected(self):
        (self.wd / "copy.txt").write_text("第一句。", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "cover"):
            assembly.assemble(self.wd, self.sources, self.expected)

    def test_different_voice_rejected(self):
        path = self.sources[1] / "out/timeline.json"
        data = assembly.read(path)
        data["voice_id"] = "other-voice"
        dump(path, data)
        with self.assertRaisesRegex(ValueError, "different voices"):
            assembly.assemble(self.wd, self.sources, self.expected)


class PreserveOpeningTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.wd = Path(self.temp.name)
        audio = self.wd / "out/merged.wav"
        write_wav(audio, np.concatenate([np.concatenate((tone(4.4), np.zeros(round(.6*SR), dtype=np.int16))) for _ in range(4)]))
        dump(audio.parent / "words.json", {"audio_sha": _util.file_sha(str(audio)), "total_seconds": 20,
             "words": [{"seg": 1, "word": "内容", "text": "内容。", "start": i*5, "end": i*5+4.4} for i in range(4)]})

    def tearDown(self):
        self.temp.cleanup()

    def run_plan(self, *extra):
        return subprocess.run([sys.executable, str(SCRIPTS / "avatar/plan_segments.py"), "--workdir", str(self.wd), *extra], capture_output=True)

    def test_prefix_and_remainder_cover_original_pcm_exactly(self):
        result = self.run_plan("--keep-first-seconds", "4.7")
        self.assertEqual(result.returncode, 0, result.stderr)
        plan = assembly.read(self.wd / "avatar/plan.json")
        self.assertEqual(plan["segments"][0]["duration"], 4.7)
        self.assertTrue(all(s["duration"] <= 15 for s in plan["segments"]))
        pcm = b"".join(assembly.pcm(s["audio"])[1] for s in plan["segments"])
        self.assertEqual(pcm, assembly.pcm(self.wd / "out/merged.wav")[1])

    def test_invalid_prefix_rejected(self):
        for value in ("0", "2", "16", "21", "nan"):
            with self.subTest(value=value):
                self.assertEqual(self.run_plan("--keep-first-seconds", value).returncode, 2)

    def test_legacy_default_still_splits(self):
        self.assertEqual(self.run_plan().returncode, 0)
        plan = assembly.read(self.wd / "avatar/plan.json")
        self.assertEqual(plan["keep_first_seconds"], 0)
        self.assertTrue(all(s["duration"] <= 15 for s in plan["segments"]))


class ContinuousAudioJoinTests(unittest.TestCase):
    def test_frame_rounding_does_not_insert_audio_gaps(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.mkv"
            subprocess.run([_util.ffmpeg_exe(), "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=64x64:r=24:d=1.2", "-c:v", "ffv1", str(source)], check=True)
            segments = [{"duration": 1.021} for _ in range(20)]
            approved = root / "approved.wav"
            write_wav(approved, tone(20.42))
            dst = root / "joined.mkv"
            cmd = [_util.ffmpeg_exe(), "-v", "error"]
            for _ in segments:
                cmd += ["-i", str(source)]
            cmd += ["-i", str(approved), "-filter_complex", finalize.continuous_video_filter(segments, 24, 64, 64),
                    "-map", "[v]", "-map", "[a]", "-c:v", "ffv1", "-c:a", "pcm_s16le", str(dst)]
            subprocess.run(cmd, check=True)
            decoded = root / "decoded.wav"
            subprocess.run([_util.ffmpeg_exe(), "-v", "error", "-i", str(dst), "-vn", "-c:a", "pcm_s16le", str(decoded)], check=True)
            self.assertEqual(assembly.pcm(decoded), assembly.pcm(approved))
            import cv2
            cap = cv2.VideoCapture(str(dst))
            frames, fps = cap.get(cv2.CAP_PROP_FRAME_COUNT), cap.get(cv2.CAP_PROP_FPS)
            cap.release()
            self.assertLessEqual(abs(frames/fps-20.42), 1/24)


if __name__ == "__main__":
    unittest.main(verbosity=2)
