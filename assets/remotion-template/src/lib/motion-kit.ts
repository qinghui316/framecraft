/* SPDX-License-Identifier: MIT
 * Ported from Table-VideoSOP production-core/timing.cjs and motion-kit.cjs (MIT).
 * Copyright (c) 2026 一只桌子
 * Copyright (c) 2026 table-video contributors
 *
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 *
 * The above copyright notice and this permission notice shall be included in all
 * copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 * SOFTWARE.
 */

/** All times and durations are in seconds, independent of render frame rate. */
export type Easing = (progress: number) => number;
export const clamp01 = (x: number) => Math.max(0, Math.min(1, x));
export const window01 = (t: number, start: number, end: number) =>
  end === start ? Number(t >= start) : clamp01((t - start) / (end - start));

export function cubicBezier(x1: number, y1: number, x2: number, y2: number): Easing {
  if (![x1, y1, x2, y2].every(Number.isFinite)) throw new TypeError('Bezier controls must be finite');
  if (x1 < 0 || x1 > 1 || x2 < 0 || x2 > 1) throw new RangeError('Bezier time controls must be in [0, 1]');
  const value = (u: number, a: number, b: number) =>
    3 * (1 - u) ** 2 * u * a + 3 * (1 - u) * u ** 2 * b + u ** 3;
  return progress => {
    if (!Number.isFinite(progress)) throw new TypeError('Progress must be finite');
    const p = clamp01(progress);
    if (p === 0 || p === 1) return p;
    let low = 0;
    let high = 1;
    for (let i = 0; i < 48; i++) {
      const mid = (low + high) / 2;
      if (value(mid, x1, x2) < p) low = mid;
      else high = mid;
    }
    return value((low + high) / 2, y1, y2);
  };
}

export const ease = {
  camera: cubicBezier(0.3, 0, 0.25, 1),
  push: cubicBezier(0.35, 0.1, 0.25, 1),
  reveal: cubicBezier(0.16, 1, 0.3, 1),
  travel: cubicBezier(0.22, 0.72, 0.22, 1),
  process: (p: number) => p < 0.5 ? 4 * p ** 3 : 1 - (-2 * p + 2) ** 3 / 2,
  leave: cubicBezier(0.5, 0, 0.75, 0.4),
  fall: (p: number) => p * p,
  // Normalized endpoints match the OneCut MIT motion curves (see craft-gallery/LICENSE-MIT.txt).
  expoOut: (p: number) => (1024 - 2 ** (10 * (1 - clamp01(p)))) / 1023,
  expoInOut: (p: number) => p < 0.5
    ? (2 ** (10 * clamp01(2 * p)) - 1) / 2046
    : 0.5 + (1024 - 2 ** (10 * (1 - clamp01(2 * p - 1)))) / 2046,
  circOut: (p: number) => Math.sqrt(1 - (1 - clamp01(p)) ** 2),
  backOut: (p: number) => 1 + (clamp01(p) - 1) ** 2 * (2.70158 * clamp01(p) - 1),
} as const;

export const LAG = {near: 3 / 60, mid: 5 / 60, far: 7 / 60} as const;
export const seg = (t: number, start: number, end: number, easing: Easing = ease.process) =>
  easing(window01(t, start, end));
export const cameraTiming = (start: number, end: number, easing: Easing = ease.camera) =>
  (t: number) => seg(t, start, end, easing);

export function bump(t: number, start: number, duration: number): number {
  const p = (t - start) / duration;
  return p > 0 && p < 1 ? Math.sin(p * Math.PI) : 0;
}

export interface DampedStepOptions {zeta?: number; omega?: number}

/** Underdamped unit step. zeta is the damping ratio in [0, 1). */
export function dampedStep(dt: number, {zeta = 0.55, omega = 9.5}: DampedStepOptions = {}): number {
  if (dt <= 0) return 0;
  const frequency = omega * Math.sqrt(1 - zeta * zeta);
  return 1 - Math.exp(-zeta * omega * dt) *
    (Math.cos(frequency * dt) + zeta * omega / frequency * Math.sin(frequency * dt));
}

export interface OscillationOptions {hz?: number; decay?: number; span?: number}

export function sway(dt: number, {hz = 1.4, decay = 3.2, span = 1.4}: OscillationOptions = {}): number {
  return dt > 0 && dt < span ? Math.sin(dt * 2 * Math.PI * hz) * Math.exp(-dt * decay) : 0;
}

export interface PressOptions {rise?: number; tau?: number; span?: number}

export function press(dt: number, {rise = 0.05, tau = 0.11, span = 0.5}: PressOptions = {}): number {
  return dt > 0 && dt < span
    ? Math.sin(Math.min(1, dt / rise) * Math.PI / 2) * Math.exp(-dt / tau)
    : 0;
}

export function shake(dt: number, {hz = 9, decay = 11, span = 0.34}: OscillationOptions = {}): number {
  return sway(dt, {hz, decay, span});
}

export interface MotionEvent {t: number}
export interface RespondOptions {lag?: number}

export function respond<Event extends MotionEvent>(
  t: number, events: readonly Event[], reaction: (dt: number, event: Event) => number,
  {lag = LAG.near}: RespondOptions = {},
): number {
  let sum = 0;
  for (const event of events) {
    const dt = t - (event.t + lag);
    if (dt > 0) sum += reaction(dt, event);
  }
  return sum;
}

export interface EnvelopeOptions {
  anticipation?: number;
  release?: number;
  squash?: number;
  stretch?: number;
  settle?: number;
}

/** Positive values compress, negative values stretch. */
export function actionEnvelope(t: number, start: number, {
  anticipation = 0.14, release = 0.16, squash = 0.07, stretch = 0.05, settle = 0.02,
}: EnvelopeOptions = {}): number {
  const preparation = seg(t, start - anticipation, start) * (1 - seg(t, start, start + 0.06));
  return squash * preparation - stretch * bump(t, start, release) + settle * bump(t, start + release, release);
}

export interface DropState {y: number; squash: number; contact: boolean; follower: number}

/** Keep contact on the event beat. Give the fall at least 0.3s where possible. */
export function drop(t: number, t0: number, t1: number, height: number): DropState {
  if (t < t0) return {y: -height, squash: 0, contact: false, follower: 0};
  if (t < t1) {
    const distance = ease.fall(window01(t, t0, t1));
    return {y: -height * (1 - distance), squash: -0.05 * distance, contact: false, follower: 0};
  }
  const dt = t - t1;
  let squash = 0;
  if (dt < 0.05) squash = 0.09 * (dt / 0.05);
  else if (dt < 0.15) squash = 0.09 - 0.115 * ((dt - 0.05) / 0.1);
  else if (dt < 0.32) squash = -0.025 * (1 - (dt - 0.15) / 0.17);
  const lag = t - (t1 + LAG.near);
  const follower = lag > 0 && lag < 0.34 ? Math.sin(Math.PI * lag / 0.17) * Math.exp(-lag / 0.16) : 0;
  return {y: 0, squash, contact: true, follower};
}

export interface Beat<Id = string> {id: Id; at: number; dur: number}
export interface TimeSpan {start: number; end: number}
export interface MotionWindow<Id = string> extends TimeSpan {id: Id}
export interface MotionGap extends TimeSpan {duration: number}
export interface GapOptions {minGap?: number; from?: number | null; to?: number | null}
export interface ChainOptions {overlap?: number; lead?: number; minGap?: number}
export interface ChainResult<Id = string> {windows: MotionWindow<Id>[]; gaps: MotionGap[]}

export function findGaps(
  windows: readonly TimeSpan[], {minGap = 0.5, from = null, to = null}: GapOptions = {},
): MotionGap[] {
  const sorted = [...windows].sort((a, b) => a.start - b.start);
  let cursor = from ?? sorted[0]?.start ?? 0;
  const gaps: MotionGap[] = [];
  for (const window of sorted) {
    const end = Math.min(window.start, to ?? Infinity);
    if (end > cursor + minGap) gaps.push({start: cursor, end, duration: end - cursor});
    cursor = Math.max(cursor, window.end);
    if (to !== null && cursor >= to) break;
  }
  if (to !== null && to > cursor + minGap) gaps.push({start: cursor, end: to, duration: to - cursor});
  return gaps;
}

/** Start preparation before each spoken beat and blend nearby action tails. */
export function chain<Id>(
  beats: readonly Beat<Id>[], {overlap = 0.12, lead = 0.1, minGap = 0.5}: ChainOptions = {},
): ChainResult<Id> {
  const windows: MotionWindow<Id>[] = [];
  for (const beat of [...beats].sort((a, b) => a.at - b.at)) {
    const start = beat.at - lead;
    const previous = windows.at(-1);
    if (previous && start > previous.end - overlap && start < previous.end + minGap) {
      previous.end = start + overlap;
    }
    windows.push({id: beat.id, start, end: start + beat.dur});
  }
  return {windows, gaps: findGaps(windows, {minGap})};
}

// Geometry and contact patterns adapted from OneCut (MIT, see craft-gallery/LICENSE-MIT.txt).
export interface Point {x: number; y: number}
export interface Viewport {w: number; h: number}
export interface MotionBox extends Point, Viewport {r?: number}
export type MotionMatrix = [number, number, number, number, number, number];

const finiteOr = (value: number | undefined, fallback: number): number =>
  value !== undefined && Number.isFinite(value) ? value : fallback;
const lerp = (a: number, b: number, k: number) => a === b ? a : a * (1 - k) + b * k;
const smoother: Easing = k => k ** 3 * (10 + k * (6 * k - 15));
const affine = (scale: number, tx: number, ty: number): MotionMatrix => [scale, 0, 0, scale, tx, ty];

// Geometry keeps exact endpoints, even when the supplied easing overshoots or
// returns non-finite values. A collapsed or reversed interval is a cut at t0.
function progress(t: number, t0: number, t1: number, easing: Easing): number {
  const p = window01(finiteOr(t, t0), t0, Math.max(t0, t1));
  return p > 0 && p < 1 ? clamp01(finiteOr(easing(p), p)) : p;
}

export function morphRect(t: number, t0: number, t1: number, from: MotionBox, to: MotionBox, easing = ease.expoOut) {
  const k = progress(t, t0, t1, easing);
  const x = lerp(finiteOr(from.x, 0), finiteOr(to.x, 0), k);
  const y = lerp(finiteOr(from.y, 0), finiteOr(to.y, 0), k);
  const w = Math.max(0, lerp(finiteOr(from.w, 0), finiteOr(to.w, 0), k));
  const h = Math.max(0, lerp(finiteOr(from.h, 0), finiteOr(to.h, 0), k));
  const r = Math.min(w / 2, h / 2, Math.max(0, lerp(finiteOr(from.r, 0), finiteOr(to.r, 0), k)));
  return {x, y, w, h, r, cx: x + w / 2, cy: y + h / 2, k};
}

/** maxR is the caller's target radius, typically the distance to the farthest viewport corner. */
export function iris(t: number, t0: number, t1: number, cx: number, cy: number, maxR: number, easing = ease.expoOut) {
  const k = progress(t, t0, t1, easing);
  const radius = finiteOr(maxR, 0);
  const valid = Number.isFinite(cx) && Number.isFinite(cy) && radius >= 0 && Number.isFinite(maxR);
  return {r: valid ? radius * k : 0, covered: valid && k === 1, k};
}

/** Cover the viewport with the target box. The matrix assumes transform-origin: 0 0. */
export function zoomThrough(t: number, t0: number, t1: number, targetBox: MotionBox, viewport: Viewport, easing = ease.expoInOut) {
  const k = progress(t, t0, t1, easing);
  const {x, y, w, h} = targetBox;
  const fit = Math.max(viewport.w / w, viewport.h / h);
  if (k === 0 || ![x, y, w, h, viewport.w, viewport.h, fit].every(Number.isFinite) ||
      Math.min(w, h, viewport.w, viewport.h, fit) <= 0) {
    return {scale: 1, tx: 0, ty: 0, matrix: affine(1, 0, 0), k};
  }
  const scale = fit ** k;
  const cx = x + w / 2, cy = y + h / 2;
  const tx = lerp(cx, viewport.w / 2, k) - scale * cx;
  const ty = lerp(cy, viewport.h / 2, k) - scale * cy;
  return {scale, tx, ty, matrix: affine(scale, tx, ty), k};
}

export function hop(t: number, t0: number, t1: number, from: Point, to: Point, height: number, easing = smoother) {
  const k = progress(t, t0, t1, easing);
  const lift = k > 0 && k < 1 ? Math.max(0, finiteOr(height, 0)) * Math.sin(Math.PI * k) : 0;
  return {k, x: lerp(from.x, to.x, k), y: lerp(from.y, to.y, k) - lift};
}

export interface WordRiseOptions extends DampedStepOptions {
  dist?: number;
  s0?: number;
  ds?: number;
  fade?: number;
  settle?: number;
}

export function wordRise(t: number, t0: number, {
  zeta = 0.6, omega = 22, dist = 26, s0 = 0.94, ds = 0.06, fade = 1.5, settle = 0.65,
}: WordRiseOptions = {}) {
  const dt = t - t0;
  const k = dt <= 0 ? 0 : dt >= settle ? 1 : dampedStep(dt, {
    zeta: Math.min(0.999, clamp01(finiteOr(zeta, 0.6))), omega: Math.max(0, finiteOr(omega, 22)),
  });
  return {op: clamp01(fade * k), y: dist * (1 - k), scale: Math.max(0, s0 + ds * k)};
}

export interface HeatTypeOptions {cps?: number; cool?: number}
const graphemes = new Intl.Segmenter(undefined, {granularity: 'grapheme'});

/** Split the visible text into an ink prefix and a still-hot suffix. */
export function heatType(t: number, t0: number, text: string, {cps = 22, cool = 0.45}: HeatTypeOptions = {}) {
  const rate = Math.max(0, finiteOr(cps, 22));
  const coolingTime = Math.max(0, finiteOr(cool, 0.45));
  let visibleCount = 0, coolText = '', hotText = '', done = true;
  for (const {segment} of graphemes.segment(text)) {
    const revealAt = t0 + (visibleCount + 1) / rate;
    if (!(rate > 0 && t >= revealAt)) {
      done = false;
      break;
    }
    visibleCount++;
    if (t >= revealAt + coolingTime) coolText += segment;
    else hotText += segment;
  }
  return {visibleCount, text: coolText + hotText, coolText, hotText, done};
}

export interface ImpactSplitOptions {
  width?: number;
  spread?: number;
  bounce?: number;
  rot?: number;
  falloff?: number;
  open?: readonly [number, number];
  close?: readonly [number, number];
  decay?: number;
  omega?: number;
  curve?: Easing;
}

export function impactSplit(t: number, tHit: number, x: number, cx: number, {
  width = 600, spread = 65, bounce = 65, rot = 0.18, falloff = 3,
  open = [-0.01, 0.48], close = [0.63, 0.98], decay = 7, omega = 22, curve = smoother,
}: ImpactSplitOptions = {}) {
  const dt = finiteOr(t - tHit, 0);
  const offset = width > 0 ? finiteOr((x - cx) / width, 0) : 0;
  const separation = progress(dt, ...open, curve) * (1 - progress(dt, ...close, curve));
  const wave = dt > 0 ? Math.sin(omega * dt) * Math.exp(-Math.max(0, decay) * dt) : 0;
  return {
    dx: Math.sign(offset) * spread * separation,
    dy: bounce * wave * Math.exp(-Math.max(0, falloff) * offset ** 2),
    rot: rot * wave * offset,
  };
}

export type OperatorMode = 'chase' | 'read' | 'impact' | 'pullback';
export interface OperatorBeat {
  t: number;
  dur?: number;
  mode?: OperatorMode;
  box?: MotionBox | ((t: number) => MotionBox);
  x?: number;
  y?: number;
  scale?: number;
  margin?: number;
  settle?: number;
  moveDur?: number;
  hitAt?: number;
  amp?: number;
  punch?: number;
  curve?: Easing;
}
export interface OperatorOptions {
  viewport?: Viewport;
  zoomBounds?: readonly [number, number];
  defaultMargin?: number;
}
interface OperatorPose extends Point {scale: number}

/** Replay authored beats analytically. x/y are the world point at viewport center. */
export function operatorCamera(t: number, beats: readonly OperatorBeat[], {
  viewport = {w: 1920, h: 1080}, zoomBounds = [0.35, 4.5], defaultMargin = 0.14,
}: OperatorOptions = {}) {
  const w = Math.max(1, finiteOr(viewport.w, 1920)), h = Math.max(1, finiteOr(viewport.h, 1080));
  const minScale = zoomBounds[0] > 0 ? finiteOr(zoomBounds[0], 0.35) : 0.35;
  const maxScale = Math.max(minScale, finiteOr(zoomBounds[1], 4.5));
  const clampScale = (s: number) => Math.max(minScale, Math.min(maxScale, s));
  const timeline = beats.filter(beat => Number.isFinite(beat.t)).sort((a, b) => a.t - b.t);
  const target = (beat: OperatorBeat, at: number): OperatorPose => {
    const box = typeof beat.box === 'function' ? beat.box(at) : beat.box;
    const margin = Math.min(0.49, clamp01(finiteOr(beat.margin, finiteOr(defaultMargin, 0.14))));
    const fit = box && box.w > 0 && box.h > 0 && Number.isFinite(box.w) && Number.isFinite(box.h)
      ? Math.min(w * (1 - 2 * margin) / box.w, h * (1 - 2 * margin) / box.h) : 1;
    const scale = finiteOr(beat.scale, fit);
    return {
      x: finiteOr(beat.x, finiteOr(box && box.x + box.w / 2, w / 2)),
      y: finiteOr(beat.y, finiteOr(box && box.y + box.h / 2, h / 2)),
      scale: clampScale(scale > 0 ? scale : fit),
    };
  };
  const query = finiteOr(t, timeline[0]?.t ?? 0);
  let pose = timeline[0] ? target(timeline[0], timeline[0].t) : {x: w / 2, y: h / 2, scale: 1};
  let isReading = false;
  for (const [index, beat] of timeline.entries()) {
    if (query < beat.t) break;
    const next = timeline[index + 1]?.t ?? Infinity;
    const dur = Math.max(0, finiteOr(beat.dur, Number.isFinite(next) ? next - beat.t : 1));
    const end = beat.t + dur;
    const at = Math.min(query, next, end);
    const mode = beat.mode ?? 'chase';
    const defaultMove = {
      chase: dur, read: Math.min(0.42, dur * 0.45), impact: dur * 0.35, pullback: dur * 0.75,
    }[mode];
    const move = mode === 'read' ? beat.settle : beat.moveDur;
    const settled = beat.t + Math.min(dur, Math.max(0, finiteOr(move, defaultMove)));
    // Resolve moving targets at the settle timestamp throughout the read hold.
    const aim = target(beat, mode === 'read' ? settled : at);
    const curve = beat.curve ?? (mode === 'read' ? smoother : mode === 'impact' ? ease.expoOut : ease.camera);
    const k = progress(at, beat.t, settled, curve);
    const scale = k === 0 ? pose.scale : k === 1 ? aim.scale
      : Math.exp(lerp(Math.log(pose.scale), Math.log(aim.scale), k));
    pose = {x: lerp(pose.x, aim.x, k), y: lerp(pose.y, aim.y, k), scale};
    if (mode === 'impact' && at < end) {
      const dt = at - finiteOr(beat.hitAt, beat.t);
      const tail = Math.min(1, Math.max(0, (end - at) / 0.1));
      const recoil = shake(dt) * tail;
      pose.x += finiteOr(beat.amp, 8) * recoil / scale;
      pose.scale = clampScale(scale * (1 + finiteOr(beat.punch, 0.035) * recoil));
    }
    isReading = mode === 'read' && query >= settled && query < Math.min(next, end);
  }
  const {x, y, scale} = pose;
  return {x, y, scale, matrix: affine(scale, w / 2 - scale * x, h / 2 - scale * y), isReading};
}
