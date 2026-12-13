import { decodePng } from './check.js';
import { encodePngScanlines } from './png.js';

const SRGB = Float64Array.from({ length: 256 }, (_, i) => {
  const v = i / 255;
  return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
});
const LINEAR_STEPS = 65535;
const LINEAR = Uint8Array.from({ length: LINEAR_STEPS + 1 }, (_, i) => {
  const v = i / LINEAR_STEPS;
  return Math.round(255 * (v <= 0.0031308 ? 12.92 * v : 1.055 * v ** (1 / 2.4) - 0.055));
});

function mixPng(shots, width, height, transparent) {
  if (shots.length === 1 || shots.every((s) => s.equals(shots[0]))) return shots[0];
  const channels = transparent ? 4 : 3;
  const sum = new Float32Array(width * height * channels);
  for (const shot of shots) {
    const { px } = decodePng(shot);
    for (let i = 0, j = 0; i < px.length; i += 4, j += channels) {
      const alpha = transparent ? px[i + 3] / 255 : 1;
      sum[j] += SRGB[px[i]] * alpha;
      sum[j + 1] += SRGB[px[i + 1]] * alpha;
      sum[j + 2] += SRGB[px[i + 2]] * alpha;
      if (transparent) sum[j + 3] += alpha;
    }
  }
  const stride = width * channels;
  const raw = Buffer.allocUnsafe((stride + 1) * height);
  const row = Buffer.alloc(stride);
  for (let y = 0, j = 0; y < height; y++) {
    const start = y * (stride + 1);
    raw[start] = 1; // PNG Sub filter keeps screenshots small without an extra compression pass.
    for (let i = 0; i < stride; i += channels, j += channels) {
      const alphaSum = transparent ? sum[j + 3] : shots.length;
      const factor = alphaSum ? LINEAR_STEPS / alphaSum : 0;
      for (let k = 0; k < 3; k++) row[i + k] = LINEAR[Math.min(LINEAR_STEPS, Math.round(sum[j + k] * factor))];
      if (transparent) row[i + 3] = Math.round(255 * alphaSum / shots.length);
    }
    for (let i = 0; i < stride; i++) raw[start + 1 + i] = row[i] - (i < channels ? 0 : row[i - channels]);
  }
  return encodePngScanlines(width, height, raw, transparent);
}

function change(a, b, step = 1) {
  let sum = 0, changed = 0, count = 0;
  for (let i = 0; i < a.length; i += 4 * step) {
    const rgb = (54 * Math.abs(a[i] - b[i]) + 183 * Math.abs(a[i + 1] - b[i + 1]) + 19 * Math.abs(a[i + 2] - b[i + 2])) / 256;
    const delta = Math.max(rgb, Math.abs(a[i + 3] - b[i + 3]));
    sum += delta;
    if (delta >= 8) changed++;
    count++;
  }
  return { mean: sum / count, area: changed / count };
}

export function shutterTimes(main, duration, span, count) {
  if (count === 1) return [main];
  const first = Math.max(0, main - span / 2);
  // With two samples, make the second the main frame so the cut always has an unambiguous side.
  const last = count === 2 && main > first ? main : Math.min(duration, main + span / 2);
  if (main === first || main === last) return [first,
    ...Array.from({ length: count - 2 }, (_, i) => first + (last - first) * (i + 1) / (count - 1)),
    last];
  const left = Math.floor((count - 1) / 2), right = count - 1 - left;
  return [
    ...Array.from({ length: left }, (_, i) => first + (main - first) * i / left),
    main,
    ...Array.from({ length: right }, (_, i) => main + (last - main) * (i + 1) / right),
  ];
}

export async function captureShutter(main, { timesFor, count, cap, capture, restore, motion, transparent }) {
  if (count === 2 && cap > 2) count = 3;
  const base = timesFor(count);
  const first = await capture(base[0]), last = await capture(base.at(-1));
  const unchanged = () => ({ png: first, shots: base.map(() => first), captured: 2, still: true, cut: false });
  if (first.equals(last)) return unchanged();
  const start = decodePng(first), end = decodePng(last);
  const { mean, area } = change(start.px, end.px);
  const displacement = cap > count ? await motion(base[0], base.at(-1)) : null;
  if (displacement != null && (typeof displacement !== 'number' || !Number.isFinite(displacement) || displacement < 0)) {
    throw new Error(`__omMotion(${base[0].toFixed(3)}, ${base.at(-1).toFixed(3)}) returned invalid displacement: ${String(displacement)}`);
  }
  if (mean <= 0.2 && !(displacement > 0)) return unchanged();
  const inferred = Math.ceil(2 + 18 * Math.sqrt(area) * Math.min(1, mean / 16));
  const adaptiveCount = Number.isFinite(displacement) ? 1 + Math.ceil(displacement / 6) : inferred;
  const samples = Math.min(cap, Math.max(count, adaptiveCount));
  const times = samples === count ? base : timesFor(samples);
  const shots = [first], jumps = [];
  let previous = start.px;
  for (let k = 1; k < times.length; k++) {
    const tail = k === times.length - 1;
    const shot = tail ? last : await capture(times[k]);
    const pixels = tail ? end.px : decodePng(shot).px;
    jumps.push(change(previous, pixels, 4).mean);
    previous = pixels;
    shots.push(shot);
  }
  if (samples > 2) await restore(times.at(-1));
  const total = jumps.reduce((sum, jump) => sum + jump, 0);
  const center = times.indexOf(main);
  let left = 0, right = shots.length;
  for (const [i, jump] of jumps.entries()) {
    const others = (total - jump) / (jumps.length - 1 || 1);
    if (jump < 12 || jump < 3 * others) continue;
    if (i < center) left = i + 1;
    else { right = i + 1; break; }
  }
  return { png: mixPng(shots.slice(left, right), start.width, start.height, transparent), shots, captured: shots.length, still: false, cut: left > 0 || right < shots.length };
}
