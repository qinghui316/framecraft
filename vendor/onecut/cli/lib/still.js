// om still — a frame (or labeled contact sheet) of any HTML page as PNG.
// With --at, seeks the page's timeline to each time. When multiple times are given and
// --out ends with .png, composites a crisp aspect-preserving contact sheet with timestamps.
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';
import { capture } from './capture.js';
import { OmError } from './project.js';
import { runPython } from './python.js';

const SHEET_SCRIPT = `import json, math, sys
from pathlib import Path
from PIL import Image, ImageDraw

spec = json.loads(sys.argv[1])
items = spec["items"]
cols = max(1, int(spec["cols"]))
rows = math.ceil(len(items) / cols)
tile_w = int(spec["tileW"])
tile_h = int(spec["tileH"])
pad = 10
sheet = Image.new("RGB", (cols * tile_w + (cols + 1) * pad, rows * tile_h + (rows + 1) * pad), (18, 20, 24))
draw = ImageDraw.Draw(sheet)
for idx, item in enumerate(items):
    im = Image.open(item["file"]).convert("RGB").resize((tile_w, tile_h), Image.Resampling.LANCZOS)
    x = pad + (idx % cols) * (tile_w + pad)
    y = pad + (idx // cols) * (tile_h + pad)
    sheet.paste(im, (x, y))
    label = item["label"]
    bw = max(84, 14 + len(label) * 7)
    draw.rectangle([x + 8, y + 8, x + 8 + bw, y + 30], fill=(15, 23, 42))
    draw.text((x + 15, y + 13), label, fill=(248, 250, 252))
out = Path(spec["out"])
out.parent.mkdir(parents=True, exist_ok=True)
sheet.save(out)
`;

export async function still(input, { at = null, out = null, cols = null, query = '', width = null, height = null, gpu = false } = {}) {
  const raw = String(input || '.');
  const qIdx = raw.indexOf('?');
  const pathPart = qIdx < 0 ? raw : raw.slice(0, qIdx);
  const inlineQuery = qIdx < 0 ? '' : raw.slice(qIdx);
  const mergedQuery = query ? (query.startsWith('?') ? query : `?${query}`) : inlineQuery;

  let file = resolve(pathPart || '.');
  if (existsSync(file) && statSync(file).isDirectory()) file = join(file, 'index.html');
  if (!existsSync(file)) throw new OmError(`no such page: ${file}`);
  const html = readFileSync(file, 'utf8');
  const root = /data-composition-id[^>]*>/i.exec(html)?.[0] || '';
  const w = Number(width || /data-width\s*=\s*["']?(\d+)/i.exec(root)?.[1] || /data-width\s*=\s*["']?(\d+)/i.exec(html)?.[1] || 1920);
  const h = Number(height || /data-height\s*=\s*["']?(\d+)/i.exec(root)?.[1] || /data-height\s*=\s*["']?(\d+)/i.exec(html)?.[1] || 1080);
  const times = at == null || at === true ? [null] : String(at).split(',').map(Number);
  if (times.some((t) => t != null && !Number.isFinite(t))) throw new OmError('--at expects comma-separated numbers in seconds');
  const name = basename(file).replace(/\.html?$/i, '');
  const chromeArgs = gpu ? ['--enable-gpu', '--ignore-gpu-blocklist', '--enable-webgl'] : [];

  let shots;
  try {
    ({ shots } = await capture(file, { times, size: [w, h], query: mergedQuery, chromeArgs, lenient: true }));
  } catch (e) {
    throw e instanceof OmError ? e : new OmError(`screenshot failed: ${e.message}`);
  }

  // Multiple timestamps + explicit .png path -> labeled aspect-preserving contact sheet
  if (shots.length > 1 && out && /\.png$/i.test(out)) {
    const target = resolve(out);
    const colCount = Number(cols) > 0 ? Math.min(shots.length, Math.round(Number(cols))) : Math.min(3, shots.length);
    const tileW = Math.min(640, Math.max(320, Math.round(1920 / colCount)));
    const tileH = Math.max(180, Math.round(tileW * h / w));
    const scratch = mkdtempSync(join(tmpdir(), 'om-still-sheet-'));
    try {
      const items = shots.map(({ t, png }, idx) => {
        const tmpFile = join(scratch, `tile-${idx}.png`);
        writeFileSync(tmpFile, png);
        return { file: tmpFile, label: t == null ? `#${idx + 1}` : `${t.toFixed(2)}s` };
      });
      await runPython('still sheet', 'PIL', 'Pillow', '-c', [
        SHEET_SCRIPT,
        JSON.stringify({ items, cols: colCount, tileW, tileH, out: target }),
      ]);
      return `still    ${target}  (${shots.length} frames in ${colCount}-col sheet from ${w}×${h})`;
    } finally {
      rmSync(scratch, { recursive: true, force: true });
    }
  }

  const outs = shots.map(({ t, png }) => {
    const target = resolve(out && times.length === 1 ? out : join(out || dirname(file), `${name}${t == null ? '' : `-${t.toFixed(2)}s`}.png`));
    mkdirSync(dirname(target), { recursive: true });
    writeFileSync(target, png);
    return target;
  });
  return `still    ${outs.join('\n         ')}\n         ${w}×${h} — open them and look before showing anyone`;
}
