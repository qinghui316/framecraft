import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { openLocalFilm } from './capture.js';
import { decodePng } from './check.js';
import { encodePngScanlines } from './png.js';
import { OmError } from './project.js';

function compare(left, right, withImage) {
  const { width, height, px: a } = decodePng(left);
  const { width: w, height: h, px: b } = decodePng(right);
  if (width !== w || height !== h) throw new OmError(`captured frames have different sizes: ${width}x${height} and ${w}x${h}`);
  const raw = withImage ? Buffer.alloc((width * 3 + 1) * height) : null;
  let changedPixels = 0, maxDiff = 0;
  for (let y = 0, i = 0; y < height; y++) {
    for (let x = 0, offset = y * (width * 3 + 1) + 1; x < width; x++, i += 4, offset += 3) {
      const r = Math.abs(a[i] - b[i]), g = Math.abs(a[i + 1] - b[i + 1]), bDiff = Math.abs(a[i + 2] - b[i + 2]);
      if (!(r || g || bDiff)) continue;
      changedPixels++;
      maxDiff = Math.max(maxDiff, r, g, bDiff);
      if (raw) {
        raw[offset] = Math.min(255, r * 8);
        raw[offset + 1] = Math.min(255, g * 8);
        raw[offset + 2] = Math.min(255, bDiff * 8);
      }
    }
  }
  return { changedPixels, maxDiff, image: changedPixels && raw ? encodePngScanlines(width, height, raw) : null };
}

export async function frameDiff(a, b, { times, width = 1920, height = 1080, out } = {}) {
  const parts = times?.split(',') || [];
  const seconds = parts.map(Number);
  if (!parts.length || parts.some((value, i) => !value.trim() || !Number.isFinite(seconds[i]) || seconds[i] < 0)) {
    throw new OmError('--times needs comma-separated nonnegative times in seconds');
  }
  const size = [Number(width), Number(height)];
  if (!size.every((n) => Number.isSafeInteger(n) && n > 0)) throw new OmError('--width and --height need positive integers');
  const destination = out == null ? null : resolve(out);
  const left = await openLocalFilm(a, { size });
  let right;
  try {
    right = await openLocalFilm(b, { size });
    const frames = [];
    for (const t of seconds) {
      await left.seek(t);
      const leftPng = await left.shot({ format: 'png' });
      await right.seek(t);
      const rightPng = await right.shot({ format: 'png' });
      const { changedPixels, maxDiff, image } = compare(leftPng, rightPng, !!destination);
      const files = {};
      if (image) {
        mkdirSync(destination, { recursive: true });
        for (const [kind, png] of [['a', leftPng], ['b', rightPng], ['diff', image]]) {
          files[kind] = join(destination, `${t}_${kind}.png`);
          writeFileSync(files[kind], png);
        }
      }
      frames.push({ t, changedPixels, maxDiff, ...(image ? { files } : {}) });
    }
    const differing = frames.filter((frame) => frame.changedPixels > 0).length;
    return { identical: differing === 0, differing, width: size[0], height: size[1], frames };
  } finally {
    await Promise.all([left.close(), right?.close()]);
  }
}

export function frameDiffReport(result) {
  return [
    ...result.frames.map(({ t, maxDiff, changedPixels, files }) =>
      `t=${t}s  max ${maxDiff}  changed px ${changedPixels}${files ? `  ${files.diff}` : ''}`),
    result.identical ? 'identical' : `${result.differing} of ${result.frames.length} times differ`,
  ].join('\n');
}
