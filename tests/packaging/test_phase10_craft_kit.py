"""Exercise the distributed shot, its isolated DOMs and the actual audio mixer."""
import json
import shutil
import tempfile
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from test_phase3_state_and_assembly import PACKAGING, SKILL, python_json, run, write_json

KIT = SKILL / "assets/craft-kit"
CLI = SKILL / "vendor/onecut/cli/om.js"


@pytest.fixture
def shot():
    with tempfile.TemporaryDirectory(prefix="framecraft-kit-") as directory:
        root = Path(directory)
        for folder in ("runtime", "themes", "primitives"):
            shutil.copytree(KIT / folder, root / folder)
        shutil.copy2(KIT / "starter/index.html", root / "index.html")
        yield root


@pytest.mark.parametrize("width,height", [(1920, 1080), (1080, 1920)])
def test_onecut_starter_and_seek_order(shot, width, height):
    page = shot / "index.html"
    html = page.read_text(encoding="utf-8").replace('data-width="1920" data-height="1080"',
                                                     f'data-width="{width}" data-height="{height}"')
    page.write_text(html, encoding="utf-8")
    assert not [f for f in json.loads(run("node", CLI, "check", shot, "--json").stdout) if f["level"] == "error"]
    probe = json.loads(run("node", CLI, "probe", shot, "--json").stdout)
    assert probe["summary"]["bare"] == probe["summary"]["inframeViolations"] == 0
    assert any(o["id"] == "request" and o["totalTravelPx"] > 30 for o in probe["objects"])
    reading = json.loads(run("node", CLI, "legible", shot, "--size", f"{width}x{height}", "--json").stdout)
    assert reading["ok"] and (reading["width"], reading["height"]) == (width, height)
    sizes = {w["word"]: w["px"] for w in reading["words"]}
    assert sizes["第三个镜头"] == pytest.approx(48, abs=.1)
    assert sizes["已定位到"] == pytest.approx(38, abs=.1)

    # One browser seeks forward, backward, then directly back to the first time.
    stills = shot / "stills"
    run("node", CLI, "still", shot, "--at", "2.2,0.03,0.9,2.2", "--out", stills)
    from_capture = (CLI.parent / "lib/capture.js").as_uri()
    script = """
      const {openLocalFilm} = await import(process.argv[1]);
      const film = await openLocalFilm(process.argv[2]);
      try {
        const frames = [];
        const pixels = [];
        for (const t of [0, 2.2, 0.03, 0.9, 2.2, 0]) {
          await film.seek(t);
          pixels.push((await film.shot()).toString("base64"));
          frames.push(await film.evaluate('window.__legible(' + t + ').map(w => w.word)'));
        }
        if (pixels[0] !== pixels[5] || pixels[1] !== pixels[4] || pixels[1] === pixels[2] || pixels[2] === pixels[3])
          throw new Error("Rendered pixels do not follow the shot clock");
        if (film.errors.length) throw new Error(film.errors.join('\\n'));
        console.log(JSON.stringify(frames));
      } finally { await film.close(); }
    """
    samples = json.loads(run("node", "--input-type=module", "-e", script, from_capture, shot).stdout)
    first, late, early, before_second, replay, first_again = samples
    assert first == first_again == ["标记"]
    assert late == replay and "选中帧" in late
    assert early == ["标记"] and "的入点" in before_second and "时间线" not in before_second
    frames = sorted(stills.glob("*.png"))
    assert frames
    with Image.open(frames[0]) as im:
        assert im.size == (width, height)


def test_repeated_root_primitive_isolation(shot):
    # Both scripts query document.getElementById("root") and register the same timeline name.
    driver = """
      const {openLocalFilm} = await import(process.argv[1]);
      const film = await openLocalFilm(process.argv[2]);
      try {
        const state = await film.evaluate(`(async () => {
          const original = window.__seek;
          const html = await (await fetch("primitives/before-after-wipe.html")).text();
          const a = CraftKit.mount("#input", html, {variables:{label_a:"Input A", rest_split:20},
            slots:{before:"First source"}});
          const b = CraftKit.mount("#output", html, {variables:{label_a:"Input B", rest_split:70},
            startOffset:1, slots:{before:"Second source"}});
          await Promise.all([a.ready,b.ready]);
          CraftKit.seek(.5);
          const hidden = b.frame.style.visibility;
          const snapshots = [];
          for (const t of [2.8, .2, 2.8]) {
            CraftKit.seek(t);
            snapshots.push([a,b].map(i => {
              const doc = i.frame.contentDocument;
              return [doc.querySelector('[data-slot="before"]').textContent,
                doc.querySelector(".baw-chip-a").textContent === (i===a ? "Input A":"Input B"),
                doc.querySelector(".baw-stage").style.getPropertyValue("--baw-split")];
            }));
          }
          const chip = a.frame.contentDocument.querySelector(".baw-chip-a");
          chip.style.transform = "scaleY(.4)";
          const measured = CraftKit.legible(2.8).find(entry => entry.word === "Input A");
          return {hidden,snapshots,measured,unique:a.id!==b.id, clock:original===window.__seek,
            root:document.querySelector("[data-composition-id]").dataset.compositionId,
            htmlId:document.documentElement.dataset.compositionId || null};
        })()`);
        console.log(JSON.stringify(state));
      } finally { await film.close(); }
    """
    result = json.loads(run("node", "--input-type=module", "-e", driver, (CLI.parent / "lib/capture.js").as_uri(),
                            shot).stdout)
    assert result["clock"] and result["unique"] and result["htmlId"] is None and result["root"] == "edit"
    assert result["hidden"] == "hidden"
    assert result["measured"]["squash"] == pytest.approx(.4, abs=.01)
    assert result["measured"]["readState"] == "in-frame"
    end, early, replay = result["snapshots"]
    assert end == replay and early != end
    assert end == [["First source", True, "20"], ["Second source", True, "70"]]


def test_existing_kit_mounts_and_lower_thirds_clear_active_subtitles(shot):
    names = [entry["id"] for entry in json.loads((KIT / "manifest.json").read_bytes())["primitives"]]
    driver = """
      const {openLocalFilm} = await import(process.argv[1]);
      const film = await openLocalFilm(process.argv[2]);
      try {
        const bounds = await film.evaluate(`(async () => {
          const bounds = {};
          const container = document.querySelector("#input");
          container.style.cssText = "inset:0;width:100%;height:100%";
          for (const name of ${process.argv[3]}) {
            const html = await (await fetch("primitives/" + name + ".html")).text();
            const instance = CraftKit.mount(container, html);
            await instance.ready;
            for (const t of [4.5, 0, 2]) instance.seek(t);
            if (name.startsWith("lt-")) {
              const doc = instance.frame.contentDocument;
              const bar = doc.querySelector(".lt");
              bounds[name] = [bar.getBoundingClientRect().bottom];
              doc.getElementById("root").style.setProperty("--lower-third-bottom", "300px");
              bounds[name].push(bar.getBoundingClientRect().bottom);
            }
          }
          return bounds;
        })()`);
        if (film.errors.length) throw new Error(film.errors.join("\\n"));
        console.log(JSON.stringify(bounds));
      } finally { await film.close(); }
    """
    bounds = json.loads(run("node", "--input-type=module", "-e", driver, (CLI.parent / "lib/capture.js").as_uri(),
                            shot, json.dumps(names)).stdout)
    assert bounds == {"lt-clean-bar": [864, 780], "lt-side-rule": [864, 780]}


def test_window_stats_recorded_mapping_and_actual_placements(shot):
    manifest = json.loads((KIT / "sfx/manifest.json").read_bytes())
    run("ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=2200:duration=1", shot / "music.wav")
    plan = {"bgmMode": "custom", "file": "music.wav", "sfxDir": str(KIT / "sfx"),
            "reviewWindows": [{"fromSec": 0, "toSec": .5}],
            "foley": {"mapping": manifest["mapping"], "requireRecorded": True,
                      "events": [[.12, "finger-snap"], [.13, "finger-snap"], [.98, "finger-snap"]]}}
    output = python_json(PACKAGING / "audio_mix.py", "--plan", write_json(shot / "plan.json", plan),
                         "--duration", 1, "--window-stats", "--out", shot / "mix.wav")
    window, = output["eventWindows"]
    assert window["eventCount"] == 1 and window["musicRmsDbfs"] < 0 and window["foleyRmsDbfs"] < 0
    band = output["onsetBand"]
    assert (band["windowMs"], band["bandHz"], band["window"]) == (60, [1000, 6000], "hann")
    assert [(o["timeSec"], o["samplesUsed"]) for o in band["onsets"]] == [(.12, 2880), (.98, 960)]
    assert window["onsets"] == band["onsets"][:1]
    assert all(np.isfinite(o["foleyMinusMusicDb"]) for o in band["onsets"])


def test_short_window_band_is_stereo_and_frequency_selective(monkeypatch):
    monkeypatch.syspath_prepend(str(PACKAGING))
    from audio_mix import SR, onset_band_stats

    t = np.arange(SR) / SR
    tone = np.sin(2 * np.pi * 2000 * t)
    music = np.column_stack([tone, -tone])  # Mono folding would cancel the reference.
    effect = 2 * music + 20 * np.sin(2 * np.pi * 200 * t)[:, None]
    effect[int(.06 * SR):] = 0
    delta = onset_band_stats(music, effect, [0])["onsets"][0]["foleyMinusMusicDb"]
    assert delta == pytest.approx(6.02, abs=.02)
