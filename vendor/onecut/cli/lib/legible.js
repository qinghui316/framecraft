import { openLocalFilm } from './capture.js';
import { OmError, readJson } from './project.js';

const HZ = 10;

function zoneBoxes(input, width, height) {
  if (input == null) return [];
  let raw = readJson(input, 'zones');
  if (!raw || typeof raw !== 'object') throw new OmError('zones must be an array of rectangles or a {name:[x0,y0,x1,y1]} map');
  let items;
  if (Array.isArray(raw)) {
    if (raw.length === 4 && raw.every(Number.isFinite)) raw = [raw];
    items = raw.map((entry, i) => (
      Array.isArray(entry) ? { name: String(i + 1), box: entry } : { name: entry?.name ?? String(i + 1), box: entry?.box, unit: entry?.unit }
    ));
  } else {
    items = Object.entries(raw).map(([name, entry]) => (
      Array.isArray(entry) ? { name, box: entry } : { name: entry?.name ?? name, box: entry?.box, unit: entry?.unit }
    ));
  }
  return items.map(({ name, box, unit }) => {
    if (!Array.isArray(box) || box.length !== 4 || !box.every(Number.isFinite) || box[0] >= box[2] || box[1] >= box[3]
      || (unit != null && !['px', 'ratio'].includes(unit))) {
      throw new OmError(`invalid zone ${name}: expected [x0,y0,x1,y1] in increasing order (px or 0..1 ratio)`);
    }
    const normalized = box.every((n) => n >= 0 && n <= 1);
    if (unit === 'ratio' && !normalized) throw new OmError(`invalid zone ${name}: ratio values must be between 0 and 1`);
    const relative = unit === 'ratio' || (unit == null && normalized);
    const [x0, y0, x1, y1] = box;
    return {
      name: String(name),
      box: relative ? [x0 * width, y0 * height, x1 * width, y1 * height] : [x0, y0, x1, y1],
    };
  });
}

export async function legible(input, { px = 24, squash = 0.6, size = '1920x1080', zones, allowEmpty = false, gpu = false, cpu = false } = {}) {
  const dimensions = /^([1-9]\d*)x([1-9]\d*)$/i.exec(size);
  if (!dimensions || !dimensions.slice(1).map(Number).every(Number.isSafeInteger)) {
    throw new OmError('--size needs a viewport like 1920x1080');
  }
  const [width, height] = dimensions.slice(1).map(Number);
  const pxMin = Number(px), squashMin = Number(squash);
  if (!Number.isFinite(pxMin) || pxMin < 0) throw new OmError('--px needs a nonnegative number');
  if (!Number.isFinite(squashMin) || squashMin < 0) throw new OmError('--squash needs a nonnegative number');
  const boxes = zoneBoxes(zones, width, height);
  const chromeArgs = cpu
    ? ['--disable-gpu-compositing', '--use-angle=swiftshader']
    : gpu
      ? ['--enable-gpu', '--ignore-gpu-blocklist', '--enable-webgl']
      : [];
  const film = await openLocalFilm(input, { size: [width, height], chromeArgs });
  try {
    const meta = await film.evaluate('({ duration: window.__meta?.dur, hook: typeof window.__legible })');
    if (meta.hook !== 'function') throw new OmError('the page must define window.__legible(t)');
    const duration = Number.isFinite(film.info.duration) && film.info.duration > 0 ? film.info.duration : meta.duration;
    if (!Number.isFinite(duration) || duration <= 0) throw new OmError('the page must declare a positive duration or window.__meta.dur');

    const words = new Map(), failures = new Map(), covers = new Map();
    const samples = Math.ceil(duration * HZ);
    for (let start = 0; start < samples; start += 50) {
      const frames = await film.evaluate(`(async () => {
        const frames = [];
        for (let i = ${start}; i < ${Math.min(start + 50, samples)}; i++) {
          frames.push(await window.__legible(i / ${HZ}));
        }
        return frames;
      })()`, { ms: 60_000 });
      for (const [i, entries] of frames.entries()) {
        const t = (start + i) / HZ;
        if (!Array.isArray(entries)) throw new OmError(`__legible(${t}) must return an array`);
        for (const entry of entries) {
          const { word, px, squash, pts } = entry || {};
          if (typeof word !== 'string' || !word || !Number.isFinite(px) || !Number.isFinite(squash)) {
            throw new OmError(`__legible(${t}) returned a word without a name or finite measurements`);
          }
          if (pts != null && !Array.isArray(pts)) throw new OmError(`__legible(${t}) must return pts as an array of screen points`);
          const inFrame = entry.inFrame !== false;
          const moment = { word, t, px, squash, inFrame };
          const worst = words.get(word);
          if (!worst || px * squash < worst.px * worst.squash) words.set(word, moment);
          const reasons = [];
          if (px < pxMin) reasons.push(`px < ${pxMin}`);
          if (squash < squashMin) reasons.push(`squash < ${squashMin}`);
          if (!inFrame) reasons.push('outside frame');
          if (reasons.length && !failures.has(word)) failures.set(word, { ...moment, reasons });

          const hit = boxes.filter(({ box: [x0, y0, x1, y1] }) => pts?.some((point) => {
            if (!Array.isArray(point)) return false;
            const [x, y] = point;
            return Number.isFinite(x) && Number.isFinite(y) && x >= x0 && x <= x1 && y >= y0 && y <= y1;
          }));
          if (!hit.length) continue;
          if (!covers.has(word)) covers.set(word, { word, from: t, to: null, samples: 0, zones: new Set() });
          const cover = covers.get(word);
          if (cover.to !== t) cover.samples++;
          cover.to = t;
          for (const { name } of hit) cover.zones.add(name);
        }
      }
    }
    const empty = words.size === 0;
    const ok = !failures.size && !covers.size && (!empty || allowEmpty);
    return {
      ok, empty, width, height, duration, hz: HZ, samples, pxMin, squashMin,
      words: [...words.values()], failures: [...failures.values()],
      covers: [...covers.values()].map((cover) => ({ ...cover, zones: [...cover.zones] })),
    };
  } finally {
    await film.close();
  }
}

export function legibleReport(result) {
  const measure = ({ t, px, squash, inFrame }) => `${t.toFixed(1)}s  ${px.toFixed(1)} px  squash ${squash.toFixed(2)}  inFrame ${inFrame}`;
  return [
    ...result.words.map((item) => `${item.word}  worst at ${measure(item)}`),
    ...result.failures.map((item) => `FAIL ${item.word}  at ${measure(item)}  (${item.reasons.join(', ')})`),
    ...result.covers.map((item) => `COVER ${item.word}  ${item.from.toFixed(1)}s–${item.to.toFixed(1)}s  ${item.samples} samples under ${item.zones.join(', ')}`),
    ...(result.empty && !result.ok ? ['FAIL (no words reported by window.__legible(t) — pass --allow-empty if intentional)'] : []),
    `${result.ok ? 'PASS' : 'FAIL'}  ${result.words.length} words · ${result.failures.length} FAIL · ${result.covers.length} COVER · ${result.samples} samples @${result.hz} Hz`,
  ].join('\n');
}
