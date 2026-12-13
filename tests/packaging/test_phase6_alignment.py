"""Offline Phase 6 checks for the shipped craft guides, motion and mix."""

import codecs
import json
import re
import sys
import wave
from pathlib import Path
from urllib.parse import unquote, urlsplit

import numpy as np
import pytest

from test_phase2_motion_and_stillness import SCRIPTS, SKILL, TEMPLATE, run, tsc


ROOT = SKILL.parents[2]
ONECUT = (ROOT / "onecut") if (ROOT / "onecut").is_dir() else (SKILL / "vendor" / "onecut")
CRAFT = SKILL / "references" / "craft"
LIB = TEMPLATE / "src" / "lib"
GUIDES = {
    "visual-craft-and-themes.md", "rhythm-and-carry.md", "ui-reel-and-demo.md",
    "motion-primitives.md", "3d-and-materials.md", "sound-and-judgement.md",
    "camera-and-staging.md", "exemplars-and-cinema.md",
}
SHEETS = set("""
    bracketSwap cornerChase drift flyThrough gather glowPress heatType hop impactSplit
    iris letterDrop liftOut lightField maskRise morphRect opCamera operator popIn press
    ribbon ripple seal shake sims squash staccato tick titleFlip typeOn whip wordRise zoomThrough
""".split())
MOJIBAKE = re.compile(
    "[\ufffd\u9505\u951b\u9286\u9983\u8133\u7459\u8930\u95c6\u9365\u9359\u9366]|\u93c8\ue047"
)
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})[^\n]*\n.*?^ {0,3}\1[ \t]*$", re.MULTILINE | re.DOTALL)
LINK = re.compile(r"\]\(\s*(?:<([^>]+)>|([^\s)]+))(?:\s+\"[^\"]*\")?\s*\)")
HEAD = re.compile(r"^ {0,3}#{1,6}\s+(.+?)\s*#*\s*$", re.MULTILINE)


def test_craft_gallery_matches_onecut_assets():
    gallery = SKILL / "assets" / "craft-gallery"
    refs = ONECUT / "skills" / "onecut" / "references"
    slides = {path.stem: path for path in gallery.glob("*.png")}
    assert len(SHEETS) == 32
    assert slides.keys() == SHEETS | {"themes-sheet"}
    compare_sources = refs.is_dir()
    for name, path in slides.items():
        data = path.read_bytes()
        assert data.startswith(b"\x89PNG\r\n\x1a\n"), path
        if compare_sources:
            source = refs / ("gallery-sheets" if name in SHEETS else "") / path.name
            assert data == source.read_bytes(), name
    assert (gallery / "LICENSE-MIT.txt").read_bytes() == (ONECUT / "LICENSE").read_bytes()


def markdown_anchors(path):
    body = FENCE.sub("", path.read_text(encoding="utf-8"))
    anchors = set()
    for heading in HEAD.findall(body):
        slug = re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")
        anchor = slug
        number = 1
        while anchor in anchors:
            anchor = f"{slug}-{number}"
            number += 1
        anchors.add(anchor)
    return anchors


def test_craft_guides_encoding_and_relative_links():
    assert {path.name for path in CRAFT.glob("*.md")} == GUIDES
    workflow = ROOT / "docs" / "VIDEO_WORKFLOW.md"
    markdown = [SKILL / "SKILL.md", *CRAFT.glob("*.md"),
                *(SKILL / "references" / "packaging").glob("*.md")]
    if workflow.is_file():
        markdown.append(workflow)
    sources = [LIB / "motion-kit.ts", LIB / "craft.ts", SCRIPTS / "audio_mix.py",
               Path(__file__), Path(__file__).with_name("test_phase2_motion_and_stillness.py")]
    checked_links = set()
    for file in [*markdown, *sources]:
        data = file.read_bytes()
        assert not data.startswith(codecs.BOM_UTF8), file
        body = data.decode("utf-8", errors="strict")
        assert not MOJIBAKE.search(body), (file, MOJIBAKE.findall(body))
        if file == workflow:
            assert "\u4e25\u7981" not in body
        if file not in markdown:
            continue
        for match in LINK.finditer(FENCE.sub("", body)):
            raw = match[1] or match[2]
            url = urlsplit(raw)
            if url.scheme or url.netloc:
                continue
            target = (file.parent / unquote(url.path)).resolve() if url.path else file
            assert target.exists(), (file, raw)
            if url.fragment and target.suffix == ".md":
                assert unquote(url.fragment) in markdown_anchors(target), (file, raw)
            checked_links.add(target)
    assert {p.stem for p in checked_links if p.suffix == ".png"} >= SHEETS | {"themes-sheet"}


def test_motion_primitives_seek_and_studio_looks(tmp_path):
    tsc("--strict", "--target", "ES2022", "--module", "commonjs", "--outDir", tmp_path,
        LIB / "motion-kit.ts", LIB / "craft.ts")
    run("node", "-e", r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {ease, morphRect, iris, zoomThrough, hop, wordRise, heatType, impactSplit, operatorCamera} = require(process.argv[1]);
const {STUDIO_LOOKS, MATERIAL_FAMILIES} = require(process.argv[2]);
const upstream = JSON.parse(fs.readFileSync(process.argv[3], 'utf8')).looks;
const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-9, a + ' != ' + b);
const numbersAreFinite = value => {
  if (typeof value === 'number') assert.ok(Number.isFinite(value));
  if (value && typeof value === 'object') Object.values(value).forEach(numbersAreFinite);
};
const viewport = {w: 800, h: 450};
const from = {x: 10, y: 20, w: 80, h: 50, r: 8};
const to = {x: 100, y: 120, w: 200, h: 100, r: 25};
const line = p => p;
const cameraBeats = Object.freeze([
  {t: 6, dur: 1, mode: 'pullback', x: 400, y: 225, scale: 1},
  {t: 1, dur: 1, mode: 'chase', x: 600, y: 220, scale: 4, curve: line},
  {t: 0, dur: 1, mode: 'chase', x: 400, y: 225, scale: 1},
  {t: 2, dur: 3, mode: 'read', settle: 0.2, scale: 3, box: t => ({x: t * 10, y: 100, w: 200, h: 100})},
  {t: 5, dur: 1, mode: 'impact', x: 500, y: 200, scale: 2, hitAt: 5.3},
].map(Object.freeze));
const camera = t => operatorCamera(t, cameraBeats, {viewport});
const text = '中文👩‍💻e\u0301';
const draws = [
  t => morphRect(t, 1, 2, from, to), t => iris(t, 1, 2, 100, 120, 700),
  t => zoomThrough(t, 1, 2, to, viewport), t => hop(t, 1, 2, from, to, 160),
  t => wordRise(t, 1), t => heatType(t, 1, text, {cps: 10, cool: .25}),
  t => impactSplit(t, 1.5, 10, 100), camera,
];
const times = [-1, 0, 1, 1.1, 1.3, 1.65, 2, 2.2, 3.2, 4.98, 5.31, 6.5, 7, 8];
for (const draw of draws) {
  const sequential = times.map(draw);
  for (const i of [13, 4, 1, 7, 5, 6, 11, 2, 3, 12, 0, 6, 8, 10, 9]) {
    const state = draw(times[i]);
    assert.deepEqual(state, sequential[i]);
    numbersAreFinite(state);
  }
}

for (const name of ['expoOut', 'expoInOut', 'circOut', 'backOut']) {
  assert.equal(ease[name](0), 0);
  assert.equal(ease[name](1), 1);
}
assert.ok(ease.expoOut(.30) >= .8 && ease.backOut(.7) > 1);
assert.equal(ease.expoInOut(.5), .5);
const rect = morphRect(1.5, 1, 2, from, to, line);
assert.deepEqual(rect, {x: 55, y: 70, w: 140, h: 75, r: 16.5, cx: 125, cy: 107.5, k: .5});
assert.equal(morphRect(2, 2, 1, from, {...to, r: 300}).r, 50);
assert.equal(morphRect(0, 1, 2, {...from, w: -5}, to).w, 0);
assert.deepEqual(iris(1, 1, 2, 0, 0, 700), {r: 0, covered: false, k: 0});
assert.deepEqual(iris(2, 1, 2, 0, 0, 700), {r: 700, covered: true, k: 1});
assert.equal(iris(2, 1, 2, 0, 0, -5).r, 0);
assert.ok(iris(1.5, 1, 2, 0, 0, 700).r > 350);
const zoom = zoomThrough(2, 1, 2, to, viewport);
assert.equal(zoom.scale, 4.5);
near(zoom.scale * 200 + zoom.tx, viewport.w / 2);
near(zoom.scale * 170 + zoom.ty, viewport.h / 2);
assert.deepEqual(zoomThrough(2, 1, 2, {...to, w: 0}, viewport).matrix, [1, 0, 0, 1, 0, 0]);
assert.deepEqual(zoomThrough(0, 1, 2, to, viewport).matrix, [1, 0, 0, 1, 0, 0]);
assert.deepEqual(hop(1.5, 1, 2, from, to, 150, line), {k: .5, x: 55, y: -80});
assert.deepEqual(hop(3, 1, 2, from, to, 150), {k: 1, x: 100, y: 120});
assert.deepEqual(wordRise(0, 1), {op: 0, y: 26, scale: .94});
assert.deepEqual(wordRise(3, 1), {op: 1, y: 0, scale: 1});
assert.ok(wordRise(1.09, 1).op > 0 && wordRise(1.09, 1).y < 26);
assert.deepEqual(heatType(1.4, 1, text, {cps: 10, cool: .25}),
  {visibleCount: 4, text, coolText: '中', hotText: '文👩‍💻e\u0301', done: true});
assert.equal(heatType(2, 1, '', {cps: 0}).done, true);
assert.equal(heatType(2, 1, '字', {cps: 0}).visibleCount, 0);
assert.equal(impactSplit(0, 1, 100, 100).dx, 0);
assert.ok(impactSplit(1.1, 1, 40, 100).dx < 0 && impactSplit(1.1, 1, 160, 100).dx > 0);
assert.ok(Math.abs(impactSplit(3, 1, 160, 100).dy) < .001);
numbersAreFinite(impactSplit(1.1, 1, 160, 100, {width: 0}));

near(camera(1.5).scale, 2);  // geometric midpoint of 1 and 4
assert.equal(camera(2.19).isReading, false);
const held = camera(2.2);
assert.equal(held.isReading, true);
assert.equal(held.x, 122);
for (let i = 1; i < 167; i++) assert.deepEqual(camera(2.2 + i / 60), held);
assert.equal(camera(5).isReading, false);
assert.deepEqual(camera(5).matrix, held.matrix);
assert.notEqual(camera(5.335).x, camera(5.36).x); // physical recoil
assert.ok(camera(6.3).scale < camera(6).scale);
assert.deepEqual(camera(8), {x: 400, y: 225, scale: 1, matrix: [1, 0, 0, 1, 0, 0], isReading: false});
assert.deepEqual(operatorCamera(12, [], {viewport}), camera(8));
assert.equal(operatorCamera(12, [{t: 2, dur: 0, settle: -1, x: 4, scale: 0, mode: 'read'}]).x, 4);
assert.equal(operatorCamera(12, [{t: 2, dur: 0, mode: 'read'}]).isReading, false);
assert.equal(operatorCamera(12, [{t: Infinity, scale: 10}, {t: 2, dur: 2, scale: -2,
  box: {x: 6, y: 12, w: 0, h: 0}}]).scale, 1);
numbersAreFinite(operatorCamera(4, [{t: 2, scale: Infinity}], {viewport: {w: 0, h: NaN}, zoomBounds: [0, -1]}));

const colors = ['ground', 'deep', 'card', 'line', 'mute', 'ink', 'accent', 'accent2'];
assert.deepEqual(Object.keys(STUDIO_LOOKS), ['paper','dusk','tabletop','ultramarine','riso','ember',
  'thermal','porcelain','obsidian','studio-glass','editorial-cn']);
const luminance = hex => {
  const linear = channel => channel <= .04045 ? channel / 12.92 : ((channel + .055) / 1.055) ** 2.4;
  const rgb = hex.slice(1).match(/../g).map(value => linear(parseInt(value, 16) / 255));
  return .2126 * rgb[0] + .7152 * rgb[1] + .0722 * rgb[2] + .05;
};
for (const [name, look] of Object.entries(STUDIO_LOOKS)) {
  const source = upstream[name];
  assert.deepEqual(Object.fromEntries(colors.map(key => [key, look[key]])), source.color);
  assert.equal(look.materialFamily, source.material);
  assert.ok(Object.hasOwn(MATERIAL_FAMILIES, look.materialFamily));
  assert.deepEqual(look.displayFont, source.type.display);
  assert.deepEqual(look.bodyFont, source.type.text);
  assert.deepEqual(look.monoFont, source.type.mono);
  for (const [key, min] of [['ink', 4.5], ['mute', 3]]) {
    const contrast = luminance(look.ground) / luminance(look[key]);
    assert.ok(Math.max(contrast, 1 / contrast) >= min, name + ': ' + key);
  }
}
""", tmp_path / "motion-kit.js", tmp_path / "craft.js", ONECUT / "looks" / "looks.json")


SR = 48000


@pytest.fixture
def audio_project(tmp_path):
    def write_tones(name, duration, *tones):
        clock = np.arange(round(duration * SR)) / SR
        pcm = sum(amplitude * np.sin(2 * np.pi * frequency * clock) for frequency, amplitude in tones)
        with wave.open(str(tmp_path / name), "wb") as out:
            out.setparams((1, 2, SR, 0, "NONE", "not compressed"))
            out.writeframes(np.rint(pcm * 32767).astype("<i2").tobytes())

    write_tones("music.wav", 4, (130, .14))
    write_tones("voice.wav", 4, (420, .12))
    write_tones("click.wav", .3, (950, .18), (4800, .07))
    plan = {
        "bgmMode": "custom", "file": "music.wav", "sfxDir": ".",
        "targetBgmLufs": -24,
        "foley": {"roomGain": 0, "mapping": {"click": {"files": ["click.wav"], "gain": .035}}},
    }
    return tmp_path, plan


def mix(project, plan, *, voice=False, expected=0):
    plan_path = project / "audio-plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    out = project / "main.wav"
    args = ("--voice", project / "voice.wav") if voice else ("--duration", "4")
    report = run(sys.executable, "-B", SCRIPTS / "audio_mix.py", "--plan", plan_path, "--out", out,
                 *args, expect=expected)
    if expected:
        return
    parsed = json.loads(report)
    with wave.open(str(out), "rb") as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getnframes()) == (SR, 2, 4 * SR)
        pcm = np.frombuffer(wav.readframes(4 * SR), dtype="<i2").reshape(-1, 2)
    return parsed, pcm


def window(pcm, start, end):
    return pcm[round(start * SR):round(end * SR)]


def rms(pcm):
    return np.sqrt(np.mean(pcm.astype(float) ** 2, axis=0))


def test_music_dropouts_only_attenuate_music(audio_project):
    project, plan = audio_project
    dropouts = [{"fromSec": 1, "toSec": 2, "gainDb": -18, "fadeSec": .1},
                {"fromSec": 1.65, "toSec": 3, "mute": True, "fadeSec": 0}]
    _, old_music = mix(project, plan)
    _, new_music = mix(project, {**plan, "dropouts": dropouts})
    ratio = rms(window(new_music, 1.1, 1.6)) / rms(window(old_music, 1.1, 1.6))
    np.testing.assert_allclose(ratio, 10 ** (-18 / 20), atol=.001)
    assert not window(new_music, 1.67, 2.99).any()
    np.testing.assert_array_equal(window(new_music, 0, .89), window(old_music, 0, .89))
    np.testing.assert_array_equal(window(new_music, 3.01, 4), window(old_music, 3.01, 4))
    ramp = [rms(window(new_music, t, t + .01))[0] for t in (.91, .94, .97)]
    assert ramp[0] > ramp[1] > ramp[2]

    score = {**plan, "foley": {**plan["foley"], "events": [[2.2, "click"]]}}
    dry, voice_and_foley = mix(project, {**score, "bgmMode": "none"}, voice=True)
    mixed, gated = mix(project, {**score, "dropouts": dropouts}, voice=True)
    assert mixed["foleyCount"] == dry["foleyCount"] == 1
    np.testing.assert_array_equal(window(gated, 1.67, 2.99), window(voice_and_foley, 1.67, 2.99))


@pytest.mark.parametrize("span", [
    {"fromSec": -1, "toSec": 1}, {"fromSec": 1, "toSec": 1}, {"fromSec": 2, "toSec": 1},
    {"fromSec": 1, "toSec": 2, "gainDb": 1}, {"fromSec": 1, "toSec": 2, "fadeSec": -1},
])
def test_invalid_dropout_rejected(audio_project, span):
    project, plan = audio_project
    mix(project, {**plan, "dropouts": [span]}, expected=1)


def test_foley_presence_pan_and_legacy_plan(audio_project):
    project, plan = audio_project
    legacy = {**plan, "foley": {**plan["foley"], "events": [[.5, "click"], {"timeSec": 2, "kind": "click"}]}}
    report, old = mix(project, legacy, voice=True)
    neutral_report, neutral = mix(project, {
        **legacy, "dropouts": [], "foley": {**legacy["foley"], "presenceLiftDb": 0},
    }, voice=True)
    assert report == neutral_report and report["foleyCount"] == 2
    np.testing.assert_array_equal(old, neutral)
    _, legacy_pan = mix(project, {
        **legacy, "foley": {**legacy["foley"], "events": [
            {"timeSec": .5, "kind": "click", "pan": -.11}, {"timeSec": 2, "kind": "click", "pan": .1},
        ]},
    }, voice=True)
    np.testing.assert_array_equal(old, legacy_pan)

    score = {**plan, "bgmMode": "none"}
    events = [{"timeSec": .5, "kind": "click", "pan": -1}, {"timeSec": 2, "kind": "click", "pan": 1}]
    score["foley"] = {**plan["foley"], "events": events}
    _, plain = mix(project, score)
    assert rms(window(plain, .52, .75))[0] > 20 * rms(window(plain, .52, .75))[1]
    assert rms(window(plain, 2.02, 2.25))[1] > 20 * rms(window(plain, 2.02, 2.25))[0]
    _, lifted = mix(project, {**score, "foley": {**score["foley"], "presenceLiftDb": 5}})

    def high_low_ratio(pcm):
        clip = window(pcm, .54, .73)[:, 0]
        power = abs(np.fft.rfft(clip * np.hanning(len(clip)))) ** 2
        hz = np.fft.rfftfreq(len(clip), 1 / SR)
        return power[(hz > 4000) & (hz < 5500)].sum() / power[(hz > 750) & (hz < 1150)].sum()

    assert high_low_ratio(lifted) > 1.5 * high_low_ratio(plain)
    mix(project, {**score, "foley": {**score["foley"], "events": [{**events[0], "pan": 1.01}]}}, expected=1)
