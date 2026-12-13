"""豆包复刻配音离线验证：python -X utf8 tests/voice/test_doubao.py。"""
import base64
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path[:0] = [str(SCRIPTS), str(SCRIPTS / "voice")]
import doubao as B
import doubao_voice
import align_words
import synth


def stream(*rows):
    return io.BytesIO(b"\n".join(json.dumps(r).encode() for r in rows) + b"\n")


PCM = b"\x10\x10\xf0\xf0" * 2400
FRAME = {"code": 0, "data": base64.b64encode(PCM).decode()}
DONE = {"code": 20000000, "usage": {"text_words": 4}}


class DoubaoTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.copy = "这里测试口播？"
        self.write("copy.txt", self.copy)
        self.write("delivery-plan.json", json.dumps({"version": 1, "groups": [{
            "text": self.copy, "instruction": "朋友聊天", "tags": [{"at": "这里", "tag": "[curious]"}],
            "params": {"rate": 1.15, "seed": 3}}]}, ensure_ascii=False))
        self.env = {**os.environ, "USERPROFILE": tmp.name, "HOME": tmp.name, "DH_WORKSPACE": tmp.name,
                    "DOUBAO_VOICE_API_KEY": "", "DOUBAO_VOICE_SPEAKER_ID": "", "DASHSCOPE_API_KEY": "",
                    "BL_KEY_FILE": ""}

    def write(self, name, text):
        (self.work / name).write_text(text, encoding="utf-8")

    def cli(self, script, *args):
        r = subprocess.run([sys.executable, str(SCRIPTS / script), *args, "--json"],
                           capture_output=True, encoding="utf-8", env=self.env)
        return r, json.loads(r.stdout.splitlines()[-1])

    def test_pipeline_preview_preserves_provider_and_blocks_before_paid_calls(self):
        args = ("voice", "--workdir", str(self.work), "--provider", "doubao", "--speaker-id", "S_demo",
                "--variant", "doubao")
        r, j = self.cli("pipeline.py", *args)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(j["preview"])
        self.assertEqual(j["provider"], "doubao")
        self.assertIn("--provider doubao --speaker-id S_demo --variant doubao --yes", j["next"])
        self.assertNotIn("[curious]", r.stdout)
        self.assertFalse((self.work / "out_doubao").exists())
        r, j = self.cli("pipeline.py", *args, "--yes")
        self.assertEqual((r.returncode, j["failed_step"]), (3, "检查百炼识别密钥"))
        r, j = self.cli("voice/synth.py", *args[1:], "--yes")
        self.assertEqual(r.returncode, 3)
        self.assertIn("豆包", j["error"])

    def test_synth_reads_complete_stream_and_reuses_its_own_cache(self):
        self.assertEqual(self.cli("voice/split_text.py", "--workdir", str(self.work))[0].returncode, 0)
        self.write("voice.json", '{"voice_id":"bailian-existing"}')
        args = ["synth.py", "--workdir", str(self.work), "--provider", "doubao", "--speaker-id", "S_demo",
                "--variant", "doubao", "--yes"]

        def fake_open(request):
            self.assertEqual(request.full_url, B.TTS_URL)
            headers = dict((key.lower(), value) for key, value in request.header_items())
            self.assertEqual(headers["x-api-resource-id"], "seed-icl-2.0")
            self.assertEqual(headers["x-api-key"], "dummy-key")
            body = json.loads(request.data)["req_params"]
            self.assertEqual(body["speaker"], "S_demo")
            self.assertEqual(body["text"], self.copy)
            self.assertEqual(body["audio_params"]["speech_rate"], 15)
            self.assertNotIn("seed", body)
            self.assertNotIn("context_texts", body["additions"])
            return stream(FRAME, FRAME, DONE)

        with patch.object(B, "require_key", return_value="dummy-key"), patch.object(B, "_open", side_effect=fake_open) as call:
            with patch.object(sys, "argv", args):
                synth.main()
                synth.main()
            self.assertEqual(call.call_count, 1)
        out = self.work / "out_doubao"
        with wave.open(str(out / "merged.wav")) as wav:
            self.assertEqual((wav.getframerate(), wav.getnchannels(), wav.getsampwidth()), (48000, 1, 2))
            self.assertEqual(wav.readframes(wav.getnframes()), PCM * 2)
        timeline = json.loads((out / "timeline.json").read_text(encoding="utf-8"))
        receipt = json.loads((self.work / "usage-tts.jsonl").read_text(encoding="utf-8"))
        self.assertEqual((timeline["provider"], receipt["usage"]["text_words"]), ("doubao", 4))
        self.assertNotIn("dummy-key", json.dumps(receipt))
        self.assertNotEqual(timeline["segments"][0]["request_sha"], synth.cache_key(self.copy, "S_demo"))
        self.assertEqual(json.loads((self.work / "voice.json").read_text())["voice_id"], "bailian-existing")
        self.assertFalse((self.work / "out").exists())
        asr = {"text": self.copy, "words": [{"text": self.copy, "word": self.copy, "begin": 0.0, "end": 0.2}]}
        with patch.object(align_words.C, "require_key", return_value="dummy-bailian"), \
                patch.object(align_words.asr, "transcribe", return_value=asr):
            with patch.object(sys, "argv", ["align_words.py", "--workdir", str(self.work), "--out", "out_doubao", "--yes"]):
                align_words.main()
        r, j = self.cli("voice/verify_audio.py", "--workdir", str(self.work), "--out", "out_doubao")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(j["segments"][0]["match"], 1.0)
        self.assertTrue((out / "words.json").exists() and (out / "verify.json").exists())

    def test_partial_or_failed_stream_does_not_create_cache(self):
        body = B.request_body(self.copy, "S_demo")
        for frames in ([FRAME], [FRAME, {"code": 45000000, "message": "quota exceeded for types: concurrency"}]):
            with patch.object(B, "_open", return_value=stream(*frames)) as call:
                with self.assertRaises(B.Error):
                    synth.synth_doubao(body, "dummy-key", str(self.work), "test", str(self.work / "usage.jsonl"))
                self.assertEqual(call.call_count, 1)
            self.assertEqual(list(self.work.glob("*.wav")), [])
            self.assertFalse((self.work / "usage.jsonl").exists())

    def test_status_uses_custom_id_and_omits_signed_url(self):
        def fake_open(request):
            self.assertTrue(request.full_url.endswith("/get_voice"))
            self.assertEqual(json.loads(request.data), {"speaker_id": "custom_speaker_id", "custom_speaker_id": "oldx_demo"})
            return stream({"status": 2, "speaker_status": [{"model_type": 5, "demo_audio": "https://example.test/private"}]})

        with patch.object(B, "require_key", return_value="dummy-key"), patch.object(B, "_open", side_effect=fake_open):
            with patch.object(sys, "argv", ["doubao_voice.py", "status", "--postpaid", "--speaker-id", "oldx_demo"]):
                with patch.object(doubao_voice._cli, "report") as report:
                    doubao_voice.main()
                    result = report.call_args.kwargs
                    self.assertTrue(result["ready"] and result["has_demo"])
                    self.assertNotIn("private", json.dumps(result))

    def test_training_upload_requires_yes(self):
        sample = self.work / "sample.wav"
        with wave.open(str(sample), "wb") as wav:
            wav.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
            wav.writeframes(PCM * 60)
        args = ["doubao_voice.py", "train", "--speaker-id", "S_demo", "--sample", str(sample),
                "--demo-text", self.copy]

        def fake_open(request):
            self.assertTrue(request.full_url.endswith("/voice_clone"))
            body = json.loads(request.data)
            self.assertEqual((body["speaker_id"], body["language"], body["extra_params"]["demo_text"]),
                             ("S_demo", 0, self.copy))
            self.assertEqual(base64.b64decode(body["audio"]["data"]), sample.read_bytes())
            return stream({"status": 1})

        with patch.object(B, "require_key", return_value="dummy-key") as key, \
                patch.object(B, "_open", side_effect=fake_open) as call:
            with patch.object(sys, "argv", args):
                doubao_voice.main()
            key.assert_not_called()
            call.assert_not_called()
            with patch.object(sys, "argv", args + ["--yes"]):
                doubao_voice.main()
            call.assert_called_once()


if __name__ == "__main__":
    unittest.main()
