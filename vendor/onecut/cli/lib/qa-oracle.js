import { openFilm } from './capture.js';
import { OmError, readJson } from './project.js';
import { grayFrames } from './ref-analyze.js';

const round = (n) => +n.toFixed(3);
const SAMPLE_STEP = 1 / 12;
const BOUNDARY_RADIUS = 0.4;

export function cadenceOf(duration, boundaries, source) {
  const points = [0, ...new Set(boundaries.filter((t) => t > 0 && t < duration))].sort((a, b) => a - b);
  const lengths = points.map((t, i) => (points[i + 1] ?? duration) - t);
  const mean = duration / lengths.length;
  const cv = lengths.length < 4 ? null : Math.sqrt(lengths.reduce((sum, length) => sum + (length - mean) ** 2, 0) / lengths.length) / mean;
  return { source, shots: lengths.length, durations: lengths.map(round), cv: cv == null ? null : round(cv), status: cv != null && cv < 0.25 ? 'warn' : 'pass' };
}

function normalizeWindows(input) {
  const windows = readJson(input, 'read windows');
  if (!Array.isArray(windows)) throw new OmError('read windows must be an array of [t0, t1] or {t0, t1, live}');
  return windows.map((window, i) => {
    const { t0, t1, live = [] } = Array.isArray(window) ? { t0: window[0], t1: window[1] } : window || {};
    if (![t0, t1].every(Number.isFinite) || t0 < 0 || t1 <= t0 || !Array.isArray(live)
      || live.some((r) => !Array.isArray(r) || r.length !== 4 || !r.every(Number.isFinite) || r[2] <= 0 || r[3] <= 0)) {
      throw new OmError(`invalid read window ${i + 1}: expected 0 <= t0 < t1 and live rectangles [x,y,w,h]`);
    }
    return { t0, t1, live };
  });
}

export function inspectReadWindows(file, info, input) {
  const { fps, width, height, duration } = info;
  const w = Math.ceil(width / 6), h = Math.ceil(height / 6);
  const columns = Math.ceil(width / 120), rows = Math.ceil(height / 120);
  const perChunk = Math.max(2, Math.floor(16_000_000 / (w * h)));
  const windows = normalizeWindows(input).map(({ t0, t1, live }) => {
    const tiles = new Int32Array(w * h).fill(-1), weights = new Uint32Array(columns * rows);
    for (let i = 0; i < tiles.length; i++) {
      const x = (i % w + 0.5) * width / w, y = (Math.floor(i / w) + 0.5) * height / h;
      if (live.some(([l, t, a, b]) => x >= l && x < l + a && y >= t && y < t + b)) continue;
      const tile = Math.floor(y / 120) * columns + Math.floor(x / 120);
      tiles[i] = tile;
      weights[tile]++;
    }
    const eligible = weights.filter((weight) => weight > 0).length;
    const changes = new Float64Array(weights.length);
    const start = Math.ceil(t0 * fps - 1e-6), end = Math.min(Math.floor(t1 * fps + 1e-6), Math.ceil(duration * fps) - 1);
    const spans = [];
    let peakChangedRatio = 0, run = null, compared = 0;
    for (let offset = start; eligible && offset < end; offset += perChunk - 1) {
      const count = Math.min(perChunk, end - offset + 1);
      const frames = grayFrames(file, { width: w, height: h, from: offset / fps, seconds: (count + 0.1) / fps });
      for (let i = 1; i < Math.min(count, frames.length); i++) {
        changes.fill(0);
        for (let p = 0; p < tiles.length; p++) {
          if (tiles[p] >= 0) changes[tiles[p]] += Math.abs(frames[i][p] - frames[i - 1][p]);
        }
        let changed = 0;
        for (let j = 0; j < changes.length; j++) if (changes[j] > 1.1 * weights[j]) changed++;
        const ratio = changed / eligible;
        compared++;
        peakChangedRatio = Math.max(peakChangedRatio, ratio);
        if (ratio > 0.12) {
          if (!run) run = { start: offset + i - 1, end: offset + i };
          run.end = offset + i;
        } else if (run) {
          spans.push(run);
          run = null;
        }
      }
      if (frames.length < count && run) {
        spans.push(run);
        run = null;
      }
    }
    if (run) spans.push(run);
    const pulses = spans.map(({ start, end }) => ({
      from: round(start / fps), to: round(end / fps), seconds: round((end - start) / fps),
      status: (end - start) / fps > 0.25 ? 'fail' : 'pass',
    }));
    const status = pulses.some((p) => p.status === 'fail') ? 'fail' : compared ? 'pass' : 'skipped';
    return { t0, t1, live, status, peakChangedRatio: round(peakChangedRatio), pulses };
  });
  const status = windows.some((w) => w.status === 'fail') ? 'fail' : windows.some((w) => w.status === 'pass') ? 'pass' : 'skipped';
  return { status, windows };
}

// This function runs in Chrome. The WeakMap distinguishes two elements that reuse an authored id.
function snapshot(t, identities) {
  const width = innerWidth, height = innerHeight;
  const subject = (id, key, box, visible, declaration, content, framed) => {
    const [x, y, w, h] = box;
    const inside = w > 0 && h > 0 && x < width && y < height && x + w > 0 && y + h > 0;
    return { id, key, box, visible: visible && inside, whole: inside && x >= -0.5 && y >= -0.5 && x + w <= width + 0.5 && y + h <= height + 0.5, inside, declaration, content, framed };
  };
  const nodes = new Map();
  for (const node of document.querySelectorAll('[data-om-id], [data-om-inframe]')) {
    if (!identities.has(node)) identities.set(node, identities.next++);
    const key = `dom:${identities.get(node)}`;
    const id = node.getAttribute('data-om-id') || node.id || key;
    const box = node.getBoundingClientRect();
    let shown = node.checkVisibility({ opacityProperty: true, visibilityProperty: true });
    let opacity = 1;
    for (let el = node; shown && el; el = el.parentElement) {
      const style = getComputedStyle(el);
      opacity *= Number(style.opacity);
      shown = opacity >= 0.1;
      if (el === node || (style.overflowX === 'visible' && style.overflowY === 'visible')) continue;
      const clip = el.getBoundingClientRect();
      if (style.overflowX !== 'visible' && (box.right <= clip.left || box.left >= clip.right)) shown = false;
      if (style.overflowY !== 'visible' && (box.bottom <= clip.top || box.top >= clip.bottom)) shown = false;
    }
    const content = [node.textContent.trim().slice(0, 160), node.currentSrc, node.childElementCount].join('|');
    const framed = node.hasAttribute('data-om-id') && !node.hasAttribute('data-composition-id');
    nodes.set(key, subject(id, key, [box.x, box.y, box.width, box.height], shown, node.getAttribute('data-om-inframe'), content, framed));
  }
  const addRegion = (id, entry) => {
    let box = entry?.box ?? entry;
    if (typeof box === 'function') box = box(t);
    if (box && !Array.isArray(box)) box = [box.x, box.y, box.w ?? box.width, box.h ?? box.height];
    if (box?.length === 4 && box.every(Number.isFinite)) {
      const key = `region:${id}`;
      nodes.set(key, subject(String(id), key, box, true, null, '', true));
    }
  };
  for (const id of window.__om?.regions?.() || []) addRegion(id, window.__om.boxOf(id, t));
  const regions = typeof window.__omRegions === 'function' ? window.__omRegions(t) : window.__omRegions;
  if (regions instanceof Map) for (const [id, entry] of regions) addRegion(id, entry);
  else if (Array.isArray(regions)) for (const entry of regions) { if (entry?.id != null) addRegion(entry.id, entry); }
  else for (const [id, entry] of Object.entries(regions || {})) addRegion(id, entry);
  return [...nodes.values()];
}

function sampleTimes(from, to) {
  if (from === to) return [from];
  const count = Math.max(1, Math.ceil((to - from) / SAMPLE_STEP));
  return [from, ...Array.from({ length: count - 1 }, (_, i) => from + (to - from) * (i + 1) / count), to];
}

function inspectFraming(frames, width, height, duration) {
  const diagonal = Math.hypot(width, height);
  const clipped = ([x, y, w, h]) => [Math.min(width, x + w) - Math.max(0, x), Math.min(height, y + h) - Math.max(0, y)];
  const backdrops = new Set();
  for (const [key, subject] of frames[0]) {
    if (!subject.framed) continue;
    if (frames.every((frame) => {
      const s = frame.get(key);
      if (!s?.visible) return false;
      const [w, h] = clipped(s.box);
      return w >= width * 0.92 && h >= height * 0.92;
    })) backdrops.add(key);
  }
  // Use the largest visible subject in each frame so a change of focus can change the framing.
  const primary = frames.flatMap((frame) => {
    let box = null, largest = 0;
    for (const s of frame.values()) {
      if (!s.framed || !s.visible || backdrops.has(s.key)) continue;
      const [w, h] = clipped(s.box);
      if (w * h > largest) { largest = w * h; box = s.box; }
    }
    return box ? [box] : [];
  });
  if (!primary.length) return { samples: frames.length, areaRatio: null, centerTravel: null, staticDominance: null, staticBoxTrap: false };
  const areas = primary.map(([, , w, h]) => w * h);
  const areaRatio = Math.max(...areas) / Math.min(...areas);
  let centerTravel = 0, staticDominance = 0;
  for (const [x, y, w, h] of primary) {
    let same = 0;
    for (const [u, v, a, b] of primary) {
      const shift = Math.hypot(u + a / 2 - x - w / 2, v + b / 2 - y - h / 2) / diagonal;
      centerTravel = Math.max(centerTravel, shift);
      if (Math.abs(a / w - 1) < 0.08 && Math.abs(b / h - 1) < 0.08 && shift < 0.06) same++;
    }
    staticDominance = Math.max(staticDominance, same / frames.length);
  }
  const staticBoxTrap = duration >= 6 && areaRatio < 1.35 && centerTravel < 0.12 && staticDominance >= 0.75;
  return { samples: frames.length, areaRatio: round(areaRatio), centerTravel: round(centerTravel), staticDominance: round(staticDominance), staticBoxTrap };
}

function transition(samples, seam, width, height) {
  const extent = Math.min(width, height);
  const moved = (a, b) => Math.hypot(...a.box.map((n, i) => n - b.box[i]));
  const anchors = [], carrying = [];
  for (const [key, subject] of samples[seam]) {
    // A subject that only overlaps the seam cannot carry the handoff.
    if (!samples.every((frame) => frame.get(key)?.visible)) continue;
    const series = samples.map((frame) => frame.get(key));
    const steps = series.slice(1).map((s, i) => moved(series[i], s));
    const peak = Math.max(...steps), travel = steps.reduce((sum, step) => sum + step, 0);
    if (travel >= Math.max(3, extent * 0.012) && peak <= Math.max(4, travel * 0.55)) carrying.push(subject.id);
    else if (travel < Math.max(3, extent * 0.012) && subject.box[2] * subject.box[3] >= width * height * 0.08) {
      const [x, y, w, h] = subject.box;
      const inside = (s) => s.key !== key && s.visible && s.box[0] + s.box[2] / 2 >= x && s.box[0] + s.box[2] / 2 <= x + w
        && s.box[1] + s.box[3] / 2 >= y && s.box[1] + s.box[3] / 2 <= y + h;
      const changes = (frame) => [...frame.values()].filter(inside).map((s) => s.key + s.content).sort().join('\n');
      if (series[0].content !== series.at(-1).content || changes(samples[0]) !== changes(samples.at(-1))) anchors.push(subject.id);
    }
  }
  if (carrying.length) return { kind: 'carried', subjects: carrying };
  if (anchors.length) return { kind: 'anchored', subjects: anchors };
  return { kind: 'bare', subjects: [] };
}

function inframeDeclaration(subject, duration) {
  const parts = subject.declaration.split(',').map((part) => part.trim());
  const [from, to] = parts.slice(0, 2).map(Number);
  if (parts.length < 2 || parts.length > 3 || !parts[0] || !parts[1] || ![from, to].every(Number.isFinite)
    || from < 0 || to <= from || (parts.length === 3 && parts[2] !== 'whole')) {
    throw new OmError(`${subject.id}: expected data-om-inframe="t0,t1" or "t0,t1,whole"`);
  }
  return { from, to: Math.min(to, duration), whole: parts[2] === 'whole' };
}

export async function projectOracle(project, r, { route, continuity, declaredWindows = true } = {}) {
  let film;
  try { film = await openFilm(project.index, { video: 'seek' }); }
  catch (e) {
    if (continuity || route === 'continuous') throw e;
    return { scenes: [], windows: null, continuity: null, warning: e.message };
  }
  try {
    const { width, height, duration } = film.info;
    const scenes = Object.entries(film.info.labels || {}).filter(([label, t]) => label.startsWith('scene:') && Number.isFinite(t))
      .sort((a, b) => a[1] - b[1]);
    const windows = declaredWindows ? await film.evaluate(`document.querySelector('[data-composition-id][data-read-windows]')?.getAttribute('data-read-windows')
      ?? document.documentElement.getAttribute('data-read-windows')`) : null;
    const checkContinuity = scenes.length && continuity !== false && (route !== 'montage' || continuity);
    const checkFraming = route === 'continuous' || r.duration >= 6;
    if (!checkContinuity && !checkFraming) return { scenes, windows, continuity: null };

    const last = Math.max(0, Math.min(duration - 1 / r.fps, (r.frames - 1) / r.fps));
    const unique = checkContinuity ? scenes.filter(([, t], i) => t > 0 && t < last && t !== scenes[i - 1]?.[1]) : [];
    const mosaic = r.cuts.flatMap((cut, i) => r.cuts[i + 2] - cut <= 1.5 ? [[cut, r.cuts[i + 2]]] : []);
    const boundaries = unique.map(([label, at]) => {
      if (at >= last - BOUNDARY_RADIUS || /^(?:scene:)(?:end|outro|closing|end[-_ ]?card)(?:$|[-_: ])/i.test(label)) return { label, at, kind: 'skipped', reason: 'ending' };
      if (mosaic.some(([a, b]) => at >= a - 1 / r.fps && at <= b + 1 / r.fps)) return { label, at, kind: 'skipped', reason: 'cut burst' };
      return { label, at, times: [...sampleTimes(Math.max(0, at - BOUNDARY_RADIUS), at), ...sampleTimes(at, Math.min(last, at + BOUNDARY_RADIUS)).slice(1)] };
    });
    const samplers = new Map();
    await film.evaluate(`window.__omQaSnapshot = (() => {
      const identities = new WeakMap(); identities.next = 0;
      return (t) => (${snapshot.toString()})(t, identities);
    })()`);
    const take = async (t) => {
      await film.seek(t);
      const values = await film.evaluate(`window.__omQaSnapshot(${t})`);
      return new Map(values.map((s) => [s.key, s]));
    };
    const initial = await take(0);
    const declarations = new Map(checkContinuity ? [...initial.values()].filter((s) => s.declaration != null).map((s) => [s.key, { id: s.id, ...inframeDeclaration(s, last) }]) : []);
    const lastFrame = Math.floor(last * r.fps + 1e-6);
    const framingCount = Math.min(16, lastFrame + 1);
    const framingTimes = checkFraming ? Array.from({ length: framingCount }, (_, i) =>
      Math.round(i * lastFrame / Math.max(1, framingCount - 1)) / r.fps) : [];
    const times = new Set([...framingTimes, ...boundaries.flatMap((b) => b.times || [])]);
    for (const d of declarations.values()) if (d.from <= d.to) for (const t of sampleTimes(d.from, d.to)) times.add(t);
    const violations = new Map();
    for (const t of [...times].sort((a, b) => a - b)) {
      const frame = t === 0 ? initial : await take(t);
      samplers.set(t, frame);
      if (!checkContinuity) continue;
      for (const s of frame.values()) {
        if (s.declaration != null && !declarations.has(s.key)) declarations.set(s.key, { id: s.id, ...inframeDeclaration(s, last) });
      }
      for (const [key, { id, from, to, whole }] of declarations) {
        if (t < from - 1e-6 || t > to + 1e-6 || violations.has(key)) continue;
        const s = frame.get(key);
        if (!s?.visible || (whole && !s.whole)) violations.set(key, { id, at: round(t), reason: s?.visible ? 'partly outside' : 'not visible in frame' });
      }
    }
    const framingVariety = checkFraming ? inspectFraming(framingTimes.map((t) => samplers.get(t)), width, height, r.duration) : null;
    if (!checkContinuity) return { scenes, windows, continuity: null, framingVariety };
    const results = boundaries.map(({ times, ...b }) => times ? { ...b, ...transition(times.map((t) => samplers.get(t)), times.indexOf(b.at), width, height) } : b);
    const carried = results.filter((b) => b.kind === 'carried').length;
    const anchored = results.filter((b) => b.kind === 'anchored').length;
    const bare = results.filter((b) => b.kind === 'bare').length;
    const considered = carried + anchored + bare;
    const score = considered ? (carried + 0.5 * anchored) / considered : null;
    const status = violations.size || (score != null && score < 0.5) ? 'fail' : score != null && score < 0.7 ? 'warn' : considered || declarations.size ? 'pass' : 'skipped';
    return { scenes, windows, framingVariety, continuity: { status, carried, anchored, bare, considered, carryScore: score == null ? null : round(score), boundaries: results, inframe: [...violations.values()] } };
  } finally { await film.close(); }
}
