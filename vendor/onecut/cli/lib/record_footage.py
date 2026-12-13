"""Record Playwright interactions and extract a 30 fps timeline.

The JSON config contains cases with name, url, drive and optional prep.
Top-level options are viewport, coord_space, settle_ms, preroll_ms and tail_ms.
Paths in a case are relative to the configuration file.
"""

import argparse
import asyncio
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from PIL import Image
from playwright.async_api import Error as PlaywrightError, async_playwright


MARK_ACTION_START = """async () => {
  const marker = document.createElement('div');
  marker.setAttribute('popover', 'manual');
  marker.style.cssText = 'all:initial;position:fixed;inset:auto auto 0 0;margin:0;' +
    'width:24px;height:24px;background:#ff00ff;pointer-events:none;z-index:2147483647';
  document.documentElement.append(marker);
  marker.showPopover?.();
  setTimeout(() => marker.remove(), 140);
  await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
}"""


async def sweep(mouse, points, duration):
    if len(points) < 2 or duration < 0:
        raise ValueError("sweep needs at least two points and a nonnegative dur")
    await mouse.move(*points[0])
    clock = asyncio.get_running_loop().time
    start = clock()
    segment_time = duration / (len(points) - 1)
    samples = max(1, round(60 * segment_time))
    for segment, ((x0, y0), (x1, y1)) in enumerate(zip(points, points[1:])):
        for index in range(1, samples + 1):
            fraction = index / samples
            deadline = start + (segment + fraction) * segment_time
            await asyncio.sleep(max(0, deadline - clock()))
            eased = fraction * fraction * (3 - 2 * fraction)
            await mouse.move(x0 + (x1 - x0) * eased, y0 + (y1 - y0) * eased)


async def drive(page, steps, scale):
    path = {}
    events = []
    sweeps = []
    clock = asyncio.get_running_loop().time
    t0 = clock()
    now = lambda: round(max(0.0, clock() - t0), 3)

    def point(pair):
        x, y = pair
        return [x * scale[0], y * scale[1]]

    for step in steps:
        at = now()
        if "sweep" in step:
            points = [point(pair) for pair in step["sweep"]]
            duration = step["dur"]
            await sweep(page.mouse, points, duration)
            end = now()
            path.update(pts=points, dur=duration)
            sweeps.append({"at": at, "end": end, "dur": duration, "pts": points})
            events.append({"kind": "sweep", "at": at, "end": end, "dur": duration, "pts": points})
        elif "wheel" in step:
            wheel = step["wheel"]
            count, distance, gap = wheel["n"], wheel["dy"], wheel.get("gap_ms", 200)
            dx = wheel.get("dx", 0)
            path.setdefault("wheel", []).append([count, distance, gap])
            for _ in range(count):
                await page.mouse.wheel(dx, distance)
                await page.wait_for_timeout(gap)
            events.append({"kind": "wheel", "at": at, "end": now(), "n": count, "dx": dx, "dy": distance, "gap_ms": gap})
        elif "click" in step:
            pt = point(step["click"])
            await page.mouse.click(*pt)
            events.append({"kind": "click", "at": at, "pt": pt})
        elif "click_text" in step:
            locator = page.get_by_role("button", name=re.compile(step["click_text"]))
            await locator.wait_for(state="visible")
            box = await locator.bounding_box()
            pt = [round(box["x"] + box["width"] / 2, 2), round(box["y"] + box["height"] / 2, 2)] if box else None
            click_at = now()
            await locator.click()
            events.append({"kind": "click_text", "at": click_at, "text": step["click_text"], "pt": pt})
        elif "key" in step:
            await page.keyboard.press(step["key"])
            events.append({"kind": "key", "at": at, "key": step["key"]})
        elif "wait" in step:
            await page.wait_for_timeout(step["wait"])
            events.append({"kind": "wait", "at": at, "end": now(), "ms": step["wait"]})
        elif "eval" in step:
            await page.evaluate(step["eval"])
            events.append({"kind": "eval", "at": at})
        else:
            raise ValueError(f"unknown action: {step}")
    if sweeps:
        path["sweeps"] = sweeps
    if events:
        path["events"] = events
    return path


def locate_marker(frames):
    for index, frame in enumerate(frames):
        with Image.open(frame) as image:
            width, height = image.size
            patch = image.crop((0, max(0, height - 16), min(16, width), height)).convert("RGB")
            pixels = iter(patch.tobytes())
            magenta = sum(r > 180 and b > 180 and g < 90 for r, g, b in zip(pixels, pixels, pixels))
            if magenta >= 0.8 * patch.width * patch.height:
                return index
    return None


async def record(config, out, cases, settings, scratch):
    width, height = settings.get("viewport", [1920, 1200])
    if min(width, height) < 2:
        raise ValueError("viewport dimensions must be at least 2 pixels")
    coord_width, coord_height = settings.get("coord_space", [width, height])
    scale = width / coord_width, height / coord_height
    paths = {}
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        for case in cases:
            name = case["name"]
            url = case["url"]
            if "://" not in url:
                url = (config.parent / url).resolve().as_uri()
            size = {"width": width, "height": height}
            context = await browser.new_context(
                viewport=size, record_video_size=size, record_video_dir=scratch / "raw",
            )
            try:
                page = await context.new_page()
                video = page.video
                await page.goto(url, wait_until="load")
                await page.wait_for_timeout(settings.get("settle_ms", 1500))
                await drive(page, case.get("prep", []), scale)
                await page.mouse.move(width / 2, height / 2)
                await page.wait_for_timeout(settings.get("preroll_ms", 1400))
                await page.evaluate(MARK_ACTION_START)
                paths[name] = await drive(page, case["drive"], scale)
                await page.wait_for_timeout(settings.get("tail_ms", 2000))
            except (PlaywrightError, KeyError, ValueError) as error:
                raise ValueError(f"{name}: {error}") from error
            finally:
                await context.close()
            await video.save_as(scratch / f"{name}.webm")
            await video.delete()
            print(f"recorded {name}", file=sys.stderr)
        await browser.close()

    info = {}
    for case in cases:
        name = case["name"]
        frames_dir = scratch / "frames" / name
        frames_dir.mkdir(parents=True)
        subprocess.run([
            "ffmpeg", "-nostdin", "-v", "error", "-i", str(scratch / f"{name}.webm"),
            "-vf", "fps=30", "-threads", "1", "-q:v", "2", str(frames_dir / "%04d.jpg"),
        ], check=True)
        frames = sorted(frames_dir.glob("*.jpg"), key=lambda path: int(path.stem))
        info[name] = {"n": len(frames), "mark": locate_marker(frames)}
        if info[name]["mark"] is None:
            print(f"warning: no action marker found for {name}", file=sys.stderr)

    for case in cases:
        name = case["name"]
        video = f"{name}.webm"
        (scratch / video).replace(out / video)
        target = out / "frames" / name
        target.mkdir(parents=True, exist_ok=True)
        for frame in (scratch / "frames" / name).iterdir():
            frame.replace(target / frame.name)
        for frame in target.glob("*.jpg"):
            if re.fullmatch(r"[0-9]{4,}", frame.stem) and int(frame.stem) > info[name]["n"]:
                frame.unlink()

    for filename, value in (("info.json", info), ("paths.json", paths)):
        manifest = scratch / filename
        manifest.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        manifest.replace(out / filename)
    return {"out": str(out), "info": info, "paths": paths}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("config", type=Path)
    parser.add_argument("--out", type=Path, default=Path("footage"))
    args = parser.parse_args()
    if shutil.which("ffmpeg") is None:
        parser.error("ffmpeg is required")
    config, out = args.config.resolve(), args.out.resolve()
    settings = json.loads(config.read_text(encoding="utf-8-sig"))
    cases = settings["cases"]
    seen = set()
    for case in cases:
        name = case["name"]
        if not name or name.startswith(".") or name.endswith((" ", ".")) or re.search(r'[<>:"/\\|?*\x00-\x1f]', name):
            raise ValueError(f"invalid case name: {name!r}")
        if name.casefold() in seen:
            raise ValueError(f"duplicate case name: {name!r}")
        seen.add(name.casefold())
    out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".record-", dir=out) as directory:
        result = asyncio.run(record(config, out, cases, settings, Path(directory)))
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, PlaywrightError, subprocess.CalledProcessError) as error:
        sys.exit(f"record: {error}")
