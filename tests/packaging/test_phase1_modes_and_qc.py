"""Offline Phase 1 integration tests. Run with Python or pytest."""

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

SKILL = Path(__file__).resolve().parents[2]
SCRIPTS = SKILL / "scripts" / "packaging"
TEMPLATE = SKILL / "assets" / "remotion-template"
SR = 48000


def run_json(directory, script, *args):
    run = subprocess.run([sys.executable, "-B", str(SCRIPTS / script), *map(str, args)], cwd=directory,
                         capture_output=True, text=True, encoding="utf-8")
    assert run.returncode == 0, (run.stdout, run.stderr)
    return json.loads(run.stdout)


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", *map(str, args)], check=True)


def write_json(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def tone(path, duration=4, frequency=330, audio_filter="anull"):
    ffmpeg("-f", "lavfi", "-i", f"sine=f={frequency}:r={SR}:d={duration}", "-af", audio_filter,
           "-c:a", "pcm_s16le", path)
    return path


def video(path, audio=None, duration=4):
    args = ["-f", "lavfi", "-i", f"testsrc2=s=320x180:r=30:d={duration}"]
    if audio:
        args += ["-i", audio, "-c:a", "aac", "-b:a", "192k", "-shortest"]
    ffmpeg(*args, "-c:v", "libx264", "-pix_fmt", "yuv420p", path)
    return path


def project(root):
    path = root / "package"
    shutil.copytree(TEMPLATE, path)
    return path


def system_font():
    candidates = [
        Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "simhei.ttf",
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/System/Library/Fonts/Helvetica.ttc"),
    ]
    return next(path for path in candidates if path.is_file())


def words_and_copy(tmp):
    words = write_json(tmp / "words.json", {"words": [
        {"text": "先看", "start": 0.2, "end": 0.9},
        {"text": "结构", "start": 1.0, "end": 1.6},
        {"text": "再看", "start": 2.0, "end": 2.5},
        {"text": "流程", "start": 2.6, "end": 3.2},
    ]})
    copy = tmp / "copy.txt"
    copy.write_text("先看结构，再看流程！", encoding="utf-8")
    return words, copy


def wav_info(path):
    with wave.open(str(path), "rb") as stream:
        return stream.getnchannels(), stream.getframerate(), stream.getnframes()


def test_longform_prepares_voice_and_copy_captions():
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        proj = project(tmp)
        voice = tone(tmp / "voice.wav")
        words, copy = words_and_copy(tmp)
        run_json(tmp, "remotion_prepare.py", proj, "--mode", "longform", "--voice", voice,
                 "--words", words, "--copy", copy, "--font", system_font())
        data = proj / "src" / "data"
        film = read_json(data / "film.json")
        assert (film["mode"], film["hasPresenter"], film["hasVoice"]) == ("longform", False, True)
        assert (film["width"], film["height"], film["fps"], film["duration"]) == (1920, 1080, 30, 4)
        assert [cue["text"] for cue in read_json(data / "captions.json")] == ["先看结构，再看流程！"]
        assert wav_info(proj / "public" / "voice.wav") == (2, SR, 4 * SR)
        assert not (proj / "public" / "presenter.mp4").exists()


def test_promo_prepares_music_and_empty_captions_then_accepts_voice():
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        proj = project(tmp)
        music = tmp / "rhythm.wav"
        ffmpeg("-f", "lavfi", "-i", "aevalsrc='0.75*sin(2*PI*100*t)*exp(-25*mod(t,0.5))':s=48000:d=3", music)
        result = run_json(tmp, "remotion_prepare.py", proj, "--mode", "promo", "--duration", 6,
                          "--fps", 60, "--bgm", music)
        data = proj / "src" / "data"
        film = read_json(data / "film.json")
        assert (film["mode"], film["hasPresenter"], film["hasVoice"]) == ("promo", False, False)
        assert (film["width"], film["height"], film["fps"], film["lockFps"], film["duration"]) == (1920, 1080, 60, True, 6)
        assert result["sfx_made"] == [] and not (proj / "public/sfx/key0.wav").exists()
        assert film["sfxGain"] == film["sfxVolume"] > 0 and math.isfinite(result["voice_peak"])
        assert wav_info(proj / "public" / "bgm.wav") == (2, SR, 6 * SR)
        assert not (proj / "public" / "voice.wav").exists()
        assert not (proj / "public" / "presenter.mp4").exists()
        assert read_json(data / "words.json") == {"words": []}
        assert read_json(data / "captions.json") == []
        assert {"tempo", "beats", "downbeats"} <= read_json(data / "beats.json").keys()

        voice = tone(tmp / "voice.wav")
        words, _ = words_and_copy(tmp)
        (data / "captions.locked").touch()
        result = run_json(tmp, "remotion_prepare.py", proj, "--mode", "promo", "--voice", voice,
                          "--words", words, "--font", system_font())
        assert result["film"]["hasVoice"] is True and result["film"]["fps"] == 60
        assert result["captions"] > 0 and result["captions_kept"] is False


def test_avatar_default_keeps_source_media_and_locks():
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        proj = project(tmp)
        voice = tone(tmp / "voice.wav", duration=5)
        presenter = video(tmp / "presenter.mp4")
        words, _ = words_and_copy(tmp)
        args = (proj, "--presenter", presenter, "--voice", voice, "--words", words, "--font", system_font())
        inferred = run_json(tmp, "remotion_prepare.py", *args)["film"]
        assert (inferred["width"], inferred["height"], inferred["fps"], inferred["duration"]) == (320, 180, 30, 4)
        assert (inferred["mode"], inferred["hasPresenter"], inferred["hasVoice"]) == ("avatar", True, True)
        assert (proj / "public" / "presenter.mp4").read_bytes() == presenter.read_bytes()
        run_json(tmp, "remotion_prepare.py", *args, "--size", "640x360", "--fps", 60)
        result = run_json(tmp, "remotion_prepare.py", *args, "--keep-captions")
        assert (result["film"]["width"], result["film"]["height"], result["film"]["fps"]) == (640, 360, 60)
        assert result["captions_kept"] and not result["captions_stale"]


def test_av_check_skips_presenter_and_compares_longform_voice():
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        voice = tone(tmp / "voice.wav", audio_filter="tremolo=f=3:d=0.9")
        export = video(tmp / "final.mp4", voice)
        longform = write_json(tmp / "longform.json", {"mode": "longform", "voice": voice.name})
        promo = write_json(tmp / "promo.json", {"mode": "promo", "has_presenter": False})
        skipped = {"status": "skipped", "reason": "no_presenter_mode"}
        report = run_json(tmp, "av_check.py", longform, export)
        assert report["pip_motion"] == report["transitions"] == skipped
        assert report["audio"]["status"] == "passed", report
        assert report["audio"]["offset_seconds"] == 0
        silent = video(tmp / "silent.mp4")
        for sample in (export, silent):
            report = run_json(tmp, "av_check.py", promo, sample)
            assert report["pip_motion"] == report["transitions"] == skipped
            assert report["audio"] == {"status": "skipped", "reason": "no_voice_reference"}
        assert not (tmp / "qc").exists()


def test_master_mix_normalizes_music_and_foley_and_keeps_duration():
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        pool = tmp / "music"
        pool.mkdir()
        music = tone(pool / "bed.wav", duration=3, frequency=180)
        voice = tone(tmp / "voice.wav", duration=6, audio_filter="tremolo=f=3:d=0.9")
        sfx = tone(tmp / "click.wav", duration=3, frequency=1200)
        plan = write_json(tmp / "audio-plan.json", {
            "bgmMode": "pool", "poolDir": "music", "sfxDir": "fallback",
            "targetVoiceLufs": -16, "crossfadeSec": 0, "loopCrossfadeSec": 0.2,
            "vocalNotchFilter": "equalizer=f=2200:t=q:w=1.2:g=-3",
            "segments": [{"file": music.name, "startSec": 0, "endSec": 6, "offsetSec": 1,
                          "trimTailSec": 0.5, "targetLufs": -30}],
            "foley": {"highpassHz": 220, "mapping": {"click": {"files": [sfx.name], "maxSec": 0.18}}},
        })
        events = write_json(tmp / "events.json", {"events": [{"timeSec": 1, "kind": "click"}, [3, "click"]]})
        master = tmp / "master.wav"
        result = run_json(tmp, "audio_mix.py", "--plan", plan, "--out", master, "--voice", voice, "--events", events)
        assert result["bgmMode"] == "pool" and result["foleyCount"] == 2
        assert -17 <= result["lufs"] <= -15 and result["truePeakDb"] <= -1.5, result
        assert result["durationSec"] == 6 and wav_info(master) == (2, SR, 6 * SR)
        print(f"pool: {result['lufs']:.1f} LUFS, {result['truePeakDb']:.3f} dBTP, {result['foleyCount']} Foley cues")


def test_master_mix_uses_explicit_duration_and_keeps_a_hard_music_gap():
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        music = tone(tmp / "music.wav", duration=3, frequency=180)
        master = tmp / "master.wav"
        segments = [{"file": music.name, "startSec": 0, "endSec": 2.8},
                    {"file": music.name, "startSec": 3.2, "endSec": 6}]
        for mode in ("custom", "composed"):
            plan = write_json(tmp / "plan.json", {"bgmMode": mode, "crossfadeSec": 0, "segments": segments})
            result = run_json(tmp, "audio_mix.py", "--plan", plan, "--out", master, "--duration", 6)
            assert result["bgmMode"] == mode and result["durationSec"] == 6
            assert -17 <= result["lufs"] <= -15 and result["truePeakDb"] <= -1.5, result
            with wave.open(str(master), "rb") as src:
                src.setpos(3 * SR)
                assert not any(src.readframes(SR // 10))
                src.setpos(4 * SR)
                assert any(src.readframes(SR // 10))


def test_dry_master_normalizes_and_limits_and_can_render_silence():
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        voice = tone(tmp / "voice.wav", audio_filter="tremolo=f=3:d=0.9")
        plan = write_json(tmp / "audio-plan.json", {"bgmMode": "none", "reason": "Voice only"})
        master = tmp / "master.wav"
        mixed = run_json(tmp, "audio_mix.py", "--plan", plan, "--out", master, "--voice", voice)
        assert abs(mixed["lufs"] - (-16)) < 0.2 and mixed["foleyCount"] == 0
        assert wav_info(master) == (2, SR, 4 * SR)
        write_json(plan, {"bgmMode": "none", "targetVoiceLufs": -0.5})
        limited = run_json(tmp, "audio_mix.py", "--plan", plan, "--out", master, "--voice", voice)
        assert -2.2 <= limited["truePeakDb"] <= -2.0, limited
        assert wav_info(master) == (2, SR, 4 * SR)
        silence = run_json(tmp, "audio_mix.py", "--plan", plan, "--out", master, "--duration", 3)
        assert silence["truePeakDb"] is None and wav_info(master) == (2, SR, 3 * SR)
        print(f"none: {mixed['lufs']:.1f} LUFS, forced limiter at {limited['truePeakDb']:.3f} dBTP")


def test_qc_rejects_overpeak_and_missing_mix_then_passes_verified_mix():
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        loud = tone(tmp / "loud.wav", audio_filter="volume=7.8")
        report = run_json(tmp, "qc_scan.py", video(tmp / "loud.mp4", loud))
        assert report["true_peak_db"] > -1.5 and report["true_peak_pass"] is False and not report["overall_pass"]
        print(f"QC overpeak rejected: {report['true_peak_db']:.3f} dBTP")

        dry = tone(tmp / "merged.wav", audio_filter="tremolo=f=3:d=0.9")
        music = tone(tmp / "music.wav", frequency=180)
        plan = write_json(tmp / "audio-plan.json", {"bgmMode": "custom", "file": music.name, "creditsRequired": True})
        master = tmp / "master.wav"
        run_json(tmp, "audio_mix.py", "--plan", plan, "--out", master, "--voice", dry)
        final = video(tmp / "final.mp4", master)
        meta = write_json(tmp / "build-meta.json", {"bgmMode": "custom", "audioSource": "missing-master.wav"})
        credits = tmp / "MUSIC-CREDITS.md"
        args = (final, "--expect-duration", 4, "--audio-plan", plan, "--build-meta", meta, "--credits", credits)
        report = run_json(tmp, "qc_scan.py", *args)
        assert report["audio_plan_pass"] is True and report["mix_pass"] is False
        assert report["failures"] == ["bgm_not_mixed_into_master", "missing_music_credits"]

        credits.write_text("Synthetic credit fixture\n", encoding="utf-8")
        fake_master = tmp / "renamed-master.wav"
        shutil.copyfile(dry, fake_master)
        write_json(meta, {"bgmMode": "custom", "audioSource": fake_master.name})
        assert run_json(tmp, "qc_scan.py", *args)["mix_pass"] is False
        write_json(meta, {"bgmMode": "custom", "audioSource": master.name})
        passed = run_json(tmp, "qc_scan.py", *args)
        assert passed["overall_pass"] is True and not passed["failures"], passed
        assert passed["credits_pass"] and passed["mix_pass"] and passed["true_peak_pass"] and passed["duration_ok"]
        print(f"QC accepted mastered video: {passed['lufs']:.1f} LUFS, {passed['true_peak_db']:.3f} dBTP")

        write_json(plan, {"bgmMode": "none", "reason": "   "})
        write_json(meta, {"bgmMode": "none", "audioSource": dry.name})
        assert run_json(tmp, "qc_scan.py", *args)["mix_pass"] is False
        write_json(plan, {"bgmMode": "none", "reason": "Approved narration only"})
        assert run_json(tmp, "qc_scan.py", *args)["overall_pass"] is True


if __name__ == "__main__":
    tests = [value for name, value in globals().copy().items() if name.startswith("test_")]
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    print(f"{len(tests)}/{len(tests)} passed")
