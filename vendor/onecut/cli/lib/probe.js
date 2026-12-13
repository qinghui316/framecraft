// om probe — pre-render motion, boundary, carry and trajectory analyzer (zero MP4 required).
// Tracks both authored subjects ([data-om-id], OM.region, window.__track) and unlabelled DOM nodes
// so hidden slide replacements, fast unblurred snaps, and out-of-frame objects are caught before render.
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { openLocalFilm } from './capture.js';
import { OmError } from './project.js';

const r2 = (n) => Math.round(n * 100) / 100;
const r3 = (n) => Math.round(n * 1000) / 1000;

const SNAPSHOT_EXPR = (t) => `(() => {
  const W = innerWidth || 1920, H = innerHeight || 1080;
  const items = [];
  const seen = new Set();
  const pushBox = (id, x, y, w, h, source, inFrame = null) => {
    if (!id || seen.has(id)) return;
    if (!Number.isFinite(w) || !Number.isFinite(h) || w < 2 || h < 2) return;
    if (x + w <= 0 || y + h <= 0 || x >= W || y >= H) {
      if (inFrame) items.push({ id, x, y, w, h, area: w * h, source, visible: false, inFrame });
      return;
    }
    seen.add(id);
    items.push({ id, x, y, w, h, area: w * h, source, visible: true, inFrame });
  };

  // 1. Authored canvas / 3D / OM.region tracks
  const regIds = window.__om?.regions?.() || [];
  for (const id of regIds) {
    const b = window.__om.boxOf(id, ${t});
    if (b && b.op !== 0) pushBox(id, b.x, b.y, b.w, b.h, 'region');
  }
  if (typeof window.__track === 'function') {
    const tr = window.__track(${t});
    if (tr && typeof tr === 'object') {
      for (const [id, b] of Object.entries(tr)) {
        if (!b || b.op === 0) continue;
        pushBox(id, b.x, b.y, b.w, b.h, 'track');
      }
    }
  }

  // 2. Tracked [data-om-id] and meaningful visible DOM boxes
  const inFrameMap = new Map();
  const metaIn = window.__meta?.inFrame;
  if (Array.isArray(metaIn)) {
    for (const entry of metaIn) {
      if (typeof entry === 'string') inFrameMap.set(entry, 'any');
      else if (entry && entry.id) inFrameMap.set(entry.id, entry.mode || 'whole');
    }
  } else if (metaIn && typeof metaIn === 'object') {
    for (const [k, v] of Object.entries(metaIn)) inFrameMap.set(k, v === 'whole' ? 'whole' : 'any');
  }

  const root = document.querySelector('[data-composition-id]') || document.body;
  const nodes = root.querySelectorAll('[data-om-id], section, article, h1, h2, h3, button, svg, canvas, video, [id]');
  for (const el of nodes) {
    if (el === root) continue;
    const style = getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity) < 0.05) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 6 || r.height < 6) continue;
    // Skip full-viewport static background layers unless explicitly tagged with data-om-id
    const omId = el.getAttribute('data-om-id');
    const isBgShell = !omId && r.width >= W * 0.96 && r.height >= H * 0.96 && !el.textContent.trim();
    if (isBgShell) continue;
    const id = omId || (el.id ? '#' + el.id : el.tagName.toLowerCase() + ':' + (el.className && typeof el.className === 'string' ? el.className.split(/\\s+/)[0] : ''));
    if (!id) continue;
    const inMode = el.getAttribute('data-om-inframe') || inFrameMap.get(omId || el.id) || null;
    pushBox(id, r.left, r.top, r.width, r.height, omId ? 'om-id' : 'dom', inMode);
  }
  return { W, H, items };
})()`;

function areaJaccard(aMap, bMap) {
  let inter = 0, union = 0;
  const keys = new Set([...aMap.keys(), ...bMap.keys()]);
  for (const k of keys) {
    const a = aMap.get(k)?.area || 0;
    const b = bMap.get(k)?.area || 0;
    inter += Math.min(a, b);
    union += Math.max(a, b);
  }
  return union > 0 ? inter / union : 1;
}

export async function probeComposition(input, {
  from = 0,
  to = null,
  fps = 12,
  width = null,
  height = null,
  gpu = false,
  out = null,
} = {}) {
  const rate = Number(fps);
  if (!Number.isFinite(rate) || rate <= 0 || rate > 120) throw new OmError('--fps must be between 1 and 120');
  const startSec = Number(from) || 0;
  if (!Number.isFinite(startSec) || startSec < 0) throw new OmError('--from must be >= 0');

  const size = width && height ? [Number(width), Number(height)] : null;
  const chromeArgs = gpu ? ['--enable-gpu', '--ignore-gpu-blocklist', '--enable-webgl'] : [];
  const film = await openLocalFilm(input, { size, chromeArgs });
  try {
    const metaDur = await film.evaluate('Number(window.__meta?.dur) || null').catch(() => null);
    const totalDur = Number.isFinite(film.info?.duration) && film.info.duration > 0 ? film.info.duration : metaDur;
    const endSec = to != null ? Number(to) : totalDur;
    if (!Number.isFinite(endSec) || endSec <= startSec) {
      throw new OmError('probe: could not determine a valid time range (pass --to <sec> or declare duration)');
    }

    const W = film.width, H = film.height;
    const diag = Math.hypot(W, H);
    const samples = [];
    const step = 1 / rate;
    const count = Math.max(2, Math.floor((endSec - startSec) * rate) + 1);
    for (let i = 0; i < count; i++) {
      const t = Math.min(endSec, startSec + i * step);
      await film.seek(t);
      const snap = await film.evaluate(SNAPSHOT_EXPR(t));
      samples.push({ t: r3(t), items: snap.items });
    }

    // Build per-object trajectories & check declared inFrame constraints
    const trackMap = new Map();
    const inframeViolations = [];
    for (const s of samples) {
      for (const it of s.items) {
        if (it.inFrame) {
          const outOfFrame = !it.visible
            || (it.inFrame === 'whole' && (it.x < -1 || it.y < -1 || it.x + it.w > W + 1 || it.y + it.h > H + 1));
          if (outOfFrame) {
            inframeViolations.push({ at: s.t, id: it.id, mode: it.inFrame, box: [r2(it.x), r2(it.y), r2(it.w), r2(it.h)] });
          }
        }
        if (!it.visible) continue;
        let rec = trackMap.get(it.id);
        if (!rec) {
          rec = { id: it.id, source: it.source, frames: [] };
          trackMap.set(it.id, rec);
        }
        rec.frames.push({ t: s.t, cx: it.x + it.w / 2, cy: it.y + it.h / 2, w: it.w, h: it.h, area: it.area });
      }
    }

    const objects = [...trackMap.values()].map((rec) => {
      const fs = rec.frames;
      let totalTravel = 0, peakPx = 0;
      const speeds = [];
      for (let i = 1; i < fs.length; i++) {
        const dtFrames = Math.max(1, Math.round((fs[i].t - fs[i - 1].t) * rate));
        const d = Math.hypot(fs[i].cx - fs[i - 1].cx, fs[i].cy - fs[i - 1].cy) / dtFrames;
        totalTravel += d * dtFrames;
        peakPx = Math.max(peakPx, d);
        speeds.push(d);
      }
      // Compute t80 along active travel run
      let t80 = null;
      if (totalTravel > 2 && speeds.length >= 2) {
        let acc = 0;
        const target = totalTravel * 0.8;
        for (let i = 0; i < speeds.length; i++) {
          acc += speeds[i];
          if (acc >= target) { t80 = r3((i + 1) / speeds.length); break; }
        }
      }
      // Measure overshoot along dominant axis
      let overshoot = 0;
      if (fs.length >= 3) {
        const dx = fs.at(-1).cx - fs[0].cx;
        const dy = fs.at(-1).cy - fs[0].cy;
        const net = Math.hypot(dx, dy);
        if (net > 4) {
          const ux = dx / net, uy = dy / net;
          let maxProj = net;
          for (const pt of fs) {
            const proj = (pt.cx - fs[0].cx) * ux + (pt.cy - fs[0].cy) * uy;
            if (proj > maxProj) maxProj = proj;
          }
          overshoot = r3((maxProj - net) / net);
        }
      }
      return {
        id: rec.id,
        source: rec.source,
        firstSeen: fs[0].t,
        lastSeen: fs.at(-1).t,
        samples: fs.length,
        totalTravelPx: r2(totalTravel),
        peakPxPerSample: r2(peakPx),
        peakPxPerFrame30: r2(peakPx * (rate / 30)),
        t80,
        overshoot,
      };
    }).sort((a, b) => b.totalTravelPx - a.totalTravelPx);

    // Auto-discover scene boundaries by weighted area identity change (bridging <= 0.15s empty frames)
    const frameMaps = samples.map((s) => new Map(s.items.filter((i) => i.visible).map((i) => [i.id, i])));
    const boundaries = [];
    const maxBridge = Math.max(1, Math.round(0.15 * rate));
    let lastBoundaryIdx = -Math.round(0.4 * rate);
    for (let i = 1; i < frameMaps.length; i++) {
      if (i - lastBoundaryIdx < Math.max(2, Math.round(0.35 * rate))) continue;
      let prevIdx = i - 1;
      while (prevIdx > 0 && frameMaps[prevIdx].size === 0 && i - prevIdx <= maxBridge) prevIdx--;
      let nextIdx = i;
      while (nextIdx < frameMaps.length - 1 && frameMaps[nextIdx].size === 0 && nextIdx - i <= maxBridge) nextIdx++;
      const a = frameMaps[prevIdx], b = frameMaps[nextIdx];
      if (!a.size || !b.size) continue;
      const jac = areaJaccard(a, b);
      if (jac >= 0.45) continue;

      const survivors = [...a.keys()].filter((k) => b.has(k));
      let kind = 'bare';
      const carriedSubjects = [];
      for (const id of survivors) {
        const x = a.get(id), y = b.get(id);
        const move = Math.hypot((y.x + y.w / 2) - (x.x + x.w / 2), (y.y + y.h / 2) - (x.y + x.h / 2));
        const scaleChange = Math.abs(Math.sqrt(y.area) - Math.sqrt(x.area)) / Math.max(1, Math.sqrt(x.area));
        if (move >= diag * 0.02 || scaleChange >= 0.1) {
          kind = 'carried';
          carriedSubjects.push(id);
        } else if (kind !== 'carried' && y.area / (W * H) >= 0.03) {
          kind = 'anchored';
          carriedSubjects.push(id);
        }
      }
      boundaries.push({ at: samples[i].t, jaccard: r3(jac), kind, subjects: carriedSubjects });
      lastBoundaryIdx = i;
    }

    const carried = boundaries.filter((b) => b.kind === 'carried').length;
    const anchored = boundaries.filter((b) => b.kind === 'anchored').length;
    const bare = boundaries.filter((b) => b.kind === 'bare').length;
    const carryScore = boundaries.length ? r3((carried + 0.5 * anchored) / boundaries.length) : null;

    const result = {
      input,
      width: W,
      height: H,
      from: startSec,
      to: r3(endSec),
      fps: rate,
      samples: samples.length,
      objects,
      boundaries,
      summary: { carried, anchored, bare, carryScore, inframeViolations: inframeViolations.length },
      inframeViolations,
    };

    if (out) {
      const outDir = resolve(out);
      mkdirSync(outDir, { recursive: true });
      const file = join(outDir, 'tracks.json');
      writeFileSync(file, JSON.stringify(result, null, 2) + '\n', 'utf8');
      result.tracksFile = file;
    }
    return result;
  } finally {
    await film.close();
  }
}

export function probeReport(r) {
  const lines = [
    `probe      ${r.input}  ${r.width}×${r.height}  ${r.from}–${r.to}s @${r.fps} Hz (${r.samples} samples)`,
    `subjects   ${r.objects.length} tracked · boundaries ${r.boundaries.length} (carried ${r.summary.carried}, anchored ${r.summary.anchored}, bare ${r.summary.bare}${r.summary.carryScore != null ? `, carryScore ${r.summary.carryScore}` : ''})`,
  ];
  for (const b of r.boundaries) {
    lines.push(`  boundary ${String(b.at).padStart(5)}s  ${b.kind.padEnd(8)}  jaccard ${b.jaccard}  ${b.subjects.join(', ') || '(none)'}`);
  }
  for (const o of r.objects.slice(0, 10)) {
    lines.push(`  track    ${o.id.padEnd(20)}  ${o.firstSeen}–${o.lastSeen}s  travel ${o.totalTravelPx}px  peak ${o.peakPxPerFrame30}px/f@30  t80 ${o.t80 ?? '—'}  overshoot ${o.overshoot}`);
  }
  if (r.inframeViolations.length) {
    lines.push(`✗ inFrame  ${r.inframeViolations.length} violation(s), first at ${r.inframeViolations[0].at}s (${r.inframeViolations[0].id})`);
  }
  if (r.tracksFile) lines.push(`tracks     ${r.tracksFile}`);
  return lines.join('\n');
}
