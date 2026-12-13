"""Crop held-zoom stage captures and composite the separately rasterized HUD."""

import base64
import io
import json
import sys

import numpy as np
from PIL import Image


def read_png(data):
    return Image.open(io.BytesIO(base64.b64decode(data))).convert("RGBA")


def resample(frame, overlays):
    size = (frame["width"], frame["height"])
    image = read_png(frame["png"])
    left, top, right, bottom = frame["crop"]
    # Chromium rounds the clipped raster size to whole device pixels.
    crop = (left, top, min(right, image.width), min(bottom, image.height))
    image = image.resize(size, Image.Resampling.LANCZOS, box=crop)
    if frame.get("overlay"):
        overlays[frame["index"]] = read_png(frame["overlay"]).resize(size, Image.Resampling.LANCZOS)
    if frame["hud"]:
        image = Image.alpha_composite(image, overlays[frame["index"]])
    if not frame["transparent"]:
        image = Image.fromarray(np.asarray(image)[..., :3])
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", compress_level=1)
    return {"png": base64.b64encode(buffer.getvalue()).decode("ascii")}


def main():
    overlays = {}
    for line in sys.stdin:
        try:
            result = resample(json.loads(line), overlays)
        except (ValueError, OSError, KeyError) as error:
            result = {"error": str(error)}
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
