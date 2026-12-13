"""Capture deterministic frames from a page with synchronous window.__step(t, dt).

Both values are in seconds. The hook renders the scene at time t before returning.
Use --wait and --setup to adapt existing hooks and pause the page's animation loop.
"""

import argparse
import base64
from contextlib import ExitStack
from io import BytesIO
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image
from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeout, sync_playwright


STEP = """const step = (t, dt) => {
  if (typeof window.__step(t, dt)?.then === 'function') {
    throw new Error('window.__step(t, dt) must finish synchronously');
  }
};"""

# Read WebGL before yielding, so this also works without preserveDrawingBuffer.
CANVAS_FRAME = """({ selector, samples }) => {
  """ + STEP + """
  const copy = document.createElement('canvas');
  const ctx = copy.getContext('2d', { willReadFrequently: true });
  let sum;
  for (const [time, delta] of samples) {
    step(time, delta);
    const canvas = document.querySelector(selector);
    if (!(canvas instanceof HTMLCanvasElement) || !canvas.width || !canvas.height) {
      throw new Error('Expected a nonempty canvas matching ' + selector);
    }
    if (!sum) {
      copy.width = canvas.width;
      copy.height = canvas.height;
      sum = new Float64Array(copy.width * copy.height * 4);
    } else if (canvas.width !== copy.width || canvas.height !== copy.height) {
      throw new Error('Canvas dimensions changed during the shutter interval');
    }
    ctx.clearRect(0, 0, copy.width, copy.height);
    ctx.drawImage(canvas, 0, 0);
    if (samples.length === 1) break;
    const { data } = ctx.getImageData(0, 0, copy.width, copy.height);
    for (let i = 0; i < data.length; i += 4) {
      const alpha = data[i + 3];
      sum[i] += data[i] * alpha;
      sum[i + 1] += data[i + 1] * alpha;
      sum[i + 2] += data[i + 2] * alpha;
      sum[i + 3] += alpha;
    }
  }
  if (samples.length > 1) {
    const image = ctx.createImageData(copy.width, copy.height);
    for (let i = 0; i < sum.length; i += 4) {
      const alpha = sum[i + 3];
      if (alpha) {
        image.data[i] = Math.round(sum[i] / alpha);
        image.data[i + 1] = Math.round(sum[i + 1] / alpha);
        image.data[i + 2] = Math.round(sum[i + 2] / alpha);
      }
      image.data[i + 3] = Math.round(alpha / samples.length);
    }
    ctx.putImageData(image, 0, 0);
  }
  return copy.toDataURL('image/png').split(',')[1];
}"""

STEP_AND_PAINT = """([time, delta]) => {
  """ + STEP + """
  step(time, delta);
  return new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
}"""


def screenshot_frame(page, samples, target):
    if len(samples) == 1:
        page.evaluate(STEP_AND_PAINT, samples[0])
        page.screenshot(path=target)
        return
    total = None
    for sample in samples:
        page.evaluate(STEP_AND_PAINT, sample)
        with Image.open(BytesIO(page.screenshot())) as image:
            pixels = np.asarray(image.convert("RGB"), dtype=np.float32)
            if total is None:
                total = pixels.copy()
            else:
                total += pixels
    Image.fromarray(np.rint(total / len(samples)).astype(np.uint8)).save(target)


def capture(args, url, directory, count):
    # Let ANGLE pick the native backend on each OS. Use software WebGL for --no-gpu.
    gpu_args = ["--enable-gpu", "--ignore-gpu-blocklist"] if args.gpu else [
        "--use-angle=swiftshader", "--enable-unsafe-swiftshader",
    ]
    offsets = [args.shutter * ((index + 0.5) / args.sub - 0.5) for index in range(args.sub)]
    previous = args.t0 + (offsets[0] - 1) / args.fps
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(args=gpu_args)
        try:
            page = browser.new_page(
                viewport={"width": args.width, "height": args.height}, device_scale_factor=args.dpr,
            )
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(url, wait_until="load")
            try:
                page.wait_for_function(args.wait, timeout=60_000)
            except PlaywrightTimeout as error:
                raise ValueError(f"--wait never became true: {args.wait}") from error
            if args.settle > 0:
                page.wait_for_timeout(int(round(args.settle * 1000)))
            if args.setup:
                page.evaluate("() => {\n" + args.setup + "\n}")
            if not page.evaluate("typeof window.__step === 'function'"):
                raise ValueError("define window.__step(t, dt) in the page or with --setup")
            for index in range(count):
                samples = []
                for offset in offsets:
                    time = args.t0 + (index + offset) / args.fps
                    samples.append([time, time - previous])
                    previous = time
                target = directory / f"{index:04d}.png"
                if args.readback == "canvas":
                    png = page.evaluate(CANVAS_FRAME, {"selector": args.sel, "samples": samples})
                    target.write_bytes(base64.b64decode(png))
                else:
                    screenshot_frame(page, samples, target)
                if errors:
                    raise ValueError(f"page error at frame {index}: {errors[0]}")
                if (index + 1) % 60 == 0 and index + 1 < count:
                    print(f"captured {index + 1}/{count} frames", file=sys.stderr)
        finally:
            browser.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", help="local HTML file or http(s) URL")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--dur", type=float, required=True)
    parser.add_argument("--t0", type=float, default=0)
    parser.add_argument("--fps", type=float, default=30)
    parser.add_argument("--sub", type=int, default=4)
    parser.add_argument("--shutter", type=float, default=0.5)
    parser.add_argument("--width", type=int, default=1440)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--dpr", type=float, default=1)
    parser.add_argument("--readback", choices=["canvas", "screenshot"], default="canvas")
    parser.add_argument("--sel", default="canvas")
    parser.add_argument("--wait", default="true")
    parser.add_argument("--settle", type=float, default=0.0)
    parser.add_argument("--setup")
    parser.add_argument("--mp4", type=Path)
    gpu = parser.add_mutually_exclusive_group()
    gpu.add_argument("--gpu", dest="gpu", action="store_true", default=True)
    gpu.add_argument("--no-gpu", dest="gpu", action="store_false")
    args = parser.parse_args()
    for field in ("dur", "fps", "sub", "width", "height", "dpr"):
        value = getattr(args, field)
        if not math.isfinite(value) or value <= 0:
            parser.error(f"--{field} must be positive and finite")
    if not math.isfinite(args.settle) or args.settle < 0:
        parser.error("--settle must be nonnegative and finite")
    if not math.isfinite(args.t0) or not 0 <= args.shutter <= 1:
        parser.error("--t0 must be finite and --shutter must be between 0 and 1")
    if args.mp4 and shutil.which("ffmpeg") is None:
        parser.error("ffmpeg is required for --mp4")

    url = args.source if "://" in args.source else Path(args.source).resolve().as_uri()
    count = max(1, math.floor(args.dur * args.fps + 0.5))
    args.out.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        directory = Path(stack.enter_context(TemporaryDirectory(prefix=".step-record-", dir=args.out)))
        capture(args, url, directory, count)
        if args.mp4:
            args.mp4.parent.mkdir(parents=True, exist_ok=True)
            movie = Path(stack.enter_context(TemporaryDirectory(prefix=".step-record-", dir=args.mp4.parent))) / "capture.mp4"
            subprocess.run([
                "ffmpeg", "-nostdin", "-v", "error", "-framerate", str(args.fps), "-i", str(directory / "%04d.png"),
                "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p",
                str(movie),
            ], check=True)
            movie.replace(args.mp4)
        for frame in directory.iterdir():
            frame.replace(args.out / frame.name)
        for frame in args.out.glob("*.png"):
            if re.fullmatch(r"[0-9]{4,}", frame.stem) and int(frame.stem) >= count:
                frame.unlink()
    print(f"{count} frames in {args.out} ({args.sub} samples, {args.shutter:g} shutter, {args.readback})")
    if args.mp4:
        print(f"wrote {args.mp4}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, PlaywrightError, subprocess.CalledProcessError) as error:
        sys.exit(f"step-record: {error}")
