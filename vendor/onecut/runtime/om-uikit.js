// UI geometry, highlights and language timing for authored product demos.
(function () {
  'use strict';

  const clamp = (value) => Math.max(0, Math.min(1, value));
  const lerp = (from, to, amount) => from + (to - from) * amount;
  const easeInOutCubic = (p) => (p < 0.5 ? 4 * p * p * p : 1 - ((-2 * p + 2) ** 3) / 2);

  function quantizeCam(pose, { pxStep = 1 / 16, zoomStep = 0.0005, rotStep = 0 } = {}) {
    if (!pose || typeof pose !== 'object') return {};
    const snap = (value, step) => (step > 0 && Number.isFinite(value) ? Math.round(value / step) * step : value);
    const out = { ...pose };
    if (out.x !== undefined) out.x = snap(out.x, pxStep);
    if (out.y !== undefined) out.y = snap(out.y, pxStep);
    if (out.zoom !== undefined) {
      const z = snap(out.zoom, zoomStep);
      out.zoom = zoomStep > 0 && Number.isFinite(z) ? Math.max(zoomStep, z) : z;
    }
    if (out.rot !== undefined && rotStep > 0) out.rot = snap(out.rot, rotStep);
    return out;
  }

  function followScroll(t, { from = 0, to = 0, start = 0, dur = 1, lineHeight = 24, dpr = 1, mode = 'line', ease } = {}) {
    const p = dur > 0 ? clamp((t - start) / dur) : (t >= start ? 1 : 0);
    if (p <= 0) return from;
    if (p >= 1) return to;
    const eased = ease ? ease(p) : easeInOutCubic(p);
    const raw = lerp(from, to, eased);
    const step = mode === 'pixel' ? 1 / Math.max(1, dpr) : Math.max(1e-6, lineHeight);
    return from + Math.round((raw - from) / step) * step;
  }

  function stage({ x = 0, y = 0, s = 1, chrome = 0, rootEl, hudEl, W = 1920, H = 1080, cam, quantize = false } = {}) {
    const browser = typeof window !== 'undefined' ? window : null;
    const doc = hudEl?.ownerDocument;
    let plate = null;
    let bounds = [0, 0, W, H];
    let time = 0;
    const events = [];
    const eventKeys = new Set();

    function plateCamera(t) {
      const camera = cam || browser?.__cam || browser?.cam;
      const pose = camera ? camera.call(browser, t) : { zoom: 1 };
      return quantize ? quantizeCam(pose, typeof quantize === 'object' ? quantize : undefined) : pose;
    }

    function seek(t) {
      time = t;
      const raster = plate?.s ?? 1;
      bounds = [0, 0, W * raster, H * raster];
      if (!rootEl) return;

      if (!plate && !cam && !browser?.__cam && !browser?.cam) return;
      const { x: cx = W / 2, y: cy = H / 2, zoom = 1, rot = 0 } = plateCamera(t);
      const held = plate ? Math.min(plate.zoom, zoom) : zoom;
      const a = held * Math.cos(rot);
      const b = held * Math.sin(rot);
      let left = W / 2 - a * cx + b * cy;
      let top = H / 2 - b * cx - a * cy;

      if (plate) {
        const width = W * raster * held / zoom;
        const height = H * raster * held / zoom;
        const snapX = Math.round(left * raster);
        const snapY = Math.round(top * raster);
        const cropX = Math.max(0, Math.min(W * raster - width, (W * raster - width) / 2 + snapX - left * raster));
        const cropY = Math.max(0, Math.min(H * raster - height, (H * raster - height) / 2 + snapY - top * raster));
        bounds = [cropX, cropY, cropX + width, cropY + height];
        left = snapX / raster;
        top = snapY / raster;
      }
      rootEl.style.transformOrigin = '0 0';
      rootEl.style.transform = `matrix(${a}, ${b}, ${-b}, ${a}, ${left}, ${top})`;
    }

    // The HUD lives in screen space, alongside the plane or elsewhere outside rootEl.
    // Keep its layout and authored inline styles intact when switching capture passes.
    if (doc) {
      hudEl.setAttribute('data-om-ui-hud', '');
      if (!doc.getElementById('om-ui-hud-styles')) {
        const style = doc.createElement('style');
        style.id = 'om-ui-hud-styles';
        style.textContent = `
          :root[data-om-ui-plate]:not([data-om-ui-hud-only]) [data-om-ui-hud] { opacity: 0 !important; }
          :root[data-om-ui-hud-only],
          :root[data-om-ui-hud-only] :not([data-om-ui-hud], [data-om-ui-hud] *) { visibility: hidden !important; }
          :root[data-om-ui-hud-only],
          :root[data-om-ui-hud-only] body:not([data-om-ui-hud]) { background: transparent !important; }
          :root[data-om-ui-hud-only] [data-om-ui-hud] { visibility: visible; }
        `;
        doc.head.append(style);
      }
    }

    const api = {
      s,
      place: (lx, ly) => ({ x: x + lx * s, y: y + chrome + ly * s }),
      box: (rect) => ({ x: x + rect.x * s, y: y + chrome + rect.y * s, w: rect.w * s, h: rect.h * s }),
      seek,
      plateMode(options) {
        plate = options ?? null;
        doc?.documentElement.toggleAttribute('data-om-ui-plate', !!plate);
        if (!plate) api.hudPass(false);
        seek(time);
      },
      // The renderer calls this after the composition has drawn the current frame.
      plateFrame: seek,
      plateCamera,
      get plateBox() { return bounds.slice(); },
      get events() { return events.slice(); },
      click({ at, target = null, pressMs = 75, holdMs = 35, releaseMs = 60, sfx = 'click', sfxOpts = null, autoSfx = true, id = null, amp = 0.06 } = {}) {
        if (!Number.isFinite(at)) throw new Error('stage.click: at must be a finite time in seconds');
        const press = Math.max(0.001, pressMs / 1000);
        const hold = Math.max(0, holdMs / 1000);
        const release = Math.max(0.001, releaseMs / 1000);
        const key = `${at}:${id ?? target ?? sfx}`;
        if (!eventKeys.has(key)) {
          eventKeys.add(key);
          const entry = { at, target, sfx, id, pressMs, holdMs, releaseMs };
          events.push(entry);
          events.sort((a, b) => a.at - b.at);
          if (browser) {
            browser.__omStageEvents = events.slice();
            if (autoSfx && sfx && typeof browser.OM?.sfx === 'function') {
              browser.OM.sfx(sfx, at, sfxOpts || undefined);
            }
          }
        }
        return (t) => {
          const dt = t - at;
          if (dt < 0) return { active: false, phase: 'idle', press: 0, scale: 1, ripple: 0 };
          if (dt < press) {
            const p = easeInOutCubic(clamp(dt / press));
            return { active: true, phase: 'press', press: p, scale: 1 - amp * p, ripple: 0 };
          }
          if (dt < press + hold) {
            return { active: true, phase: 'hold', press: 1, scale: 1 - amp, ripple: clamp((dt - press) / Math.max(hold, 0.001)) * 0.25 };
          }
          const relDt = dt - press - hold;
          if (relDt < release) {
            const u = clamp(relDt / release);
            const r = 1 - (1 - u) ** 3;
            return { active: true, phase: 'release', press: 1 - r, scale: 1 - amp * (1 - r), ripple: 0.25 + 0.75 * r };
          }
          return { active: false, phase: 'done', press: 0, scale: 1, ripple: 1 };
        };
      },
      hudKey: () => hudEl ? time : null,
      hudPass(show) {
        doc?.documentElement.toggleAttribute('data-om-ui-hud-only', !!show);
      },
    };
    if (browser) {
      if (cam) browser.__cam ??= cam;
      if (rootEl || hudEl || cam || !browser.ST) browser.ST = api;
    }
    return api;
  }

  function domLocal(el, rootClass) {
    let x = 0;
    let y = 0;
    for (let node = el; node && !node.classList?.contains(rootClass); node = node.offsetParent) {
      x += node.offsetLeft;
      y += node.offsetTop;
    }
    return { x, y, w: el.offsetWidth, h: el.offsetHeight };
  }

  function rectCache() {
    const rects = new Map();
    return (key, measure) => {
      const rect = measure?.();
      if (rect?.w > 0) rects.set(key, rect);
      return rects.get(key) ?? null;
    };
  }

  function flow(items, x0, gap) {
    let x = x0;
    for (const el of items) {
      el.style.left = `${x}px`;
      x += el.offsetWidth + gap;
    }
    return x;
  }

  function glowRing(ctx, rect, t, t0, t1, color, {
    pad = 8, zoom = 1, out = 0.3, draw = 0.45,
    layers = [[10, 0.35, 14], [4, 0.6, 6], [2.4, 1, 0]], fill = 0.07, pop,
  } = {}) {
    if (t < t0 || t >= t1 + out) return;
    const opacity = t <= t1 ? 1 : 1 - clamp((t - t1) / out);
    const progress = draw > 0 ? clamp((t - t0) / draw) : 1;
    const length = progress === 1 ? 1 : 1 - 2 ** (-10 * progress);
    if (!length) return;
    const x = rect.x - pad;
    const y = rect.y - pad;
    const w = rect.w + 2 * pad;
    const h = rect.h + 2 * pad;
    const radius = Math.min(12, w / 3, h / 3);
    const perimeter = 2 * (w + h) - (8 - 2 * Math.PI) * radius;

    ctx.save();
    if (pop) {
      const cx = x + w / 2;
      const cy = y + h / 2;
      const scale = pop(t - t0);
      ctx.translate(cx, cy);
      ctx.scale(scale, scale);
      ctx.translate(-cx, -cy);
    }
    ctx.beginPath();
    ctx.roundRect(x, y, w, h, radius);
    if (fill) {
      ctx.globalAlpha = fill * length * opacity;
      ctx.fillStyle = color;
      ctx.fill();
    }
    ctx.setLineDash([length * perimeter, perimeter + 10]);
    ctx.lineCap = 'round';
    ctx.strokeStyle = color;
    for (const [width, strength, blur] of layers) {
      ctx.globalAlpha = strength * opacity * clamp(length * 3);
      ctx.lineWidth = width / zoom;
      ctx.shadowColor = blur ? color : 'transparent';
      ctx.shadowBlur = blur;
      ctx.stroke();
    }
    ctx.restore();
  }

  const screenPx = (fontPx, s, zoom) => fontPx * s * zoom;
  const zoomFor = (fontPx, s, targetPx = 26) => targetPx / (fontPx * s);
  const tr = (lang) => (text) => text && typeof text === 'object' ? text[lang] ?? text.en : text;

  async function loadFont(family, url, { need = true, weight = '100 900', ...descriptors } = {}) {
    if (!need || typeof FontFace === 'undefined') return;
    const face = new FontFace(family, `url(${JSON.stringify(url)})`, { weight, ...descriptors });
    await face.load();
    document.fonts.add(face);
    return face;
  }

  const identity = { U: (t) => t, Ui: (t) => t, slopes: [] };

  function timeWarp(knots = []) {
    if (!knots.length) return identity;
    const points = knots.map(([film, author]) => {
      if (!Number.isFinite(film) || !Number.isFinite(author)) throw new Error('timeWarp: knots must be finite pairs');
      return [film, author];
    }).sort(([a], [b]) => a - b);
    const slopes = [];
    for (let i = 1; i < points.length; i++) {
      const [start, before] = points[i - 1];
      const [end, after] = points[i];
      if (end <= start || after <= before) throw new Error('timeWarp: knots must rise on both clocks');
      slopes.push({ film: [start, end], rate: (after - before) / (end - start) });
    }
    function map(t, from, to) {
      const first = points[0];
      if (t <= first[from]) return t + first[to] - first[from];
      for (let i = 1; i < points.length; i++) {
        const end = points[i];
        if (t > end[from]) continue;
        const start = points[i - 1];
        return lerp(start[to], end[to], (t - start[from]) / (end[from] - start[from]));
      }
      const last = points.at(-1);
      return t + last[to] - last[from];
    }
    return { U: (t) => map(t, 0, 1), Ui: (t) => map(t, 1, 0), slopes };
  }

  function subAt(subs, t, fade = 0.08) {
    const current = subs.find(([start, end]) => t >= start && t < end);
    if (!current) return null;
    const [start, end, text] = current;
    const a = fade > 0 ? clamp((t - start) / fade) * clamp((end - t) / fade) : 1;
    return { text, a };
  }

  const kit = {
    stage, quantizeCam, followScroll, domLocal, rectCache, flow, glowRing,
    screenPx, zoomFor, tr, loadFont, timeWarp, identity, subAt, lerp,
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = kit;
  if (typeof window !== 'undefined') {
    (window.OM ??= {}).ui = window.UIK = kit;
  } else {
    globalThis.__omUiKit = kit;
  }
})();
