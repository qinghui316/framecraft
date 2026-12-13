"""Offline checks for the director references and first-party launch film."""

import codecs
import re
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest
from PIL import Image

from test_phase6_alignment import (
    CRAFT,
    FENCE,
    LINK,
    MOJIBAKE,
    ROOT,
    SKILL,
    markdown_anchors,
)


CAMERA = CRAFT / "camera-and-staging.md"
EXEMPLARS = CRAFT / "exemplars-and-cinema.md"
EXAMPLES = (SKILL / "assets" / "exemplars").resolve()
EXEMPLAR_DIR = EXAMPLES / "framecraft-every-frame"
EXEMPLAR_SHEET = EXEMPLAR_DIR / "contact-sheet.jpg"
EXEMPLAR_FILM = EXEMPLAR_DIR / "framecraft-every-frame.mp4"
EXEMPLAR_GIF = EXEMPLAR_DIR / "hero.gif"
EXEMPLAR_README = EXEMPLAR_DIR / "README.md"
WORKFLOW = ROOT / "docs" / "VIDEO_WORKFLOW.md"
DIRECTOR = SKILL / "references" / "packaging" / "director-playbook.md"
GUIDE = SKILL / "references" / "packaging" / "guide.md"
PROMO = DIRECTOR.with_name("promo.md")
ENTRYPOINTS = (
    SKILL / "SKILL.md", SKILL / "README.md", SKILL / "README.zh-CN.md",
    *(path for path in (WORKFLOW, ROOT / "AGENTS.md") if path.is_file()),
)
DOCS = (CAMERA, EXEMPLARS, DIRECTOR, GUIDE, PROMO, *ENTRYPOINTS)
CAMERA_MOVES = {
    "Dolly In / Out", "Truck / Pedestal", "Pan / Tilt", "Arc / Orbit", "Crane / Jib",
    "Tracking / POV", "Parallax", "Crash Zoom", "Rack Focus", "Roll", "Dolly Zoom",
}
# Inline links and image destinations use LINK. Reference links declare paths on
# separate lines, so validate those destinations along with the inline links.
LINK_DEFINITION = re.compile(
    r"^ {0,3}\[(?!\^)[^\]\n]+\]:[ \t]*(?:<([^>\n]+)>|([^\s]+))",
    re.MULTILINE,
)


def read_clean_utf8(path):
    data = path.read_bytes()
    assert not data.startswith(codecs.BOM_UTF8), path
    body = data.decode("utf-8", errors="strict")
    assert not MOJIBAKE.search(body), (path, MOJIBAKE.findall(body))
    return body


def relative_links(path):
    body = FENCE.sub("", read_clean_utf8(path))
    for pattern in (LINK, LINK_DEFINITION):
        for match in pattern.finditer(body):
            raw = match[1] or match[2]
            url = urlsplit(raw)
            if url.scheme or url.netloc:
                continue
            target = (path.parent / unquote(url.path)).resolve() if url.path else path
            yield raw, target, unquote(url.fragment)


def test_exemplar_is_a_decodable_large_jpeg():
    with Image.open(EXEMPLAR_SHEET) as sheet:
        assert sheet.format == "JPEG", EXEMPLAR_SHEET
        assert sheet.width >= 1920 and sheet.height >= 960, sheet.size
        sheet.verify()
    with Image.open(EXEMPLAR_SHEET) as sheet:
        sheet.load()
    assert EXEMPLAR_FILM.is_file()
    assert EXEMPLAR_FILM.stat().st_size > 100 * 1024
    with EXEMPLAR_FILM.open("rb") as film:
        assert film.read(8)[4:8] == b"ftyp"
    assert EXEMPLAR_GIF.is_file()
    assert 100 * 1024 < EXEMPLAR_GIF.stat().st_size < 6 * 1024 * 1024
    with EXEMPLAR_GIF.open("rb") as gif:
        assert gif.read(6) in (b"GIF87a", b"GIF89a")


@pytest.mark.parametrize("path", DOCS, ids=[path.name for path in DOCS])
def test_director_doc_encoding_and_relative_links(path):
    links = list(relative_links(path))
    assert links, path
    for raw, target, fragment in links:
        assert target.exists(), (path, raw)
        if fragment and target.suffix == ".md":
            assert fragment in markdown_anchors(target), (path, raw)


def test_director_test_source_is_clean_utf8():
    read_clean_utf8(Path(__file__))


def test_camera_guide_preserves_the_camera_move_reference():
    body = read_clean_utf8(CAMERA)
    for move in CAMERA_MOVES:
        assert move in body


def test_exemplar_guide_embeds_first_party_sheet_and_index():
    body = read_clean_utf8(EXEMPLARS)
    assert re.search(
        r"!\[[^\]\n]+\]\(\.\./\.\./assets/exemplars/framecraft-every-frame/contact-sheet\.jpg\)",
        body,
    )
    assert EXEMPLAR_README in {target for _, target, _ in relative_links(EXEMPLARS)}
    assert {EXEMPLAR_SHEET, EXEMPLAR_FILM, EXEMPLAR_GIF} <= {
        target for _, target, _ in relative_links(EXEMPLAR_README)
    }


def test_no_noncommercial_third_party_exemplars_remain():
    for path in (
        EXAMPLES / "onetake-cases",
        EXAMPLES / "LICENSE-POLYFORM.txt",
        EXAMPLES / "hybrid-five-track",
        SKILL / "assets" / "craft-gallery" / "exemplars",
    ):
        assert not path.exists(), path


@pytest.mark.parametrize("path", ENTRYPOINTS, ids=[path.name for path in ENTRYPOINTS])
def test_promo_is_directly_discoverable(path):
    assert PROMO.resolve() in {target for _, target, _ in relative_links(path)}


def test_promo_decisions_and_shared_art_direction():
    body = read_clean_utf8(PROMO)
    assert re.findall(r"^## (.+)$", body, re.MULTILINE) == ["1. 创意与素材", "2. 制作", "3. 交付与实看"]
    links = {(target, anchor) for _, target, anchor in relative_links(PROMO)}
    assert (SKILL / "SKILL.md", "用户确认与授权") in links
    assert {
        CAMERA, EXEMPLARS, CRAFT / "rhythm-and-carry.md", CRAFT / "motion-primitives.md",
        CRAFT / "sound-and-judgement.md", SKILL / "assets/craft-kit/README.md",
        SKILL / "scripts/packaging/rh_video.py", PROMO.with_name("tool-routing.md"),
        PROMO.with_name("production-and-qc.md"),
    } <= {target for target, _ in links}
    assert {CAMERA, EXEMPLARS, EXEMPLAR_SHEET} <= {
        target for _, target, _ in relative_links(DIRECTOR)}


def test_skill_is_self_contained_with_zero_escaping_links():
    skill_root = SKILL.resolve()
    required_licenses = (
        SKILL / "LICENSE",
        SKILL / "THIRD_PARTY_NOTICES.md",
        SKILL / "vendor" / "onecut" / "LICENSE",
        SKILL / "assets" / "craft-gallery" / "LICENSE-MIT.txt",
        SKILL / "assets" / "craft-kit" / "LICENSE-APACHE-2.0.txt",
        EXAMPLES / "LICENSES" / "TABLE-VIDEOSOP-MIT.txt",
        EXAMPLES / "LICENSES" / "TABLE-VIDEOSOP-CC-BY-4.0.txt",
    )
    for lic in required_licenses:
        assert lic.is_file(), lic

    markdown = [
        md for md in sorted(skill_root.rglob("*.md"))
        if not {"assets", "vendor"}.intersection(md.relative_to(skill_root).parts)
    ]
    for md in [*markdown, EXEMPLAR_README]:
        if not md.name.startswith("README"):
            forbidden = ("Claude Code", "~/.claude", "Write 工具", "Read 工具", "ImageGen", "Codex")
            assert not any(word.lower() in read_clean_utf8(md).lower() for word in forbidden), md
        for raw, target, fragment in relative_links(md):
            assert target.is_relative_to(skill_root), f"External link in {md}: {raw} -> {target}"
            assert target.exists(), f"Broken internal link in {md}: {raw} -> {target}"
            if fragment and target.suffix == ".md":
                assert fragment in markdown_anchors(target), (md, raw)


def test_bundled_onecut_cli_is_self_contained_and_runnable(tmp_path):
    onecut = SKILL / "vendor" / "onecut"
    required_files = (
        "package.json",
        "LICENSE",
        "THIRD_PARTY.md",
        "cli/om.js",
        "runtime/om-engine.js",
        "looks/looks.json",
        "studio/index.html",
        "gallery/gallery.html",
    )
    for name in required_files:
        assert (onecut / name).is_file(), name
    for name in ("templates", "fonts"):
        assert (onecut / name).is_dir(), name

    cli = onecut / "cli" / "om.js"
    for args, expected in (
        (("theme", "list"), ("porcelain", "editorial-cn")),
        (("templates",), ("blank",)),
    ):
        result = subprocess.run(
            ["node", str(cli), *args],
            cwd=tmp_path,
            capture_output=True,
            encoding="utf-8",
            timeout=30,
        )
        assert result.returncode == 0, (result.args, result.stdout, result.stderr)
        for name in expected:
            assert name in result.stdout, (result.args, name, result.stdout)

    routing = read_clean_utf8(DIRECTOR.with_name("tool-routing.md"))
    assert "vendor/onecut/cli/om.js" in routing
