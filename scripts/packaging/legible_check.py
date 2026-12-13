"""检查阅读文字的实际字号、形变、出画和禁区遮挡。

  python legible_check.py --samples samples.json --spec spec.json
  python legible_check.py preview.html --size 1920x1080 --hz 10 --duration 12 --spec spec.json

样本为 [{t, words: [{word, px, squash, inFrame, box}]}]。box 数组默认为
[x, y, w, h]，boxFormat="xyxy" 或 bounds 数组表示两角，pts 可给出 [x, y] 点集。
--zones 中的数组用 [x0, y0, x1, y1]，四个值都在 0..1 时按比例解释。
网页可提供 window.__legible(t)，返回 words 数组或 {words}。也可只定位时间，
由脚本扫描 DOM。动态网页可用 --duration 或 window.__legibleDuration 指定全长。
采样接口未提供时长且无法从页面或 spec 推断时，默认检查第一秒。
"""
import argparse
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def number(value):
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("坐标、时间与阈值必须是有限数字")
    return value


def rect(value, xyxy=False):
    if isinstance(value, dict):
        if "x0" in value:
            value = [value[k] for k in ("x0", "y0", "x1", "y1")]
            xyxy = True
        else:
            value = [value[k] for k in ("x", "y", "w", "h")]
            xyxy = False
    x, y, right, bottom = map(number, value)
    if not xyxy:
        right, bottom = x + right, y + bottom
    if right < x or bottom < y:
        raise ValueError("矩形的宽高不能为负")
    return x, y, right, bottom


def word_rect(word):
    if "pts" in word:
        points = [(p["x"], p["y"]) if isinstance(p, dict) else p for p in word["pts"]]
        xs, ys = zip(*[(number(x), number(y)) for x, y in points])
        return min(xs), min(ys), max(xs), max(ys)
    if "bounds" in word:
        return rect(word["bounds"], xyxy=True)
    return rect(word["box"], xyxy=word.get("boxFormat") == "xyxy")


def zone_timeline(zones, spec, size, bottom_band):
    width, height = size
    always = {}
    for name, value in zones.items():
        box = rect(value, xyxy=True)
        if all(0 <= v <= 1 for v in box):
            box = tuple(v * dim for v, dim in zip(box, (width, height, width, height)))
        always[name] = box
    if spec and bottom_band:
        always.setdefault("subtitles_chapter", (0, height * (1 - bottom_band), width, height))

    spec_width, spec_height = map(number, spec.get("size", size))
    scale = (width / spec_width, height / spec_height) * 2
    cards = sorted((number(card["start"]), number(card["end"]),
                    tuple(v * s for v, s in zip(rect(card["box"]), scale)))
                   for card in spec.get("cards", []))
    pip = spec.get("pip", {})
    segments = [(number(s["start"]), number(s["end"]))
                for s in spec.get("segments", []) if s.get("mode") == "content_pip"]
    transition = number(pip.get("transition", 0.65))
    short = min(size)
    diameter = short * number(pip.get("diameter", 0.2))
    margins = [pip.get(f"margin_{axis}") for axis in ("x", "y")]
    mx, my = [short * number(pip.get("margin", 0.03) if m is None else m) for m in margins]
    circle = (width - mx - diameter / 2, height - my - diameter / 2, diameter / 2)

    subtitle_windows = spec.get("subtitleWindows", [])
    def at(t):
        if not bottom_band and any(start <= t < end for start, end in subtitle_windows):
            yield "subtitles", (0, height * 896 / 1080, width, height * 1016 / 1080), False
        yield from ((name, box, False) for name, box in always.items())
        if not cards:
            if any(start <= t < end for start, end in segments):
                yield "speaker", circle, True
            return

        for i, (start, end, box) in enumerate(cards):
            if start <= t < end or (i == 0 and 0 <= t < start and abs(start - transition) <= .002):
                yield "speaker", box, False
            if i and transition > 0:
                _, prev_end, prev_box = cards[i - 1]
                if prev_end <= t < start and abs(start - prev_end - transition) <= .002:
                    # remotion_spec 记录停稳区间，已知相邻站位时还原换位过程。
                    p = (t - prev_end) / (start - prev_end)
                    if p > 0:
                        p = 2 ** (20 * p - 10) / 2 if p < .5 else 1 - 2 ** (-20 * p + 10) / 2
                    yield "speaker", tuple(a + (b - a) * p for a, b in zip(prev_box, box)), False
    return at


def overlaps(box, zone, circle):
    left, top, right, bottom = box
    if left >= right or top >= bottom:
        return False
    if circle:
        x, y, radius = zone
        dx = x - min(max(x, left), right)
        dy = y - min(max(y, top), bottom)
        return dx * dx + dy * dy < radius * radius
    x0, y0, x1, y1 = zone
    return max(left, x0) < min(right, x1) and max(top, y0) < min(bottom, y1)


def inspect(samples, size, zones_at, min_px, min_squash):
    width, height = size
    report = {"ok": False, "fails": [], "covers": [], "off_frame": [], "words_checked": 0, "samples": 0}
    previous = {}
    last_t = -math.inf
    for sample in samples:
        t = number(sample["t"])
        if t < last_t or t < 0:
            raise ValueError("采样时间须非负并按时间顺序排列")
        last_t = t
        report["samples"] += 1
        active_zones = list(zones_at(t))
        current = {}
        occurrences = Counter()
        for word in sample["words"]:
            label = str(word.get("word", word.get("text", "")))
            identity = str(word.get("id", label))
            occurrences[identity] += 1
            identity = (identity, occurrences[identity])
            px, squash = number(word["px"]), number(word["squash"])
            box = word_rect(word)
            out = (word.get("inFrame") is False or box[0] < 0 or box[1] < 0
                   or box[2] > width or box[3] > height)
            reasons = [reason for reason, failed in (("min_px", px < min_px),
                       ("min_squash", squash < min_squash), ("inFrame", out)) if failed]
            report["words_checked"] += 1

            def record(group, extra=None, zone=None):
                key = (identity, group, zone)
                event = previous.get(key)
                if event is None:
                    event = {"word": label, "start": t, "end": t, **(extra or {})}
                    report[group].append(event)
                event["end"] = t
                current[key] = event
                return event

            if reasons:
                event = record("fails", {"px": px, "squash": squash, "reasons": []})
                event["reasons"] = sorted(set(event["reasons"]).union(reasons))
                event["px"] = min(px, event["px"])
                event["squash"] = min(squash, event["squash"])
            if out:
                record("off_frame", {"box": box})
            for name in dict.fromkeys(name for name, zone, circle in active_zones if overlaps(box, zone, circle)):
                record("covers", {"zone": name, "box": box}, zone=name)
        previous = current
    if not report["words_checked"]:
        report["error"] = "没有采到阅读文字，请检查采样范围或页面的阅读文字标记"
    report["ok"] = not (report["fails"] or report["covers"] or report.get("error"))
    return report


# 用每行文字的实际 Range 测量，不把空白的整行容器当成文字框。
SCAN_DOM = r"""() => {
    const hasMarked = document.querySelector('[data-read-text]:not([data-read-text="false"])') !== null;
    const items = [];
    const transformed = new Map();
    const properties = ['transform', 'translate', 'rotate', 'scale', 'perspective'];
    const cachedStyles = new Map();
    const styleOf = el => {
        if (!cachedStyles.has(el)) {
            const s = getComputedStyle(el);
            cachedStyles.set(el, {
                hidden: s.display === 'none' || Number(s.opacity) === 0 || s.contentVisibility === 'hidden',
                visibility: s.visibility, px: parseFloat(s.fontSize),
                transformed: properties.some(name => s.getPropertyValue(name) !== 'none')
            });
        }
        return cachedStyles.get(el);
    };
    const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        const el = node.parentElement;
        const word = node.textContent.trim();
        if (!word || !el || el.closest('script, style, template, noscript')) continue;
        // false 可用于排除字幕、测量用占位节点等。
        if (el.closest('[data-read-text="false"]') || (hasMarked && !el.closest('[data-read-text]'))) continue;
        if (styleOf(el).visibility !== 'visible') continue;
        const parents = [];
        for (let a = el; a; a = a.parentElement) parents.push(a);
        if (parents.some(a => styleOf(a).hidden)) continue;
        const range = document.createRange();
        const start = node.textContent.search(/\S/);
        range.setStart(node, start);
        range.setEnd(node, start + word.length);
        const screen = [...range.getClientRects()];
        if (!screen.some(b => b.width > 0 && b.height > 0)) continue;
        for (const a of parents) {
            if (styleOf(a).transformed) transformed.set(a, a.getAttribute('style'));
        }
        items.push({word, range, screen, px: styleOf(el).px, zoom: el.currentCSSZoom || 1});
    }
    try {
        for (const el of transformed.keys()) {
            el.style.setProperty('transition', 'none', 'important');
            for (const name of properties) el.style.setProperty(name, 'none', 'important');
        }
        return items.flatMap(({word, range, screen, px, zoom}) => {
            const layout = [...range.getClientRects()];
            return screen.flatMap((b, index) => {
                const base = layout[index];
                if (!base || base.width <= 0 || base.height <= 0) return [];
                const sx = b.width / base.width;
                const sy = b.height / base.height;
                const squash = Math.max(sx, sy) ? Math.min(sx, sy) / Math.max(sx, sy) : 0;
                return [{word, px: Number((px * zoom * sy).toFixed(4)), squash: Number(squash.toFixed(4)),
                    inFrame: b.left >= 0 && b.top >= 0 && b.right <= innerWidth && b.bottom <= innerHeight,
                    box: [b.x, b.y, b.width, b.height]}];
            });
        });
    } finally {
        for (const [el, style] of transformed) {
            if (style === null) el.removeAttribute('style');
            else el.setAttribute('style', style);
        }
    }
}"""


def launch_chromium(playwright):
    from playwright.sync_api import Error

    try:
        return playwright.chromium.launch()
    except Error as first_error:
        if "Executable doesn't exist" not in str(first_error):
            raise
        for channel in ("chrome", "msedge"):
            try:
                return playwright.chromium.launch(channel=channel)
            except Error:
                continue
        raise first_error


def browser_samples(target, size, hz, duration, spec):
    from playwright.sync_api import sync_playwright

    url = target if urlsplit(target).scheme in ("http", "https", "file") else Path(target).resolve().as_uri()
    with sync_playwright() as playwright, launch_chromium(playwright) as browser:
        page = browser.new_page(viewport=dict(zip(("width", "height"), size)), device_scale_factor=1)
        response = page.goto(url, wait_until="load")
        if response is not None and not response.ok:
            raise ValueError(f"页面返回 HTTP {response.status}")
        page.evaluate("() => document.fonts.ready.then(() => true)")
        if duration is None:
            timing = page.evaluate("""() => ({
                duration: Number(window.__legibleDuration) ||
                    Math.max(0, ...document.getAnimations().map(a => a.effect?.getComputedTiming().endTime / 1000)
                        .filter(Number.isFinite)),
                hook: typeof window.__legible === 'function'
            })""")
            duration = max(number(timing["duration"]), number(spec.get("duration", 0)),
                           *(number(s["end"]) for name in ("cards", "segments") for s in spec.get(name, [])))
            if not duration and timing["hook"]:
                duration = 1
        if duration < 0:
            raise ValueError("采样时长不能为负")
        # 时长是区间右边界，避免去采成片结束之后的空帧。
        for index in range(max(1, math.ceil(duration * hz))):
            t = index / hz
            supplied = page.evaluate("""async t => {
                if (typeof window.__legible === 'function') {
                    const result = await window.__legible(t);
                    if (result !== undefined && result !== null) return result;
                    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
                } else {
                    for (const animation of document.getAnimations()) {
                        animation.pause();
                        animation.currentTime = t * 1000;
                    }
                }
                return null;
            }""", t)
            words = page.evaluate(SCAN_DOM) if supplied is None else supplied
            yield {"t": t, "words": words["words"] if isinstance(words, dict) else words}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", nargs="?", help="本地 HTML 文件或 URL")
    ap.add_argument("--samples", help="读取离线采样 JSON")
    ap.add_argument("--size", help="画布尺寸，例如 1920x1080。默认读 spec，其次为 1920x1080")
    ap.add_argument("--hz", type=float, default=10)
    ap.add_argument("--duration", type=float, help="网页采样时长（秒）")
    ap.add_argument("--zones")
    ap.add_argument("--spec")
    ap.add_argument("--bottom-band", type=float, help="Override the legacy combined subtitle/chapter band")
    ap.add_argument("--min-px", type=float, default=24.0)
    ap.add_argument("--min-squash", type=float, default=0.6)
    args = ap.parse_args()
    if bool(args.samples) == bool(args.target):
        ap.error("请提供 --samples 或一个 HTML / URL")
    try:
        spec = read_json(args.spec) if args.spec else {}
        size = tuple(map(int, re.split("[xX×]", args.size) if args.size else spec.get("size", (1920, 1080))))
        if len(size) != 2 or min(size) <= 0:
            raise ValueError("--size 必须是正整数尺寸，例如 1920x1080")
        if args.bottom_band is None:
            args.bottom_band = 0 if spec.get("mode") == "promo" or "subtitleWindows" in spec else .18
        if not (number(args.hz) > 0 and 0 <= number(args.bottom_band) <= 1
                and number(args.min_px) >= 0 and 0 <= number(args.min_squash) <= 1):
            raise ValueError("无效的采样频率或门禁阈值")
        duration = number(args.duration) if args.duration is not None else None
        zones_at = zone_timeline(read_json(args.zones) if args.zones else {}, spec, size, args.bottom_band)
        samples = read_json(args.samples) if args.samples else browser_samples(args.target, size, args.hz, duration, spec)
        report = inspect(samples, size, zones_at, args.min_px, args.min_squash)
    except Exception as error:
        report = {"ok": False, "fails": [], "covers": [], "off_frame": [], "words_checked": 0, "error": str(error)}
    print(json.dumps(report, ensure_ascii=False))
    return 2 if report.get("error") else int(not report["ok"])


if __name__ == "__main__":
    sys.exit(main())
