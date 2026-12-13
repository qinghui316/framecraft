// Deterministic motion for classic scripts, canvas and frame-by-frame rendering.
(function (root) {
  'use strict';

  const clamp = (value, min = 0, max = 1) => Math.min(max, Math.max(min, value));
  const lerp = (from, to, progress) => from + (to - from) * progress;
  const seg = (t, start, end) => start === end ? Number(t >= end) : clamp((t - start) / (end - start));
  const powerInOut = (power) => (u) => u < 0.5
    ? (2 * u) ** power / 2
    : 1 - (2 * (1 - u)) ** power / 2;
  const powerOut = (power) => (u) => 1 - (1 - u) ** power;
  const ease = {
    linear: (u) => u,
    sineIn: (u) => 1 - Math.cos(Math.PI * u / 2),
    sineOut: (u) => Math.sin(Math.PI * u / 2),
    sineInOut: (u) => (1 - Math.cos(Math.PI * u)) / 2,
    quadIn: (u) => u * u,
    quadOut: powerOut(2),
    quadInOut: powerInOut(2),
    cubicIn: (u) => u ** 3,
    cubicOut: powerOut(3),
    cubicInOut: powerInOut(3),
    quartOut: powerOut(4),
    quintOut: powerOut(5),
    quintInOut: powerInOut(5),
    expoIn: (u) => (2 ** (10 * clamp(u)) - 1) / 1023,
    expoOut: (u) => (1024 - 2 ** (10 * (1 - clamp(u)))) / 1023,
    expoInOut: (u) => u < 0.5 ? ease.expoIn(2 * u) / 2 : (1 + ease.expoOut(2 * u - 1)) / 2,
    circOut: (u) => Math.sqrt(Math.max(0, 1 - (clamp(u) - 1) ** 2)),
    back: (s = 1.70158) => (u) => {
      const x = u - 1;
      return 1 + x * x * ((s + 1) * x + s);
    },
    backOut: (u) => 1 + (u - 1) ** 2 * (2.70158 * u - 1),
    smooth: (u) => u * u * (3 - 2 * u),
    smoother: (u) => u ** 3 * (10 + u * (6 * u - 15)),
  };
  const sstep = (a, b, t) => ease.smooth(seg(t, a, b));
  const ssstep = (a, b, t) => ease.smoother(seg(t, a, b));
  const curveFn = (curve) => typeof curve === 'function' ? curve : (Object.hasOwn(ease, curve) ? ease[curve] : ease.linear);
  const tween = (t, start, end, curve = ease.expoOut) => curveFn(curve)(seg(t, start, end));

  function bezier(x1, y1, x2, y2) {
    const cubic = (t, a, b) => 3 * (1 - t) * t * ((1 - t) * a + t * b) + t ** 3;
    return (u) => {
      if (u <= 0 || u >= 1) return clamp(u);
      let lo = 0;
      let hi = 1;
      for (let i = 0; i < 30; i++) {
        const mid = (lo + hi) / 2;
        if (cubic(mid, x1, x2) < u) lo = mid;
        else hi = mid;
      }
      return cubic((lo + hi) / 2, y1, y2);
    };
  }

  function t80(curve, fraction = 0.8, steps = 4000) {
    const evaluate = curveFn(curve);
    for (let i = 0; i <= steps; i++) {
      if (evaluate(i / steps) >= fraction) return i / steps;
    }
    return 1;
  }

  // The derivative and response share the same dimensionless damped-oscillator solution.
  function oscillator(t, zeta, omega) {
    const time = omega * t;
    if (Math.abs(zeta - 1) < 1e-8) {
      const falloff = Math.exp(-time);
      return [falloff, time * falloff];
    }
    if (zeta < 1) {
      const frequency = Math.sqrt(1 - zeta ** 2);
      const phase = frequency * time;
      const falloff = Math.exp(-zeta * time);
      return [falloff * Math.cos(phase), falloff * Math.sin(phase) / frequency];
    }
    const frequency = Math.sqrt(zeta - 1) * Math.sqrt(zeta + 1);
    const slow = Math.exp(-time / (zeta + frequency));
    const fast = Math.exp(-(zeta + frequency) * time);
    return [(slow + fast) / 2, (slow - fast) / (2 * frequency)];
  }

  function spring(tau, zeta = 0.6, omega = 20) {
    if (tau <= 0 || omega === 0) return 0;
    const [position, velocity] = oscillator(tau, zeta, omega);
    return 1 - position - zeta * velocity;
  }

  function springVel(tau, zeta = 0.6, omega = 20) {
    if (tau <= 0 || omega === 0) return 0;
    return omega * oscillator(tau, zeta, omega)[1];
  }

  const ring = (tau, decay = 9, omega = 26) => tau <= 0 ? 0 : Math.sin(omega * tau) * Math.exp(-decay * tau);

  function settle(zeta = 0.6, omega = 20, eps = 0.02) {
    if (eps >= 1) return 0;
    if (eps <= 0 || zeta <= 0 || omega <= 0) return Infinity;
    if (zeta >= 1) {
      let lo = 0;
      let hi = 1 / omega;
      while (1 - spring(hi, zeta, omega) > eps) hi *= 2;
      for (let i = 0; i < 40; i++) {
        const mid = (lo + hi) / 2;
        if (1 - spring(mid, zeta, omega) > eps) lo = mid;
        else hi = mid;
      }
      return hi;
    }
    // Extrema are spaced half a period apart. Find the final peak outside tolerance,
    // then bisect the crossing on its way toward equilibrium.
    const peak = Math.max(0, Math.ceil(-Math.log(eps) * Math.sqrt(1 - zeta ** 2) / (Math.PI * zeta)) - 1);
    const halfPeriod = Math.PI / (omega * Math.sqrt(1 - zeta ** 2));
    let lo = peak * halfPeriod;
    let hi = lo + halfPeriod;
    for (let i = 0; i < 40; i++) {
      const mid = (lo + hi) / 2;
      if ((1 - spring(mid, zeta, omega)) * (-1) ** (peak % 2) > eps) lo = mid;
      else hi = mid;
    }
    return hi;
  }

  function spline(knots, t) {
    if (!knots.length) return [0, 0];
    const right = knots.findIndex((knot) => knot.t >= t);
    const last = knots.length - 1;
    if (right <= 0) {
      const { x, y } = knots[right === 0 ? 0 : last];
      return [x, y];
    }
    const a = knots[right - 1], b = knots[right];
    const prev = knots[Math.max(0, right - 2)], next = knots[Math.min(last, right + 1)];
    const u = seg(t, a.t, b.t);
    const span = b.t - a.t;
    return ['x', 'y'].map((axis) => {
      const m0 = span * (b[axis] - prev[axis]) / (b.t - prev.t || 1);
      const m1 = span * (next[axis] - a[axis]) / (next.t - a.t || 1);
      return lerp(a[axis], b[axis], ease.smooth(u)) + u * (1 - u) * ((1 - u) * m0 - u * m1);
    });
  }

  function rng(seed = 1) {
    let state = Number(seed) >>> 0;
    return () => {
      state = (Math.imul(1664525, state) + 1013904223) >>> 0;
      return state / 0x100000000;
    };
  }

  function wordRise(t, start, { zeta = 0.6, omega = 22, dist = 26, s0 = 0.94, ds = 0.06, fade = 1.5 } = {}) {
    const k = spring(t - start, zeta, omega);
    return { k, y: dist * (1 - k), op: clamp(fade * k), s: s0 + ds * k };
  }

  function letterDrop(t, start, i = 0, {
    stagger = 0.055, zeta = 0.5, omega = 26, dist = 46, squash = 0.0075, max = 0.22, widen = 0.6, fade = 1.6,
  } = {}) {
    const age = t - start - i * stagger;
    const k = spring(age, zeta, omega);
    const sq = clamp(squash * Math.abs(springVel(age, zeta, omega)), 0, max);
    return { k, sq, op: clamp(k * fade), y: dist * (1 - k), sx: 1 + widen * sq, sy: 1 - sq };
  }

  function popIn(t, start, { zeta = 0.62, omega = 18, rise = 36, s0 = 0.94, ds = 0.06, fade = 1.5 } = {}) {
    const { k, y, op, s } = wordRise(t, start, { zeta, omega, dist: rise, s0, ds, fade });
    return { k, dy: y, op, s };
  }

  function liftOut(t, start, { dur = 0.22, dir = -1, dist = 90, blur = 10, grow = 0.03 } = {}) {
    const k = ssstep(start, start + dur, t);
    return { k, op: 1 - k, dy: dir * dist * k, blur: blur * k, s: 1 + grow * k };
  }

  function maskRise(t, start, i = 0, { stagger = 0.13, zeta = 0.47, omega = 17, dist = 1 } = {}) {
    const k = spring(t - start - i * stagger, zeta, omega);
    return { k, y: dist * (1 - k), visible: k > 0 };
  }

  function typeOn(t, start, text, { cps = 38, blink = 2.4 } = {}) {
    const characters = [...text];
    const n = clamp(Math.floor((t - start) * cps), 0, characters.length);
    const done = n === characters.length;
    return { n, str: characters.slice(0, n).join(''), done, caret: Number(t >= start && (!done || Math.floor((t - start) * blink) % 2 === 0)) };
  }

  function tick(t, start, { zeta = 0.5, omega = 28 } = {}) {
    const on = t >= start;
    const k = spring(t - start, zeta, omega);
    return { on, k, s: on ? lerp(0.8, 1, k) : 1 };
  }

  function flyThrough(t, start, hold, {
    from = 1500, to = 0, exit = -1700, zeta = 0.78, omega = 14, out = 0.28, blurIn = 10, blurOut = 12,
    rotY0 = -18, rotY1 = -9, rotOut = 10, rotX = 4, s0 = 0.92, pre = 0.02, post = 0.35,
  } = {}) {
    const end = start + hold;
    const kin = spring(t - start, zeta, omega);
    const kout = ssstep(end, end + out, t);
    const arrival = clamp(kin);
    return {
      visible: t >= start - pre && t < end + post,
      kin, kout, x: lerp(from, to, kin) + exit * kout,
      blur: Math.max(blurIn * (1 - arrival), blurOut * kout),
      rotY: lerp(rotY0, rotY1, arrival) + rotOut * kout, rotX, s: lerp(s0, 1, arrival), op: 1 - kout,
    };
  }

  // Beats are [t, word, ink, ground] or { t, word, ink, ground }. Colors cut with the word;
  // a brief rise on each beat allows a crisp hit without a crossfade.
  function titleFlip(t, beats, { dur = 0.13, rise = 18, scale = 0.96 } = {}) {
    const i = beats.findLastIndex((beat) => t >= (beat.t ?? beat[0]));
    if (i < 0) return { i, word: '', ink: null, ground: null, k: 0, y: rise, s: scale, op: 0 };
    const beat = beats[i];
    const start = beat.t ?? beat[0];
    const k = tween(t, start, start + dur, ease.quartOut);
    return {
      i, word: beat.word ?? beat[1], ink: beat.ink ?? beat[2] ?? null, ground: beat.ground ?? beat[3] ?? null,
      k, y: rise * (1 - k), s: lerp(scale, 1, k), op: 1,
    };
  }

  function chase(t, keys, { zeta = 0.6, omega = 24, delay = 0 } = {}) {
    let value = keys[0]?.[1] ?? 0;
    for (let i = 1; i < keys.length; i++) {
      const [when, target] = keys[i];
      value += (target - keys[i - 1][1]) * spring(t - when - delay, zeta, omega);
    }
    return value;
  }

  function heatType(t, start, text, { cps = 22, cool = 0.45, floor = 0.35, rise = 7, zeta = 0.55, omega = 26 } = {}) {
    const { n, done, str } = typeOn(t, start, text, { cps });
    const glyphs = [...str].map((char, i) => {
      const age = Math.max(0, t - start - (i + 1) / cps);
      const heat = cool > 0 ? age / cool : 1;
      return { i, char, age, ramp: lerp(1, floor, clamp(heat)), ink: sstep(0.55, 1, heat), dy: rise * (1 - spring(age, zeta, omega)) };
    });
    return { n, glyphs, done };
  }

  function bracketSwap(t, keys, options) {
    const i = keys.findLastIndex(([when]) => t >= when);
    return { i, w: chase(t, keys, options) };
  }

  function cornerChase(t, boxes, {
    omegas = [15, 19, 13, 21], delays = [0, 0.035, 0.06, 0.02], zeta = 0.62, pad = 14,
  } = {}) {
    if (!boxes.length) return [];
    return [[0, 0], [1, 0], [0, 1], [1, 1]].map(([u, v], i) => {
      const xs = boxes.map(([when, box]) => [when, box.x + u * box.w]);
      const ys = boxes.map(([when, box]) => [when, box.y + v * box.h]);
      const options = { zeta, omega: omegas[i], delay: delays[i] };
      return [chase(t, xs, options) + (2 * u - 1) * pad, chase(t, ys, options) + (2 * v - 1) * pad];
    });
  }

  function morphRect(t, start, end, from, to, { curve = ease.expoOut, spring: response } = {}) {
    const k = response ? spring(t - start, response.zeta ?? 0.7, response.omega ?? 16) : tween(t, start, end, curve);
    const box = { k };
    for (const key of ['x', 'y', 'w', 'h', 'r']) box[key] = lerp(from[key] ?? 0, to[key] ?? 0, k);
    return { ...box, cx: box.x + box.w / 2, cy: box.y + box.h / 2 };
  }

  function iris(t, start, end, cx, cy, { W = 1920, H = 1080, curve = ease.expoOut, r0 = 0 } = {}) {
    const k = tween(t, start, end, curve);
    const radius = Math.hypot(Math.max(Math.abs(cx), Math.abs(W - cx)), Math.max(Math.abs(cy), Math.abs(H - cy)));
    return { k, cx, cy, r: lerp(r0, Math.max(r0, radius + 2), k), covered: k >= 1 };
  }

  function zoomThrough(t, start, end, target, { W = 1920, H = 1080, curve = ease.expoInOut, fit = 'cover' } = {}) {
    const k = tween(t, start, end, curve);
    const fitScale = fit === 'contain' ? Math.min(W / target.w, H / target.h) : Math.max(W / target.w, H / target.h);
    const s = fitScale ** k;
    const cx = target.x + target.w / 2;
    const cy = target.y + target.h / 2;
    const tx = lerp(cx, W / 2, k) - s * cx;
    const ty = lerp(cy, H / 2, k) - s * cy;
    return { k, s, tx, ty, matrix: [s, 0, 0, s, tx, ty] };
  }

  function hop(t, start, end, from, to, { height = 200, curve = ease.smoother } = {}) {
    const k = tween(t, start, end, curve);
    const arc = k <= 0 || k >= 1 ? 0 : Math.sin(k * Math.PI);
    return { k, x: lerp(from.x, to.x, k), y: lerp(from.y, to.y, k) - height * arc };
  }

  function gather(t, start, end, i, n, from, to, { stagger = 0.08, arc = 120, spin = 0.4, curve = ease.smoother } = {}) {
    const pose = hop(t - i * stagger, start, end, from, to, { height: arc, curve });
    const spread = i - (n - 1) / 2;
    return { ...pose, rot: spin * spread * Math.sin(Math.PI * pose.k) };
  }

  function ribbon(t, times, {
    dur = 0.35, amp = 55, decay = 7, omega = 22, tilt = 0.08, stretchX = 0.24, stretchY = 0.15, lag = 1.8, curve = ease.smoother,
  } = {}) {
    let shift = 0;
    let bounce = 0;
    for (const at of times) {
      shift += tween(t, at, at + dur, curve);
      bounce += ring(t - at, decay, omega);
    }
    const wobble = amp * bounce;
    return { shift, index: Math.round(shift), wobble, rot: tilt * bounce, sx: 1 + stretchX * Math.abs(bounce), sy: 1 - stretchY * Math.abs(bounce), textDx: -lag * wobble };
  }

  function seal(t, start, end, { r = 235, turns = 1, curve = ease.smoother } = {}) {
    const k = tween(t, start, end, curve);
    return { k, r: r * k, rot: k * turns * 2 * Math.PI };
  }

  function staccato(t, beats) {
    const i = beats.findLastIndex(([when]) => t >= when);
    return { i, word: beats[i]?.[1] ?? '' };
  }

  function impact(t, hit, { decay = 7, omega = 22, sqx = 0.13, sqy = 0.16 } = {}) {
    const r = ring(t - hit, decay, omega);
    return { r, sx: 1 + sqx * r, sy: 1 - sqy * r };
  }

  function impactSplit(t, hit, x, cx, {
    width = 600, spread = 65, bounce = 65, rot = 0.18, falloff = 3,
    open = [-0.01, 0.48], close = [0.63, 0.98], decay = 7, omega = 22, curve = ease.smoother,
  } = {}) {
    const offset = (x - cx) / width;
    const dt = t - hit;
    const separation = tween(dt, ...open, curve) * (1 - tween(dt, ...close, curve));
    const wave = ring(dt, decay, omega);
    return { dx: Math.sign(offset) * spread * separation, dy: bounce * wave * Math.exp(-falloff * offset ** 2), rot: rot * wave * offset };
  }

  function press(t, hit, { depth = 0.16, decay = 10, omega = 30, flash = 0.4 } = {}) {
    const dt = t - hit;
    const sq = depth * ring(dt, decay, omega);
    return { s: 1 + sq, sq, down: dt > 0, active: dt > 0 && dt < flash };
  }

  function glowPress(t, start, { attack = 0.17, hold = 0.37, release = 0.13, scale = 0.8, halo0 = 2.3, halo1 = 2.7, residue = 0.12 } = {}) {
    const elapsed = t - start;
    if (elapsed < 0) return { lit: 0, s: 1, halo: halo0, haloOp: 0, spec: 0, done: false };
    const releaseAt = attack + hold;
    const litProgress = seg(elapsed, 0, attack);
    const out = seg(elapsed, releaseAt, releaseAt + release);
    const recovering = ease.cubicOut(out);
    const sink = tween(elapsed, 0, 0.15) * (1 - recovering);
    return {
      lit: elapsed < releaseAt ? lerp(0.85, 1, litProgress) : lerp(1, residue, recovering),
      s: lerp(1, scale, sink), halo: lerp(halo0, halo1, ease.cubicOut(litProgress)),
      haloOp: 1 - ease.smooth(out), spec: seg(elapsed, attack, releaseAt), done: out === 1,
    };
  }

  function cursor(t, knots, clicks = [], { down = 0.84, hold = 0.14 } = {}) {
    const [x, y] = spline(knots, t);
    return { x, y, s: clicks.some((at) => t >= at && t < at + hold) ? down : 1 };
  }

  function squash(vx, vy, { k = 0.0012, max = 0.45, kY = 0.0008, maxY = 0.3 } = {}) {
    const speed = Math.hypot(vx, vy);
    return { speed, ang: Math.atan2(vy, vx), sx: 1 + clamp(speed * k, 0, max), sy: 1 - clamp(speed * kY, 0, maxY) };
  }

  // Integrate once at 240 Hz. State at a fractional tick is interpolated from cached snapshots.
  const SIM_STEP = 1 / 240;
  function sim(start, end, initial, step) {
    const st = [[...initial]];
    const steps = Math.max(0, Math.ceil((end - start) / SIM_STEP));
    for (let i = 1; i <= steps; i++) {
      st.push([...step([...st[i - 1]], start + (i - 1) * SIM_STEP, SIM_STEP)]);
    }
    return {
      st, per: SIM_STEP,
      at(t) {
        const sample = clamp((Math.min(t, end) - start) / SIM_STEP, 0, steps);
        const i = Math.floor(sample);
        const next = st[Math.min(i + 1, steps)];
        return st[i].map((value, axis) => lerp(value, next[axis], sample - i));
      },
    };
  }

  function followPoint(card, home, targetAt, stiffness, damping) {
    const drag = damping ** (SIM_STEP * 60);
    return sim(card.t, card.out + 0.3, [...home, 0, 0], ([x, y, vx, vy], t, dt) => {
      const [tx, ty] = targetAt(t);
      const dx = (vx + (tx - x) * stiffness * dt) * drag;
      const dy = (vy + (ty - y) * stiffness * dt) * drag;
      return [x + dx * dt, y + dy * dt, dx, dy];
    });
  }

  sim.SDT = SIM_STEP;
  sim.magnet = (card, hand, { B = { x: 230, y: 158 }, R = 150, pull = 0.36, K = 120, damp = 0.85 } = {}) => {
    const movement = followPoint(card, [0, 0], (t) => {
      const [x, y] = hand(t);
      const dx = x - card.x - B.x;
      const dy = y - card.y - B.y;
      const strength = pull * clamp(1 - (dx * dx + dy * dy) / (R * R));
      return [dx * strength, dy * strength];
    }, K, damp);
    return { B, st: movement.st.map((state) => state.slice(0, 2)), per: movement.per, at: (t) => movement.at(t).slice(0, 2) };
  };

  sim.follow = (card, hand, {
    K = 70, damp = 0.88, home = [230, 140], box = [30, 430, 50, 240], reach = [40, 500, 40, 310],
  } = {}) => followPoint(card, home, (t) => {
    const [sx, sy] = hand(t);
    const x = sx - card.x;
    const y = sy - card.y;
    if (x < -reach[0] || x > reach[1] || y < -reach[2] || y > reach[3]) return home;
    return [clamp(x, box[0], box[1]), clamp(y, box[2], box[3])];
  }, K, damp);

  sim.jelly = (card, hand, {
    N = 48, C = { x: 230, y: 150 }, R0 = 78, K = 42, CP = 1800, damp = 0.962, reach = 60, dent = 14,
  } = {}) => {
    const nodes = Array.from({ length: N }, (_, i) => {
      const angle = i / N * 2 * Math.PI;
      return [Math.cos(angle) * R0, Math.sin(angle) * R0];
    });
    const drag = damp ** (SIM_STEP * 60);
    const movement = sim(card.t, card.out + 0.3, Array(N * 2).fill(0), (state, t, dt) => {
      const [hx, hy] = hand(t);
      const velocities = nodes.map(([x, y], i) => {
        const radial = state[i];
        const distance = Math.hypot(hx - card.x - C.x - x * (1 + radial), hy - card.y - C.y - y * (1 + radial));
        const neighbor = state[(i + N - 1) % N] + state[(i + 1) % N] - 2 * radial;
        const force = CP * neighbor - K * radial - dent * clamp(1 - distance / reach);
        return (state[N + i] + force * dt) * drag;
      });
      return [...velocities.map((v, i) => state[i] + v * dt), ...velocities];
    });
    return { N, C, R0, st: movement.st.map((state) => state.slice(0, N)), per: movement.per, at: (t) => movement.at(t).slice(0, N) };
  };

  sim.verlet = (card, hand, {
    N = 16, L = 13, ax = 230, ay = 40, damp = 0.985, gravity = 1400, reach = 34, push = 2.2, iters = 3,
  } = {}) => {
    const start = Array.from({ length: N }, (_, i) => [ax, ay + i * L]).flat();
    const count = start.length;
    const movement = sim(card.t, card.out + 0.3, [...start, ...start], (state, t, dt) => {
      const [hx, hy] = hand(t);
      const pos = state.slice(0, count);
      for (let i = 2; i < count; i += 2) {
        pos[i] += (state[i] - state[count + i]) * damp;
        pos[i + 1] += (state[i + 1] - state[count + i + 1]) * damp + gravity * dt ** 2;
        const dx = pos[i] - (hx - card.x);
        const dy = pos[i + 1] - (hy - card.y);
        const distance = Math.hypot(dx, dy);
        if (distance > 0 && distance < reach) {
          const repel = push * (1 - distance / reach) / distance;
          pos[i] += dx * repel;
          pos[i + 1] += dy * repel;
        }
      }
      for (let pass = 0; pass < iters; pass++) {
        for (let i = 0; i + 2 < count; i += 2) {
          const dx = pos[i + 2] - pos[i];
          const dy = pos[i + 3] - pos[i + 1];
          const distance = Math.hypot(dx, dy);
          if (!distance) continue;
          const correction = (distance - L) / distance;
          const share = i === 0 ? 0 : 0.5;
          pos[i] += dx * correction * share;
          pos[i + 1] += dy * correction * share;
          pos[i + 2] -= dx * correction * (1 - share);
          pos[i + 3] -= dy * correction * (1 - share);
        }
      }
      return [...pos, ...state.slice(0, count)];
    });
    return { N, st: movement.st.map((state) => state.slice(0, count)), per: movement.per, at: (t) => movement.at(t).slice(0, count) };
  };

  // Keys are sorted by t. A key's curve shapes the move into it. Lead and follow
  // shift the operator's timing in seconds, so the pose still seeks in either direction.
  function camera(t, keys = [], { curve = ease.cubicInOut, W = 1920, H = 1080, lead = 0, follow = 0 } = {}) {
    const pose = (key = {}) => ({ x: key.x ?? W / 2, y: key.y ?? H / 2, zoom: key.zoom ?? 1, rot: key.rot ?? 0 });
    const time = t + lead - follow;
    const right = keys.findIndex((key) => key.t >= time);
    if (right < 1) return pose(right === 0 ? keys[0] : keys.at(-1));
    const from = pose(keys[right - 1]);
    const to = pose(keys[right]);
    const k = tween(time, keys[right - 1].t, keys[right].t, keys[right].curve ?? curve);
    const zoom = k === 0 ? from.zoom : k === 1 ? to.zoom : Math.exp(lerp(Math.log(from.zoom), Math.log(to.zoom), k));
    return { x: lerp(from.x, to.x, k), y: lerp(from.y, to.y, k), zoom, rot: lerp(from.rot, to.rot, k) };
  }

  function view(cam, W = 1920, H = 1080) {
    let depth = 0;
    if (typeof W === 'object') ({ W = 1920, H = 1080, depth = 0 } = W);
    const amount = 1 / Math.max(0.1, 1 + depth);
    const x = lerp(W / 2, cam.x ?? W / 2, amount);
    const y = lerp(H / 2, cam.y ?? H / 2, amount);
    const zoom = (cam.zoom ?? 1) ** amount;
    const angle = (cam.rot ?? 0) * amount;
    const a = zoom * Math.cos(angle);
    const b = zoom * Math.sin(angle);
    return [a, b, b === 0 ? 0 : -b, a, W / 2 - a * x + b * y, H / 2 - b * x - a * y];
  }

  const dof = (depth, focus = 0, { k = 10, max = 14 } = {}) => Math.min(max, k * Math.abs(depth - focus));

  function whip(t, start, dur, dist, { curve = ease.expoInOut } = {}) {
    const k = tween(t, start, start + dur, curve);
    return { k, d: dist * k };
  }

  function shake(t, hit, { amp = 12, decay = 9, freq = 19, seed = 1 } = {}) {
    const elapsed = t - hit;
    if (elapsed <= 0) return { x: 0, y: 0, rot: 0 };
    const random = rng(seed);
    const gain = amp * Math.exp(-elapsed * decay);
    const phase = 2 * Math.PI * freq * elapsed;
    const oscillate = (ratio) => gain * Math.sin(phase * (ratio + 0.15 * random()));
    return { x: oscillate(1), y: 0.7 * oscillate(1.33), rot: 0.0015 * oscillate(0.8) };
  }

  const drift = (t, start, end, amount = 0.07) => 1 + amount * seg(t, start, end);

  function project([a, b, c, d, tx, ty], x, y) {
    return [a * x + c * y + tx, b * x + d * y + ty];
  }

  function unproject([a, b, c, d, tx, ty], x, y) {
    const det = a * d - b * c;
    const u = x - tx;
    const v = y - ty;
    return [(d * u - c * v) / det, (a * v - b * u) / det];
  }

  const corners = (x, y, w, h) => [[x, y], [x + w, y], [x, y + h], [x + w, y + h]];

  function bounds(points) {
    const xs = points.map(([x]) => x);
    const ys = points.map(([, y]) => y);
    const x = Math.min(...xs);
    const y = Math.min(...ys);
    return { x, y, w: Math.max(...xs) - x, h: Math.max(...ys) - y };
  }

  function boxCorners(box) {
    return Array.isArray(box) ? corners(...box) : corners(box.x, box.y, box.w, box.h);
  }

  function projectBox(matrix, box) {
    return { ...bounds(boxCorners(box).map(([x, y]) => project(matrix, x, y))), op: box.op };
  }

  function lattice(cam, { depth = 1.2, spacing = 48, px = 1.4, W = 1920, H = 1080 } = {}) {
    const matrix = view(cam, { W, H, depth });
    const { x, y, w, h } = bounds(corners(0, 0, W, H).map(([sx, sy]) => unproject(matrix, sx, sy)));
    return {
      matrix, spacing, r: px / Math.hypot(matrix[0], matrix[1]),
      x0: Math.floor(x / spacing) * spacing, x1: x + w, y0: Math.floor(y / spacing) * spacing, y1: y + h,
    };
  }

  function maxDisplacement(from, to) {
    return Math.max(...from.map(([x, y], i) => Math.hypot(to[i][0] - x, to[i][1] - y)));
  }

  // Tracks are boxes or (t) => box/null. Supply cameraAt for world-space tracks.
  // Use window.__omMotion = OM.screenTravel.track(boxes, cameraAt, options) to
  // drive the render shutter. With no explicit tracks the hook uses OM.region.
  function screenTravel(t0, t1, boxes, cameraAt, options) {
    if (typeof t0 === 'object') {
      // Pose-based use tracks the world points under the midpoint camera's viewport.
      const { W = 1920, H = 1080, depth = 0 } = cameraAt ?? {};
      const viewport = { W, H, depth };
      const mid = view(boxes, viewport);
      const points = corners(0, 0, W, H).map(([x, y]) => unproject(mid, x, y));
      return maxDisplacement(...[t0, t1].map((cam) => {
        const matrix = view(cam, viewport);
        return points.map(([x, y]) => project(matrix, x, y));
      }));
    }
    const regions = root.__om;
    const tracks = boxes ?? regions?.regions?.().map((id) => (t) => regions.boxOf(id, t)) ?? [];
    const matrices = cameraAt && [view(cameraAt(t0), options), view(cameraAt(t1), options)];
    let distance = 0;
    for (const track of tracks) {
      const from = typeof track === 'function' ? track(t0) : track;
      const to = typeof track === 'function' ? track(t1) : track;
      if (!from || !to || from.op === 0 || to.op === 0) continue;
      const poses = [boxCorners(from), boxCorners(to)];
      if (matrices) {
        for (let i = 0; i < poses.length; i++) poses[i] = poses[i].map(([x, y]) => project(matrices[i], x, y));
      }
      distance = Math.max(distance, maxDisplacement(...poses));
    }
    return distance;
  }
  screenTravel.track = (boxes, cameraAt, options) => (t0, t1) => screenTravel(t0, t1, boxes, cameraAt, options);

  const SWIFT_BOUNCE = { smooth: 0, snappy: 0.15, bouncy: 0.3 };
  function swiftSpring(t, kind = 'smooth', { duration = 0.5, bounce = SWIFT_BOUNCE[kind] } = {}) {
    return spring(t, 1 - (bounce ?? SWIFT_BOUNCE[kind] ?? 0), 2 * Math.PI / duration);
  }

  function lightField(level, { W = 1920, H = 1080, rest = 0.84, top = -300, r0 = 660, r1 = 1500, tilt = 0.012 } = {}) {
    const horizon = lerp(rest * H, top, level);
    const ry = r0 + level * r1;
    return { cx: W / 2, cy: horizon + ry * 0.62, rx: ry * 2.3, ry, tilt, horizon, core: 0.5, stops: [0, 0.36, 0.6, 0.8, 1] };
  }

  function ripple(t, start, { n = 3, stagger = 0.16, dur = 1.25, rMax = 1160, curve = ease.smoother } = {}) {
    const r = Array.from({ length: n }, (_, i) => {
      const at = start + i * stagger;
      return rMax * tween(t, at, at + dur, curve);
    });
    return { r, done: !n || t >= start + (n - 1) * stagger + dur };
  }

  function ramp(stops, value) {
    const hi = stops.findIndex(([step]) => step >= value);
    if (hi <= 0) return stops[hi === 0 ? 0 : stops.length - 1][1].slice();
    const [start, left] = stops[hi - 1];
    const [end, right] = stops[hi];
    return left.map((channel, i) => lerp(channel, right[i], seg(value, start, end)));
  }

  heatType.ramp = [
    [0, [74, 63, 173]], [0.21, [126, 92, 222]], [0.4, [218, 102, 181]],
    [0.57, [240, 81, 93]], [0.72, [253, 139, 69]], [0.88, [255, 208, 104]], [1, [255, 249, 225]],
  ];
  heatType.color = (glyph, ink = [22, 22, 22], stops = heatType.ramp) =>
    ramp(stops, glyph.ramp).map((channel, i) => Math.round(lerp(channel, ink[i], glyph.ink)));

  function valueNoise(x, y, seed) {
    const i = Math.floor(x), j = Math.floor(y);
    const u = ease.smooth(x - i), v = ease.smooth(y - j);
    const grid = (a, b) => {
      let hash = Math.imul(a + seed, 0x9e3779b1) ^ Math.imul(b - seed, 0x85ebca77);
      hash = Math.imul(hash ^ (hash >>> 16), 0x21f0aaad);
      return ((hash ^ (hash >>> 15)) >>> 0) / 0x100000000;
    };
    return lerp(lerp(grid(i, j), grid(i + 1, j), u), lerp(grid(i, j + 1), grid(i + 1, j + 1), u), v);
  }

  const silkRamps = {
    peach: [[0, [168, 78, 74]], [0.36, [251, 180, 144]], [0.58, [201, 95, 107]], [1, [255, 237, 218]]],
    ember: [[0, [105, 48, 32]], [0.35, [250, 148, 37]], [0.62, [172, 66, 31]], [1, [255, 222, 155]]],
    dusk: [[0, [71, 36, 94]], [0.35, [183, 108, 174]], [0.62, [114, 54, 120]], [1, [255, 209, 202]]],
  };

  function silk(t, seed = 3, stops = silkRamps.peach, { gx = 16, gy = 20, contrast = 3.4, out = null } = {}) {
    const rgba = out ?? new Uint8ClampedArray(4 * gx * gy);
    for (let j = 0; j < gy; j++) {
      for (let i = 0; i < gx; i++) {
        const x = i / gx, y = j / gy;
        const warp = valueNoise(x + 0.09 * t, y - 0.12 * t, seed);
        const field = 0.68 * valueNoise(2 * x + warp, y + warp, seed + 1)
          + 0.32 * valueNoise(3 * x, 4 * y + warp, seed + 2);
        rgba.set([...ramp(stops, 0.5 + (field - 0.5) * contrast), 255], (j * gx + i) * 4);
      }
    }
    return rgba;
  }
  silk.ramps = silkRamps;
  silk.ramp = ramp;

  function carouselLoop({ dur = 0, start = 0, speed = 204, rampDur = 1, stop = null, hz = 240 } = {}) {
    const positions = [[0, 0]];
    const count = Math.max(0, Math.ceil(dur * hz));
    for (let i = 1; i <= count; i++) {
      const t = (i - 0.5) / hz;
      const rate = stop ? 1 - sstep(stop[0], stop[1], t) : 1;
      const [x, tau] = positions[i - 1];
      positions.push([x + (speed / hz) * swiftSpring(t - start, 'smooth', { duration: rampDur }) * rate, tau + rate / hz]);
    }
    return {
      at(t) {
        const frame = clamp(Math.min(t, dur) * hz, 0, count);
        const i = Math.floor(frame);
        const [x, tau] = positions[i];
        const [nx, nt] = positions[Math.min(i + 1, count)];
        return { x: lerp(x, nx, frame - i), tau: lerp(tau, nt, frame - i) };
      },
    };
  }

  // Deterministic 240 Hz beat-chasing camera operator. Drives composition framing, anticipation,
  // hard-locked reading holds, whip/pullback moves, impact recoil, read windows and shutter travel.
  function operator(beats = [], opts = {}) {
    const {
      W = 1920, H = 1080, hz = 240, lead = 0.05, floatAmp = 2.0,
      zoomBounds = [0.35, 4.5], defaultMargin = 0.14,
    } = opts;
    const minZoom = zoomBounds[0] ?? 0.35;
    const maxZoom = zoomBounds[1] ?? 4.5;
    const dt = 1 / Math.max(60, hz);

    const normalizeBox = (raw) => {
      if (!raw) return null;
      if (Array.isArray(raw)) {
        const [bx, by, bw, bh] = raw;
        return Number.isFinite(bx) && bw > 0 && bh > 0 ? { x: bx, y: by, w: bw, h: bh } : null;
      }
      const bw = raw.w ?? raw.width, bh = raw.h ?? raw.height;
      return Number.isFinite(raw.x) && bw > 0 && bh > 0 ? { x: raw.x, y: raw.y, w: bw, h: bh } : null;
    };

    const sorted = [...beats].map((b) => ({ ...b, start: Number(b.t) || 0 })).sort((a, b) => a.start - b.start);
    const list = sorted.map((b, i) => {
      const next = sorted[i + 1];
      const dur = Math.max(0.05, Number(b.dur ?? (next ? next.start - b.start : 1)) || 1);
      const mode = b.mode || 'chase';
      const settleDur = clamp(b.settle ?? 0.42, 0.05, dur * 0.45);
      return { ...b, dur, end: b.start + dur, mode, settleDur };
    });

    if (!list.length) {
      const staticPose = { x: W / 2, y: H / 2, zoom: 1, rot: 0, vx: 0, vy: 0, vZoom: 0, speed: 0, mode: 'read', reading: true, beatIndex: -1 };
      staticPose.matrix = view(staticPose, { W, H });
      const hook = () => 0;
      return {
        at: () => ({ ...staticPose, matrix: [...staticPose.matrix] }),
        view: (_t, depth = 0) => view(staticPose, { W, H, depth }),
        velocity: () => 0,
        readWindows: () => [],
        motionHook: (boxes = null) => (boxes ? screenTravel.track(boxes, () => staticPose, { W, H }) : hook),
        bind(rootEl, boxes = null) {
          const hookFn = this.motionHook(boxes);
          if (typeof window !== 'undefined') root.__omMotion = hookFn;
          return hookFn;
        },
      };
    }

    const resolveTarget = (beat, t) => {
      const b = normalizeBox(typeof beat.box === 'function' ? beat.box(t) : beat.box);
      const margin = beat.margin ?? defaultMargin;
      const fitZoom = b ? Math.min((W * (1 - 2 * margin)) / Math.max(1, b.w), (H * (1 - 2 * margin)) / Math.max(1, b.h)) : 1;
      return {
        x: beat.x ?? (b ? b.x + b.w / 2 : W / 2),
        y: beat.y ?? (b ? b.y + b.h / 2 : H / 2),
        zoom: clamp(beat.zoom ?? fitZoom, minZoom, maxZoom),
        rot: beat.rot ?? 0,
      };
    };

    const beatIndexAt = (t) => {
      for (let i = list.length - 1; i >= 0; i--) {
        if (t >= list[i].start - 1e-9) return i;
      }
      return 0;
    };

    const nearRead = (t) => list.some((b) => b.mode === 'read' && t >= b.start - 0.16 && t <= b.end + 0.12);
    const tMin = Math.min(0, list[0].start);
    const tMax = Math.max(...list.map((b) => b.end));
    const steps = Math.max(1, Math.ceil((tMax - tMin) / dt));

    const init = resolveTarget(list[0], tMin);
    let sx = init.x, sy = init.y, slogZ = Math.log(init.zoom), srot = init.rot;
    let svx = 0, svy = 0, svLogZ = 0, svRot = 0;
    let prevBeatIdx = -1;
    let entryPose = { ...init, logZ: Math.log(init.zoom) };
    const samples = [];

    const stepSpring = (tx, ty, tlogZ, trot, omega, zeta) => {
      const k = omega * omega, c = 2 * zeta * omega;
      svx += (k * (tx - sx) - c * svx) * dt;
      svy += (k * (ty - sy) - c * svy) * dt;
      svLogZ += (k * (tlogZ - slogZ) - c * svLogZ) * dt;
      svRot += (k * (trot - srot) - c * svRot) * dt;
      sx += svx * dt; sy += svy * dt; slogZ += svLogZ * dt; srot += svRot * dt;
    };

    for (let i = 0; i <= steps; i++) {
      const t = tMin + i * dt;
      const idx = beatIndexAt(t);
      const b = list[idx];
      if (idx !== prevBeatIdx) {
        const last = samples[i - 1];
        entryPose = last ? { x: last.x, y: last.y, zoom: last.zoom, logZ: Math.log(last.zoom), rot: last.rot } : { ...init, logZ: Math.log(init.zoom) };
        prevBeatIdx = idx;
      }

      let x = sx, y = sy, zoom = Math.exp(slogZ), rot = srot, reading = false;
      const tgt = resolveTarget(b, t);

      if (b.mode === 'read') {
        const local = t - b.start;
        if (local < b.settleDur) {
          const k = ease.smoother(clamp(local / b.settleDur));
          x = lerp(entryPose.x, tgt.x, k);
          y = lerp(entryPose.y, tgt.y, k);
          zoom = Math.exp(lerp(entryPose.logZ, Math.log(tgt.zoom), k));
          rot = lerp(entryPose.rot, tgt.rot, k);
        } else {
          x = tgt.x; y = tgt.y; zoom = tgt.zoom; rot = tgt.rot;
          reading = true;
        }
        sx = x; sy = y; slogZ = Math.log(zoom); srot = rot;
        svx = 0; svy = 0; svLogZ = 0; svRot = 0;
      } else if (b.mode === 'whip') {
        const moveDur = Math.min(b.moveDur ?? 0.38, Math.max(0.12, b.dur * 0.7));
        const k = tween(t, b.start, b.start + moveDur, b.curve ?? ease.expoInOut);
        const dir = Math.sign(tgt.x - entryPose.x) || 1;
        x = lerp(entryPose.x, tgt.x, k);
        y = lerp(entryPose.y, tgt.y, k);
        zoom = Math.exp(lerp(entryPose.logZ, Math.log(tgt.zoom), k));
        rot = lerp(entryPose.rot, tgt.rot, k) + Math.sin(Math.PI * k) * dir * 0.022;
        sx = x; sy = y; slogZ = Math.log(zoom); srot = rot;
        svx = 0; svy = 0; svLogZ = 0; svRot = 0;
      } else if (b.mode === 'pullback') {
        const moveDur = Math.min(b.moveDur ?? Math.max(0.5, b.dur * 0.75), b.dur);
        const k = tween(t, b.start, b.start + moveDur, b.curve ?? ease.cubicInOut);
        x = lerp(entryPose.x, tgt.x, k);
        y = lerp(entryPose.y, tgt.y, k);
        zoom = Math.exp(lerp(entryPose.logZ, Math.log(tgt.zoom), k));
        rot = lerp(entryPose.rot, tgt.rot, k);
        sx = x; sy = y; slogZ = Math.log(zoom); srot = rot;
        svx = 0; svy = 0; svLogZ = 0; svRot = 0;
      } else if (b.mode === 'drift') {
        const settleDur = clamp(b.settle ?? 0.32, 0.05, b.dur * 0.35);
        const k = tween(t, b.start, b.start + settleDur, ease.smoother);
        const driftScale = 1 + (b.drift ?? 0.06) * seg(t, b.start + settleDur, b.end);
        x = lerp(entryPose.x, tgt.x, k);
        y = lerp(entryPose.y, tgt.y, k);
        zoom = clamp(Math.exp(lerp(entryPose.logZ, Math.log(tgt.zoom), k)) * driftScale, minZoom, maxZoom);
        rot = lerp(entryPose.rot, tgt.rot, k);
        sx = x; sy = y; slogZ = Math.log(zoom); srot = rot;
        svx = 0; svy = 0; svLogZ = 0; svRot = 0;
      } else if (b.mode === 'impact') {
        const hitAt = b.hitAt ?? b.start;
        const lookT = Math.min(b.end, t + (b.lead ?? 0.02));
        const lookBeat = list[beatIndexAt(lookT)];
        const aim = resolveTarget(lookBeat, lookT);
        stepSpring(aim.x, aim.y, Math.log(aim.zoom), aim.rot, b.omega ?? 20, b.zeta ?? 0.78);
        const z = clamp(Math.exp(slogZ), minZoom, maxZoom);
        const sh = shake(t, hitAt, { amp: b.amp ?? 8, decay: b.decay ?? 11, freq: b.freq ?? 19, seed: b.seed ?? (Math.round(hitAt * 100) + 1) });
        const punch = t >= hitAt ? 1 + (b.punch ?? 0.035) * Math.exp(-(t - hitAt) * (b.decay ?? 11)) : 1;
        x = sx + sh.x / Math.max(0.25, z);
        y = sy + sh.y / Math.max(0.25, z);
        zoom = clamp(z * punch, minZoom, maxZoom);
        rot = srot + sh.rot;
      } else {
        const lookT = clamp(t + (b.lead ?? lead), tMin, tMax);
        const lookBeat = list[beatIndexAt(lookT)];
        const aim = lookBeat.mode === 'read' ? resolveTarget(b, t) : resolveTarget(lookBeat, lookT);
        if (i > 0) stepSpring(aim.x, aim.y, Math.log(aim.zoom), aim.rot, b.omega ?? 16, b.zeta ?? 0.88);
        zoom = clamp(Math.exp(slogZ), minZoom, maxZoom);
        const amp = (b.floatAmp ?? floatAmp) * (nearRead(t) ? 0 : 1);
        x = sx + amp * Math.sin(1.7 * t);
        y = sy + amp * 0.8 * Math.cos(2.1 * t);
        rot = srot;
      }

      samples.push({ x, y, zoom: clamp(zoom, minZoom, maxZoom), rot, mode: b.mode, reading, beatIndex: idx });
    }

    const sampleAt = (t) => {
      const clamped = clamp(t, tMin, tMax);
      const pos = (clamped - tMin) / dt;
      const i = Math.min(steps, Math.floor(pos));
      const f = pos - i;
      const a = samples[i];
      const b = samples[Math.min(steps, i + 1)];
      if (a.reading && b.reading && a.beatIndex === b.beatIndex) {
        return { x: a.x, y: a.y, zoom: a.zoom, rot: a.rot, mode: a.mode, reading: true, beatIndex: a.beatIndex, i, locked: true };
      }
      return {
        x: lerp(a.x, b.x, f), y: lerp(a.y, b.y, f),
        zoom: lerp(a.zoom, b.zoom, f), rot: lerp(a.rot, b.rot, f),
        mode: a.mode, reading: a.reading && b.reading, beatIndex: a.beatIndex, i, locked: false,
      };
    };

    const at = (t) => {
      const s = sampleAt(t);
      let vx = 0, vy = 0, vZoom = 0;
      if (!s.locked) {
        const p = sampleAt(t - dt);
        const n = sampleAt(t + dt);
        const span = Math.max(dt, Math.min(t + dt, tMax) - Math.max(t - dt, tMin));
        vx = (n.x - p.x) / span;
        vy = (n.y - p.y) / span;
        vZoom = (n.zoom - p.zoom) / span;
      }
      const speed = Math.hypot(vx * s.zoom, vy * s.zoom) + Math.abs(vZoom) * 120;
      const pose = { x: s.x, y: s.y, zoom: s.zoom, rot: s.rot };
      return { ...pose, vx, vy, vZoom, speed, mode: s.mode, reading: s.reading, beatIndex: s.beatIndex, matrix: view(pose, { W, H }) };
    };

    const readWindows = () => {
      const wins = [];
      for (const b of list) {
        if (b.mode !== 'read') continue;
        const t0 = +(b.start + b.settleDur + 0.05).toFixed(3);
        const t1 = +(b.end - 0.05).toFixed(3);
        if (t1 - t0 < 0.35) continue;
        wins.push(b.live ? { t0, t1, live: b.live } : { t0, t1 });
      }
      return wins;
    };

    const motionHook = (boxes = null) => {
      const camFn = (u) => { const p = at(u); return { x: p.x, y: p.y, zoom: p.zoom, rot: p.rot }; };
      const subjectHook = boxes ? screenTravel.track(boxes, camFn, { W, H }) : null;
      return (t0, t1) => {
        const camTravel = screenTravel(camFn(t0), camFn(t1), camFn((t0 + t1) / 2), { W, H });
        return subjectHook ? Math.max(camTravel, subjectHook(t0, t1)) : camTravel;
      };
    };

    return {
      at,
      view: (t, depth = 0) => view(at(t), { W, H, depth }),
      velocity: (t) => at(t).speed,
      readWindows,
      motionHook,
      bind(rootEl, boxes = null) {
        const el = typeof rootEl === 'string' && typeof document !== 'undefined' ? document.querySelector(rootEl) : rootEl;
        const wins = readWindows();
        if (el && typeof el.setAttribute === 'function' && wins.length) {
          el.setAttribute('data-read-windows', JSON.stringify(wins));
        }
        const hook = motionHook(boxes);
        if (typeof window !== 'undefined') root.__omMotion = hook;
        return hook;
      },
    };
  }

  const motion = {
    clamp, lerp, seg, sstep, ssstep, ease, bezier, tween, t80, spring, springVel, ring, settle, spline, rng,
    wordRise, letterDrop, popIn, liftOut, maskRise, typeOn, tick, flyThrough, titleFlip, heatType, bracketSwap, cornerChase, chase,
    morphRect, iris, zoomThrough, hop, gather, ribbon, seal, staccato,
    impact, impactSplit, press, glowPress, cursor, squash, sim,
    camera, view, dof, whip, shake, drift, lattice, project, unproject, projectBox, screenTravel,
    swiftSpring, lightField, ripple, silk, carouselLoop, operator,
  };
  const { spring: springStep, camera: opCamera, ...helpers } = motion;

  if (typeof window !== 'undefined') {
    const OM = root.OM ??= {};
    OM.motion = motion;
    for (const [name, value] of Object.entries({ ...helpers, springStep, opCamera })) {
      if (!(name in OM)) OM[name] = value;
    }
  }

  // Callable for the renderer, and inspectable from Node or when evaluated in a VM.
  if (typeof root.__omMotion !== 'function') root.__omMotion = Object.assign(screenTravel.track(), motion, { springStep, opCamera });
  if (typeof module === 'object' && module.exports) module.exports = motion;
})(typeof window === 'undefined' ? globalThis : window);
