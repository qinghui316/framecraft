"""Compose six gallery captures and a speed graph into one PNG per demo."""

import json
import math
import os
import sys
from itertools import groupby
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


WIDTH, TILE_H, PANEL_H = 1920, 360, 344
TILE_W = WIDTH // 3
BG, PANEL_BG, INK, MUTED = "#f6f7f5", "#fbfcfa", "#18181b", "#525e56"
LINE, GRID, TIMING = "#dce2dd", "#e6ebe6", "#d3dbd4"
COLORS = ("#15803d", "#3264bb", "#ac5b1a", "#7849ad", "#087e81", "#b64252")
INTER = Path(__file__).resolve().parents[2] / "fonts" / "Inter-var.woff"
WINDOWS_FONTS = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"


def studio_font(size, weight=500):
    fallback = WINDOWS_FONTS / ("seguisb.ttf" if weight >= 600 else "segoeui.ttf")
    for path in (INTER, fallback):
        try:
            font = ImageFont.truetype(str(path), size)
        except OSError:
            continue
        if path == INTER:
            try:
                axes = font.get_variation_axes()
                values = [weight if axis["name"] == b"Weight" else axis["default"] for axis in axes]
                font.set_variation_by_axes(values)
            except (AttributeError, OSError):
                pass
        return font
    return ImageFont.load_default(size=size)


STAMP = studio_font(16)
SMALL = studio_font(18)
BODY = studio_font(20)
LABEL = studio_font(18, 600)
TITLE = studio_font(34, 600)


def visible_pose(value):
    if isinstance(value, list):
        return (*value, 0)
    if value is not None and value.get("op", 1) >= 0.15:
        scale = math.sqrt(max(0, value.get("w", 0) * value.get("h", 0)))
        return value["x"], value["y"], scale
    return None


def speed_series(samples):
    series = {}
    for name in dict.fromkeys(key for sample in samples for key in sample):
        poses = [visible_pose(sample.get(name)) for sample in samples]
        speeds = [None]
        for a, b in zip(poses, poses[1:]):
            speeds.append(None if a is None or b is None else
                          math.hypot(b[0] - a[0], b[1] - a[1]) + abs(b[2] - a[2]) * 0.5)
        # Treat a lone jump between quiet frames as a cut.
        original = speeds.copy()
        for i, speed in enumerate(original[1:-1], start=1):
            if speed is not None and speed > 60:
                before, after = original[i - 1:i + 2:2]
                if before is not None and after is not None and max(before, after) < 0.1 * speed:
                    speeds[i] = None
        series[name] = speeds
    return series


def measure_moves(series, fps):
    moves = []
    for name, speeds in series.items():
        active = []

        def finish():
            if len(active) < 3:
                return
            first, last = active[0], active[-1]
            steps = speeds[first:last + 1]
            path = sum(steps)
            if path < 24:
                return
            covered = 0
            for frame, step in enumerate(steps, start=1):
                covered += step
                if covered >= 0.8 * path:
                    break
            moves.append({"track": name, "from": (first - 1) / fps, "to": last / fps,
                          "path": path, "t80": frame / len(steps)})

        for i, speed in enumerate(speeds):
            if speed is None or (active and i - active[-1] > 2):
                finish()
                active = []
            if speed is not None and speed >= 0.8:
                active.append(i)
        finish()
    return sorted(moves, key=lambda move: -move["path"])


def draw_panel(sheet, demo, fps, series, moves):
    draw = ImageDraw.Draw(sheet)
    base = 2 * TILE_H
    draw.rectangle((0, base, WIDTH, base + PANEL_H), fill=PANEL_BG)
    draw.line((0, base, WIDTH - 1, base), fill=LINE)
    left, top, right, bottom = 96, base + 93, 1408, base + 288
    title = f"OM.{demo['name']}"
    baseline = base + 52
    draw.text((40, baseline), title, anchor="ls", font=TITLE, fill=INK)
    group_x = 40 + draw.textlength(title, font=TITLE) + 28
    draw.text((group_x, baseline), demo["group"], anchor="ls", font=BODY, fill=MUTED)
    draw.text((right, baseline), f"Speed (px/frame @{fps} fps)", anchor="rs", font=BODY, fill=MUTED)
    peak = max((speed for track in series.values() for speed in track if speed is not None), default=0)
    ceiling = max(4, math.ceil(peak / 4) * 4)
    x_at = lambda t: left + (right - left) * t / demo["dur"]
    y_at = lambda speed: bottom - (bottom - top) * speed / ceiling
    for i in range(5):
        value = ceiling * i / 4
        y = y_at(value)
        draw.line((left, y, right, y), fill=GRID if i else LINE)
        draw.text((left - 16, y), f"{value:g}", anchor="rm", font=SMALL, fill=MUTED)
        t = demo["dur"] * i / 4
        draw.line((x_at(t), bottom, x_at(t), bottom + 5), fill=LINE)
        draw.text((x_at(t), bottom + 11), f"{t:.2f} s", anchor="mt", font=SMALL, fill=MUTED)
    for frame in demo["frames"]:
        x = x_at(frame["t"])
        draw.line((x, top, x, bottom), fill=TIMING)

    travel = lambda name: sum(speed for speed in series[name] if speed is not None)
    ranked = sorted(series, key=travel, reverse=True)[:len(COLORS)]
    colors = dict(zip(ranked, COLORS))
    for name, color in colors.items():
        for visible, run in groupby(enumerate(series[name]), key=lambda item: item[1] is not None):
            if visible:
                points = [(x_at(i / fps), y_at(speed)) for i, speed in run]
                if len(points) > 1:
                    draw.line(points, fill=color, width=3, joint="curve")
                else:
                    draw.point(points[0], fill=color)

    draw.line((1450, top, 1450, bottom + 24), fill=LINE)
    draw.text((1484, top), "Track", anchor="lt", font=LABEL, fill=INK)
    draw.text((1876, top), "t80", anchor="rt", font=LABEL, fill=INK)
    draw.line((1484, top + 26, 1876, top + 26), fill=LINE)
    longest = {}
    for move in moves:
        longest.setdefault(move["track"], move["t80"])
    for i, (name, color) in enumerate(colors.items(), start=1):
        y = top + 18 + i * 28
        draw.rounded_rectangle((1484, y - 2, 1507, y + 1), radius=2, fill=color)
        draw.text((1521, y), name, anchor="lm", font=SMALL, fill=INK)
        value = f"{longest[name]:.2f}" if name in longest else "—"
        draw.text((1876, y), value, anchor="rm", font=SMALL, fill=MUTED)
    return peak


def make_sheet(demo, fps, out):
    sheet = Image.new("RGB", (WIDTH, 2 * TILE_H + PANEL_H), BG)
    draw = ImageDraw.Draw(sheet)
    for i, frame in enumerate(demo["frames"]):
        x, y = i % 3 * TILE_W, i // 3 * TILE_H
        with Image.open(frame["file"]) as image:
            tile = image.convert("RGB")
        if tile.size != (TILE_W, TILE_H):
            tile = tile.resize((TILE_W, TILE_H), Image.Resampling.LANCZOS)
        sheet.paste(tile, (x, y))
        draw.rounded_rectangle((x + 18, y + TILE_H - 47, x + 106, y + TILE_H - 15),
                               radius=16, fill="#ffffff", outline=LINE)
        draw.text((x + 62, y + TILE_H - 31), f"{frame['t']:.2f} s", anchor="mm", font=STAMP, fill=MUTED)

    for x in range(0, WIDTH, TILE_W):
        draw.line((x, 0, x, 2 * TILE_H - 1), fill=LINE)
    draw.line((WIDTH - 1, 0, WIDTH - 1, 2 * TILE_H - 1), fill=LINE)
    for y in (0, TILE_H):
        draw.line((0, y, WIDTH - 1, y), fill=LINE)

    series = speed_series(demo["tracks"])
    moves = measure_moves(series, fps)
    peak = draw_panel(sheet, demo, fps, series, moves)
    path = out / f"{demo['name']}.png"
    sheet.save(path)
    return {"name": demo["name"], "group": demo["group"], "file": str(path), "peak": peak, "moves": moves}


def main():
    job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    out = Path(job["out"])
    out.mkdir(parents=True, exist_ok=True)
    print(json.dumps([make_sheet(demo, job["fps"], out) for demo in job["demos"]]))


if __name__ == "__main__":
    main()
