"""Offline Phase 2 tests. Run with Python or pytest using the installed Remotion runtime."""

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np


SKILL = Path(__file__).resolve().parents[2]
SCRIPTS = SKILL / "scripts" / "packaging"
TEMPLATE = SKILL / "assets" / "remotion-template"
FPS, WIDTH, HEIGHT, DURATION = 30, 320, 180, 6


def run(*args, expect=0, **kwargs):
    proc = subprocess.run(list(map(str, args)), capture_output=True, encoding="utf-8", errors="replace", **kwargs)
    assert proc.returncode == expect, (proc.args, proc.returncode, proc.stdout, proc.stderr)
    return proc.stdout


def runtime_modules():
    check = json.loads(run(sys.executable, "-B", SCRIPTS / "remotion_new.py", "--check"))
    candidates = [TEMPLATE / "node_modules", Path(check["runtime"]) / "node_modules"]
    for modules in candidates:
        if (modules / "typescript" / "bin" / "tsc").is_file() and (modules / "remotion" / "package.json").is_file():
            return modules.resolve()
    raise AssertionError(f"No installed offline Remotion runtime found. Checked {candidates}")


def tsc(*args):
    return run("node", runtime_modules() / "typescript" / "bin" / "tsc", *args)


def test_remotion_template_typechecks():
    with tempfile.TemporaryDirectory(prefix="oldx-typecheck-") as directory:
        project = Path(directory) / "package"
        shutil.copytree(TEMPLATE, project, ignore=shutil.ignore_patterns("node_modules", "out"))
        run(sys.executable, "-B", SCRIPTS / "remotion_prepare.py", project, "--mode", "promo", "--duration", "1")
        modules = project / "node_modules"
        if os.name == "nt":
            run("cmd", "/d", "/c", "mklink", "/J", modules, runtime_modules())
        else:
            modules.symlink_to(runtime_modules(), target_is_directory=True)
        tsc("--noEmit", "-p", project / "tsconfig.json")
    print("Remotion template: tsc --noEmit passed")


def test_motion_and_craft_numerics():
    with tempfile.TemporaryDirectory(prefix="oldx-motion-") as directory:
        lib = TEMPLATE / "src" / "lib"
        tsc("--strict", "--target", "ES2022", "--module", "commonjs", "--outDir", directory,
            lib / "motion-kit.ts", lib / "craft.ts")
        output = run("node", "-e", r"""
const assert = require('node:assert/strict');
const motion = require(process.argv[1]);
const craft = require(process.argv[2]);
const approx = (a, b) => assert.ok(Math.abs(a - b) < 1e-9, `${a} ≠ ${b}`);

const {ease, cubicBezier, clamp01, window01, cameraTiming, LAG, dampedStep, seg, bump,
  sway, shake, press, actionEnvelope, drop, respond, chain} = motion;
const legacyCurves = ['camera', 'push', 'reveal', 'travel', 'process', 'leave', 'fall'];
assert.deepEqual(Object.keys(ease).slice(0, legacyCurves.length), legacyCurves);
for (const curve of Object.values(ease)) {
  assert.equal(curve(0), 0);
  assert.equal(curve(1), 1);
}
approx(cubicBezier(0, 0, 1, 1)(0.39), 0.39);
assert.throws(() => cubicBezier(1.1, 0, 1, 1), RangeError);
assert.equal(clamp01(-1), 0);
assert.equal(window01(3, 2, 4), 0.5);
const speed = (ease.camera(0.261) - ease.camera(0.259)) / 0.002;
assert.ok(speed > 2 && speed > (ease.camera(0.701) - ease.camera(0.699)) / 0.002);
const camera = cameraTiming(2, 6);
assert.equal(camera(1), 0);
approx(camera(3.04), ease.camera(0.26));
assert.equal(camera(7), 1);
assert.equal(seg(2.5, 2, 3), 0.5);
assert.equal(bump(2.5, 2, 1), 1);

assert.deepEqual(LAG, {near: 3 / 60, mid: 5 / 60, far: 7 / 60});
assert.equal(dampedStep(0), 0);
const stepPeak = dampedStep(Math.PI / (9.5 * Math.sqrt(1 - 0.55 ** 2)));
assert.ok(stepPeak > 1.1);
assert.ok(Math.abs(dampedStep(1.2) - 1) < 0.004);
assert.ok(sway(0.2) > 0 && sway(0.5) < 0 && sway(1.4) === 0);
assert.ok(shake(0.02) > 0 && shake(0.1) < 0 && shake(0.34) === 0);
assert.ok(press(0.04) > press(0.2) && press(0.5) === 0);
assert.ok(actionEnvelope(0.95, 1) > 0 && actionEnvelope(1.08, 1) < 0 && actionEnvelope(1.24, 1) > 0);

const ball = t => drop(t, 1, 2, 100);
assert.equal(ball(0.9).y, -100);
assert.ok(ball(1.75).y - ball(1.5).y > ball(1.5).y - ball(1.25).y);
approx(ball(1.5).y, -75);
assert.equal(ball(1.99).contact, false);
assert.equal(ball(2).contact, true);
approx(ball(2.05).squash, 0.09);
approx(ball(2.15).squash, -0.025);
assert.equal(ball(2 + 2 / 60).follower, 0);
assert.equal(ball(2 + 3 / 60).follower, 0);
assert.ok(ball(2 + 4 / 60).follower > 0);

const events = [{t: 1, weight: 2}, {t: 1.2, weight: 3}];
const reaction = (dt, event) => dt * event.weight;
assert.equal(respond(1.05, events, reaction), 0);
approx(respond(1.15, events, reaction), 0.2);
approx(respond(1.35, events, reaction), 0.9);
const {windows, gaps} = chain([{id: 'late', at: 3, dur: 0.4},
  {id: 'first', at: 1, dur: 0.3}, {id: 'near', at: 1.5, dur: 0.3}]);
assert.deepEqual(windows.map(window => window.id), ['first', 'near', 'late']);
approx(windows[0].start, 0.9);
approx(windows[0].end, 1.52);
assert.equal(gaps.length, 1);
approx(gaps[0].duration, 1.2);
assert.equal(chain([{id: 1, at: 0, dur: 0.5}, {id: 2, at: 1, dur: 0.5}], {lead: 0}).gaps.length, 0);

const {MATERIAL_FAMILIES: materials, concentricRadius, opticalTypography, checkScaleHierarchy, antiBandingGrainSvg} = craft;
assert.deepEqual(Object.keys(materials), ['studio-light', 'studio-dark', 'editorial-matte', 'graphic-flat', '3d-pbr']);
for (const material of Object.values(materials)) {
  for (const color of [material.background, material.surface, material.ink]) assert.match(color, /^#[0-9a-f]{6}$/i);
  assert.ok(material.grainOpacity[0] <= material.grainOpacity[1] && material.grainOpacity[1] <= 0.022);
}
assert.equal(materials['editorial-matte'].tabletop.surface, '#d8bb95');
assert.equal(materials['editorial-matte'].highlight, 'none');
assert.equal(materials['graphic-flat'].shadows.length, 0);
assert.deepEqual(materials['3d-pbr'].pbr.roughness, [0.12, 0.85]);
assert.equal(concentricRadius(12, 10), 22);
assert.throws(() => concentricRadius(-1, 2), RangeError);
assert.throws(() => concentricRadius(2, Infinity), RangeError);
const hero = opticalTypography(96, 'hero');
assert.ok(hero.lineHeight >= 0.95 && hero.lineHeight <= 1.08);
assert.ok(opticalTypography(24, 'body').lineHeight > hero.lineHeight);
assert.equal(hero.serif.cjk.fontWeight, 500);
assert.equal(hero.sans.cjk.fontWeight, 700);
assert.match(hero.serif.cjk.fontFamily, /Noto Sans SC/);
assert.equal(hero.fontVariantNumeric, 'tabular-nums');
assert.ok(checkScaleHierarchy(44, 20) && !checkScaleHierarchy(43, 20) && !checkScaleHierarchy(44, 0));

const grain = antiBandingGrainSvg(27);
assert.equal(grain, antiBandingGrainSvg(27));
assert.notEqual(grain, antiBandingGrainSvg(28));
assert.notEqual(grain, antiBandingGrainSvg(27, 0.022));
assert.match(grain, /^data:image\/svg\+xml;charset=utf-8,/);
const svg = decodeURIComponent(grain.split(',')[1]);
assert.match(svg, /opacity="0.018"/);
assert.doesNotMatch(svg, /animate|script/);
console.log(`Camera speed at 26%: ${speed.toFixed(3)}x; damped step peak: ${stepPeak.toFixed(3)}; motion and craft checks passed`);
""", Path(directory) / "motion-kit.js", Path(directory) / "craft.js")
    print(output.strip())


def synthetic_video(directory, kind):
    # Feed exact 30fps frames to FFmpeg so artifact size, motion and cut timing are controlled.
    frames = bytearray()
    for i in range(FPS * DURATION):
        t = i / FPS
        phase = 2 * math.pi * t / 1.75
        frame = np.full((HEIGHT, WIDTH), 44, dtype=np.uint8)
        if kind == "fake":
            cv2.rectangle(frame, (22, 20), (290, 140), 78, -1)
            cv2.putText(frame, "STATIC", (35, 106), cv2.FONT_HERSHEY_SIMPLEX, 2.1, 226, 4, cv2.LINE_AA)
            cv2.circle(frame, (30 + (i * 3) % 255, 131), 4, 255, -1)
        elif kind == "cut" and t >= 3:
            frame.fill(181)
            x = round(242 + 29 * math.sin(phase))
            y = round(80 + 15 * math.cos(phase))
            radius = round(37 + 10 * math.cos(phase))
            cv2.circle(frame, (x, y), radius, 35, -1)
            cv2.line(frame, (x - 26, y + 13), (x + 26, y - 13), 250, 7)
        else:
            x = round(44 + 29 * math.sin(phase))
            y = round(31 + 18 * math.cos(phase))
            width = round(94 + 13 * math.cos(phase))
            cv2.rectangle(frame, (x, y), (x + width, y + 79), 224, -1)
            cv2.circle(frame, (x + 32, y + 38), 18, 102, -1)
            if kind == "dynamic" and t >= 2:
                # A sudden footer change must leave the upper scene's edges intact.
                frame[-24:] = 240
        frames.extend(frame.tobytes())
    path = directory / f"离线 样片 {kind}.mp4"
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        from imageio_ffmpeg import get_ffmpeg_exe
        ffmpeg = get_ffmpeg_exe()
    proc = subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-f", "rawvideo", "-pixel_format", "gray",
                           "-video_size", f"{WIDTH}x{HEIGHT}", "-framerate", str(FPS), "-i", "pipe:0",
                           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "15", str(path)],
                          input=frames, capture_output=True)
    assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace")
    return path


def stillness(video, *args, expect=0):
    return json.loads(run("node", SCRIPTS / "stillness_check.mjs", "--video", video, "--json", *args, expect=expect))


def qc(video, *args):
    return json.loads(run(sys.executable, "-B", SCRIPTS / "qc_scan.py", video, *args))


def show_video_metrics(label, report):
    still, comp, cuts = (report[key] for key in ("stillness", "composition", "hardCuts"))
    print(f"{label}: still {still['ratio']:.2%}, longest {still['longestSec']}s; "
          f"composition holds {comp['holdShare']:.2%}, longest {comp['longestHoldSec']}s; "
          f"cuts {cuts['detections']}; failures {report['failures']}")


def test_stillness_detector_distinguishes_video_fixtures():
    with tempfile.TemporaryDirectory(prefix="oldx-stillness-") as directory:
        directory = Path(directory)
        fake = synthetic_video(directory, "fake")
        result_dir = directory / "报告 目录"
        failed = stillness(fake, "--out", result_dir, expect=2)
        assert json.loads((result_dir / "stillness.json").read_text(encoding="utf-8")) == failed
        assert not failed["ok"] and "composition_hold_share_exceeded" in failed["failures"]
        assert failed["composition"]["longestHoldSec"] > 4
        show_video_metrics("Fake PPT", failed)
        excluded = stillness(fake, "--reading", "0-6")
        assert excluded["ok"] and excluded["composition"]["countedSec"] == 0
        assert excluded["stillness"]["countedFrames"] == 0
        invalid = stillness(fake, "--reading", "3.2-1.5", expect=1)
        assert not invalid["ok"] and "Invalid reading window" in invalid["error"]

        dynamic = stillness(synthetic_video(directory, "dynamic"))
        assert dynamic["ok"] and dynamic["hardCuts"]["candidates"] >= 1
        assert not dynamic["hardCuts"]["detections"]
        show_video_metrics("Dynamic with footer change", dynamic)

        cut = synthetic_video(directory, "cut")
        blocked = stillness(cut, expect=2)
        assert blocked["failures"] == ["unregistered_hard_cut"]
        hit, = blocked["hardCuts"]["detections"]
        assert abs(hit["t"] - 3) <= 1 / FPS and hit["keptPct"] < 30 and not hit["registered"]
        assert not stillness(cut, "--reading", "2.5-3.5", "--cut", "3.1", expect=2)["ok"]
        allowed = stillness(cut, "--cut", "3.05")
        assert allowed["ok"] and allowed["hardCuts"]["detections"][0]["registered"]
        show_video_metrics("Unregistered hard cut", blocked)
        show_video_metrics("Registered hard cut", allowed)


def test_qc_stillness_is_opt_in_and_fails_closed():
    with tempfile.TemporaryDirectory(prefix="oldx-qc-phase2-") as directory:
        directory = Path(directory)
        fake = synthetic_video(directory, "fake")
        dynamic = synthetic_video(directory, "dynamic")
        baseline = qc(fake, "--freeze", "10")
        rejected = qc(fake, "--freeze", "10", "--stillness")
        passed = qc(dynamic, "--stillness", "--reading-windows", "0.5-0.9", "--cuts", "2")
        assert baseline["overall_pass"] and "stillness_report" not in baseline and "stillness_pass" not in baseline
        assert not rejected["overall_pass"] and rejected["stillness_pass"] is False
        assert rejected["failures"] == ["stillness_gate_failed"]
        assert "composition_hold_share_exceeded" in rejected["stillness_report"]["failures"]
        assert passed["overall_pass"] and passed["stillness_pass"] is True
        assert passed["stillness_report"]["readings"] == [{"start": 0.5, "end": 0.9}]
        assert passed["stillness_report"]["hardCuts"]["registeredCuts"] == [2]
        error = qc(dynamic, "--stillness", "--reading-windows", "broken")
        assert not error["overall_pass"] and error["stillness_pass"] is False
        assert error["failures"] == ["stillness_gate_error"] and "Invalid reading window" in error["stillness_report"]["error"]
        print("QC: legacy pass; dynamic gate pass; fake PPT gate fail; detector error fails overall_pass")


if __name__ == "__main__":
    tests = (test_remotion_template_typechecks, test_motion_and_craft_numerics,
             test_stillness_detector_distinguishes_video_fixtures, test_qc_stillness_is_opt_in_and_fails_closed)
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    print(f"{len(tests)}/{len(tests)} passed")
