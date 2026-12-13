"""Offline regressions for encoded promo evidence and final assembly."""

import hashlib
import json
import sys

import pytest

from test_phase3_state_and_assembly import ASSEMBLE, PACKAGING, SKILL, file, python_json, run, state, write_json

SCAN = PACKAGING / "qc_scan.py"


def test_actual_subtitle_windows_leave_music_only_frames_available(tmp_path):
    spec = write_json(tmp_path / "spec.json", {"mode": "promo", "size": [1920, 1080], "subtitleWindows": [[1, 2]]})
    word = {"word": "Mark", "px": 44, "squash": 1, "box": [100, 920, 120, 50]}
    samples = tmp_path / "samples.json"
    for t, expected in [(0, 0), (1.5, 1), (2, 0)]:
        write_json(samples, [{"t": t, "words": [word]}])
        result = python_json(PACKAGING / "legible_check.py", "--samples", samples, "--spec", spec, expect=expected)
        assert bool(result["covers"]) == bool(expected)


@pytest.fixture
def composition(tmp_path):
    cli = SKILL / "vendor/onecut/cli/om.js"
    comp = tmp_path / "graphics"
    run("node", cli, "new", comp, "--template", "blank")
    file(comp / "index.html", """<!doctype html><html><head><meta charset="utf-8">
<script src="vendor/gsap.min.js"></script><script src="vendor/om.js"></script>
<style>body { margin:0; background:#222; color:white }
main { width:320px; height:180px; overflow:hidden; position:relative }
h1 { position:absolute; left:15px; top:15px; margin:0; font:36px/1.2 Arial }</style></head>
<body><main data-composition-id="film" data-width="320" data-height="180" data-duration="1">
<h1 data-om-id="mark">Mark</h1></main><script>
const mark = document.querySelector('h1');
const tl = gsap.timeline({paused:true}).to(mark, {x:80,duration:1,ease:'power2.out'});
window.__timelines.film = tl;
window.__legible = t => {
  tl.seek(t);
  const {x,y,width,height} = mark.getBoundingClientRect();
  return [{word:mark.textContent, px:height, squash:1, pts:[[x,y],[x+width,y+height]]}];
};
</script></body></html>""")
    return comp


def encode(tmp_path, picture="testsrc2", sound="sine", seconds=2):
    path = tmp_path / "film.mp4"
    video = picture + f"=size=320x180:rate=60:duration={seconds}" if picture == "testsrc2" else picture
    audio = ["-f", "lavfi", "-i", sound, "-c:a", "aac"] if sound else []
    run("ffmpeg", "-v", "error", "-f", "lavfi", "-i", video, *audio, "-t", seconds,
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", path)
    return path


@pytest.mark.parametrize("case,issue", [
    ("ok", None), ("small", "legible_exit"), ("offscreen", "legible_exit"),
    ("covered", "legible_exit"), ("runtime", "OneCut layout"),
])
def test_onecut_checks_real_viewport_and_resources(tmp_path, composition, case, issue):
    page = composition / "index.html"
    html = page.read_text(encoding="utf-8")
    if case == "small":
        html = html.replace("36px", "12px")
    if case == "offscreen":
        html = html.replace("left:15px", "left:-20px").replace("pts:", "inFrame:x >= 0, pts:")
    if case == "runtime":
        html = html.replace("</body>", '<script>throw new Error("missing asset")</script></body>')
    file(page, html)
    zones = write_json(tmp_path / "zones.json", {"subtitle": [0, 0 if case == "covered" else .94, 1, 1]})
    result = python_json(SCAN, encode(tmp_path, seconds=1), "--promo-qa", "--dir", composition,
                         "--zones", zones, expect=int(bool(issue)))
    qa = result["promo_qa"]
    assert result["overall_pass"] == (issue is None)
    checks = qa["engineChecks"][str(composition)]
    if issue:
        assert any(issue in failure for failure in qa["failures"]), qa
    else:
        assert checks["check"]["exitCode"] == 0
        assert checks["legible"]["width"] == 320 and checks["legible"]["words"][0]["px"] >= 24
        assert "probe" not in checks


@pytest.mark.parametrize("picture,sound,issue", [
    ("color=black:s=320x180:r=60:d=2", "sine", "black_segments_detected"),
    ("color=white:s=320x180:r=60:d=2", "sine", "unexpected_freeze_detected"),
    ("testsrc2", None, "inaudible_soundtrack"),
    ("testsrc2", "anullsrc", "inaudible_soundtrack"),
    ("testsrc2", "sine,volume=-65dB", "inaudible_soundtrack"),
    ("testsrc2", "sine,volume=24dB", "true_peak_above_-1.5dBTP"),
])
def test_broken_picture_or_sound_blocks_delivery(tmp_path, picture, sound, issue):
    result = python_json(SCAN, encode(tmp_path, picture, sound), "--promo-qa", expect=1)
    assert not result["overall_pass"]
    assert issue in result["failures"] + result["promo_qa"]["failures"]
    if issue.startswith("true_peak"):
        assert result["true_peak_pass"] is False


def test_missing_and_corrupt_video_fail(tmp_path):
    path = tmp_path / "missing.mp4"
    run(sys.executable, SCAN, path, "--promo-qa", expect=1)
    run(sys.executable, SCAN, file(path, "bad media"), "--promo-qa", expect=1)


def test_target_format_and_duration(tmp_path):
    result = python_json(SCAN, encode(tmp_path), "--promo-qa", "--expect-duration", 3,
                         "--expect-size", "1920x1080", "--expect-fps", 30, expect=1)
    assert not result["overall_pass"] and "duration_out_of_tolerance" in result["failures"]
    assert {"resolution_mismatch", "frame_rate_mismatch"} <= set(result["promo_qa"]["failures"])


def test_equal_length_montage_without_paperwork(tmp_path):
    colors = ["white", "blue", "yellow", "purple"]
    picture = ";".join(f"color={c}:s=320x180:r=60:d=0.5[v{i}]" for i, c in enumerate(colors))
    film = encode(tmp_path, picture + ";[v0][v1][v2][v3]concat=n=4:v=1:a=0")
    out = tmp_path / "qa.json"
    args = (film, "--promo-qa", "--route", "montage", "--expect-size", "320x180", "--expect-fps", 60)
    result = python_json(SCAN, *args, "--promo-qa-out", out)
    assert result == json.loads(out.read_bytes()) and result["overall_pass"]
    qa = result["promo_qa"]
    assert qa["exitCode"] == 0 and qa["result"] == qa["diagnostics"]
    assert qa["result"]["frames"] == 120 and len(qa["result"]["cuts"]) == 3
    board = file(tmp_path / "beats.md", "|0-0.5|a|\n|0.5-1|b|\n|1-1.5|c|\n|1.5-2|d|")
    result = python_json(SCAN, *args, "--storyboard", board, "--stillness")
    assert result["overall_pass"] and result["stillness_pass"] is False
    assert result["promo_qa"]["result"]["cadence"]["cv"] == 0
    assert result["promo_qa"]["exitCode"] == 0


def test_diagnostic_verdicts_are_preserved(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(PACKAGING))
    import qc_scan
    from promo_evidence import validate_report

    native = {"continuity": {"status": "fail", "bare": 4}, "curves": {"status": "fail"},
              "readWindows": {"status": "fail"}, "refComparison": {"bursts": {"status": "fail"}}}

    def diagnostic(cli, cmd, video, *flags):
        assert cmd == "qa" and "--no-strict" in flags
        return {"exitCode": 0, "result": native}

    monkeypatch.setattr(qc_scan, "onecut", diagnostic)
    out = tmp_path / "qa.json"
    monkeypatch.setattr(sys, "argv", [str(SCAN), str(encode(tmp_path)), "--promo-qa", "--promo-qa-out", str(out)])
    assert qc_scan.main() == 0
    report = json.loads(out.read_bytes())
    assert report["promo_qa"]["diagnostics"] == native
    validate_report("promo-qa", report)
    with pytest.raises(ValueError):
        validate_report("promo-qa", dict(report, overall_pass=False))


def test_foley_review_windows_and_provenance(tmp_path):
    sound = tmp_path / "switch.wav"
    run("ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=1000:duration=0.12", sound)
    plan = {"bgmMode": "none", "sfxDir": ".", "foley": {"requireRecorded": True, "mapping": {
        "switch": {"files": [sound.name], "sourceType": "recorded", "source": "test take", "license": "test"}}},
        "reviewWindows": [{"name": "reveal", "fromSec": 0, "toSec": 1}]}
    events = write_json(tmp_path / "events.json", [{"timeSec": .4, "kind": "switch", "pan": -.5}])
    args = ("--plan", tmp_path / "plan.json", "--events", events, "--duration", 1,
            "--window-stats", "--out", tmp_path / "mix.wav")
    write_json(args[1], plan)
    result = python_json(PACKAGING / "audio_mix.py", *args)
    window, = result["eventWindows"]
    assert window["eventCount"] == 1 and window["musicRmsDbfs"] is None and window["foleyRmsDbfs"] < 0
    for key, value in (("license", ""), ("sourceType", "synthetic")):
        plan["foley"]["mapping"]["switch"][key] = value
        write_json(args[1], plan)
        proc = run(sys.executable, PACKAGING / "audio_mix.py", *args, expect=1)
        assert b"Foley" in proc.stderr


@pytest.fixture
def assembly(tmp_path):
    film = encode(tmp_path)
    segment = {"id": "shot", "videoPath": film.name, "startSec": 0, "endSec": 2, "tool": "external",
               "sha256": hashlib.sha256(film.read_bytes()).hexdigest()}
    manifest = write_json(tmp_path / "manifest.json", {"mode": "promo", "durationSec": 2, "segments": [segment]})
    music = tmp_path / "music.wav"
    run("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=2", music)
    plan = write_json(tmp_path / "plan.json", {"bgmMode": "custom", "file": music.name})
    return film, manifest, music, plan


@pytest.mark.parametrize("source", ["state", "manifest"])
def test_assembly_and_mix_verification(tmp_path, assembly, source):
    film, manifest, music, plan = assembly
    master = tmp_path / "master.mp4"
    if source == "state":
        state(tmp_path, "init", "--mode", "promo", "--title", "Film", "--duration", 2, "--audio-plan", plan)
        state(tmp_path, "register-segment", "--id", "shot", "--tool", "external", "--hook", "music",
              "--start", 0, "--end", 2, "--video", film)
        assert state(tmp_path, "next")["nextAction"]["action"] == "assemble"
        args = ["--state", tmp_path / "state.json", "--require-final-gates"]
    else:
        args = ["--manifest", manifest, "--audio-plan", plan]
    mix = tmp_path / "mix.wav"
    python_json(PACKAGING / "audio_mix.py", "--duration", 2, "--plan", plan, "--out", mix)
    meta = python_json(ASSEMBLE, *args, "--size", "320x180", "--fps", 60, "--audio", mix, "--out", master)
    assert meta["durationSec"] == 2 and meta["finalFps"] == 60
    qc = [master, "--promo-qa", "--target", "master", "--audio-plan", plan,
          "--build-meta", tmp_path / "master-build-meta.json"]
    if source == "state":
        qc.extend(["--state", tmp_path / "state.json"])
    out = tmp_path / "qa.json"
    assert python_json(SCAN, *qc, "--promo-qa-out", out)["overall_pass"]
    if source == "state":
        assert state(tmp_path, "record-qa", "--target", "master", "--kind", "promo-qa",
                     "--report", out, "--passed", "true")["passed"]
        assert state(tmp_path, "next")["nextAction"]["action"] == "done"
    write_json(plan, {"bgmMode": "custom", "file": "other.wav"})
    assert not python_json(SCAN, *qc, expect=1)["mix_pass"]


def test_assembly_rejects_dry_audio_changed_segment_and_gap(tmp_path, assembly):
    film, manifest, music, plan = assembly
    master = tmp_path / "master.mp4"
    args = (sys.executable, ASSEMBLE, "--manifest", manifest, "--out", master, "--audio-plan", plan)
    dry = tmp_path / "voice-final.wav"
    dry.write_bytes(music.read_bytes())
    assert b"dry voice" in run(*args, "--audio", dry, expect=1).stderr
    film.write_bytes(b"changed")
    assert b"changed segment" in run(*args, "--audio", music, expect=1).stderr
    data = json.loads(manifest.read_bytes())
    data["segments"][0]["startSec"] = .1
    write_json(manifest, data)
    assert b"gap" in run(*args, "--audio", music, expect=1).stderr
    assert not master.exists()


def test_segment_replaced_during_assembly_is_not_published(tmp_path, assembly, monkeypatch, capsys):
    monkeypatch.syspath_prepend(str(PACKAGING))
    import assemble_segments as assembler

    film, manifest, music, _ = assembly
    master = file(tmp_path / "master.mp4", "previous")
    render = assembler.render_parts

    def replace_segment(*args):
        render(*args)
        film.write_bytes(b"changed mid-build")

    monkeypatch.setattr(assembler, "render_parts", replace_segment)
    monkeypatch.setattr(sys, "argv", [str(ASSEMBLE), "--manifest", str(manifest), "--out", str(master),
                                      "--audio", str(music), "--size", "320x180", "--fps", "60"])
    with pytest.raises(SystemExit) as exc:
        assembler.main()
    assert exc.value.code == 1 and "Segment changed during assembly" in capsys.readouterr().err
    assert master.read_bytes() == b"previous"
    assert not (tmp_path / "master-build-meta.json").exists()
