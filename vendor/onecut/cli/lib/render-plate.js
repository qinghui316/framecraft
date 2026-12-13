import { spawn } from 'node:child_process';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';
import { cleanupOnInterrupt } from './cdp.js';
import { OmError } from './project.js';
import { findPython } from './python.js';

const CAMERA_RATE = 240;
const WORKER = fileURLToPath(new URL('./render-plate.py', import.meta.url));

export function plateZooms(zooms, hz, range, margin = 1.004) {
  const logZooms = zooms.map(Math.log);
  const limit = Math.log(range);
  const change = logZooms.map((zoom, i) => i ? Math.abs(zoom - logZooms[i - 1]) : 0);
  const cost = change.map((_, i) => {
    const speed = change.slice(Math.max(0, i - 4), i + 5).reduce((sum, delta) => sum + delta, 0) * hz / 9;
    return i ? 1 + 10 * Math.exp(-speed / 0.15) : 0;
  });
  const best = [0], starts = [];
  const minima = [], maxima = [], candidates = [];
  let low = 0, high = 0, candidate = 0, earliest = 0;
  const score = (i) => best[i] + cost[i];

  // The three queues keep the feasible zoom range and the cheapest split in amortized constant time.
  for (let end = 0; end < logZooms.length; end++) {
    const zoom = logZooms[end];
    while (minima.length > low && logZooms[minima.at(-1)] >= zoom) minima.pop();
    while (maxima.length > high && logZooms[maxima.at(-1)] <= zoom) maxima.pop();
    minima.push(end);
    maxima.push(end);
    while (logZooms[maxima[high]] - logZooms[minima[low]] > limit + 1e-12) {
      earliest++;
      if (minima[low] < earliest) low++;
      if (maxima[high] < earliest) high++;
    }
    while (candidates.length > candidate && score(candidates.at(-1)) >= score(end)) candidates.pop();
    candidates.push(end);
    while (candidates[candidate] < earliest) candidate++;
    best.push(score(candidates[candidate]));
    starts.push(candidates[candidate]);
  }

  const stretches = [];
  for (let end = zooms.length; end > 0;) {
    const start = starts[end - 1];
    let minimum = zooms[start];
    for (let i = start + 1; i < end; i++) minimum = Math.min(minimum, zooms[i]);
    stretches.push([start / hz, minimum / margin]);
    end = start;
  }
  return stretches.reverse();
}

export async function planPlate(film, { duration, scale, outputScale = 1, range, strict = false, onWarn }) {
  if (strict && scale < outputScale) {
    throw new OmError(`--plate ${scale} is smaller than output --scale ${outputScale}`);
  }
  const zooms = await film.evaluate(`(() => {
    const stage = window.ST;
    const camera = typeof stage?.plateCamera === 'function' ? stage.plateCamera.bind(stage) : window.__cam || window.cam;
    if (typeof stage?.plateMode !== 'function' || typeof camera !== 'function') return null;
    return Array.from({ length: Math.ceil(${duration} * ${CAMERA_RATE}) + 1 }, (_, i) =>
      camera.call(window, Math.min(${duration}, i / ${CAMERA_RATE}))?.zoom ?? null);
  })()`);
  if (!zooms) {
    const msg = '--plate needs window.ST.plateMode and window.__cam(t) or window.cam(t)';
    if (strict) throw new OmError(msg);
    onWarn(`${msg}; rendering normally`);
    return null;
  }
  if (zooms.some((zoom) => !Number.isFinite(zoom) || zoom <= 0)) {
    throw new OmError('--plate camera must return a positive, finite zoom throughout the film');
  }
  return { scale, range, held: plateZooms(zooms, CAMERA_RATE, range) };
}

export function openPlateWorker() {
  const [command, prefix] = findPython('--plate', 'PIL, numpy', 'Pillow numpy');
  const child = spawn(command, [...prefix, '-u', WORKER], { stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true });
  const lines = createInterface({ input: child.stdout });
  const forget = cleanupOnInterrupt(() => child.kill());
  const pending = [];
  let stderr = '', stopped = null;
  child.stderr.setEncoding('utf8').on('data', (chunk) => { stderr = (stderr + chunk).slice(-4000); });
  const fail = (reason) => {
    stopped ??= new OmError(`plate worker stopped: ${reason}`);
    for (const request of pending.splice(0)) request.reject(stopped);
  };
  child.on('error', (e) => fail(e.message));
  child.stdin.on('error', (e) => fail(e.message));
  const closed = new Promise((resolve) => child.once('close', (code) => {
    fail(stderr.trim() || `exit ${code}`);
    resolve();
  }));
  lines.on('line', (line) => {
    const request = pending.shift();
    if (!request) return;
    try {
      const result = JSON.parse(line);
      if (result.error) request.reject(new OmError(`could not resample the plate: ${result.error}`));
      else request.resolve(Buffer.from(result.png, 'base64'));
    } catch (e) {
      request.reject(new OmError(`invalid response from plate worker: ${e.message}`));
    }
  });
  return {
    resample(frame) {
      if (stopped) return Promise.reject(stopped);
      return new Promise((resolve, reject) => {
        pending.push({ resolve, reject });
        child.stdin.write(JSON.stringify(frame) + '\n');
      });
    },
    async close() {
      child.stdin.end();
      if (pending.length) child.kill();
      await closed;
      forget();
    },
  };
}

export async function plateCapture(film, seek, worker, plate, { width, height, scale, transparent, index }) {
  const { width: cssWidth, height: cssHeight } = film.info;
  const raster = plate.scale;
  // The clip controls raster resolution. A unit device scale avoids multiplying the two scales.
  await film.send('Emulation.setDeviceMetricsOverride', {
    width: cssWidth, height: cssHeight, deviceScaleFactor: 1, mobile: false,
  });
  let lastHudKey;
  return async (t) => {
    let lo = 0, hi = plate.held.length;
    while (lo + 1 < hi) {
      const mid = (lo + hi) >> 1;
      if (plate.held[mid][0] <= t) lo = mid;
      else hi = mid;
    }
    const zoom = plate.held[lo][1];
    await film.evaluate(`window.ST.plateMode({ zoom: ${zoom}, s: ${raster} })`);
    await seek(t);
    const { box, hud, key, cacheable } = await film.evaluate(`(() => {
      const stage = window.ST;
      if (typeof stage.plateFrame === 'function') stage.plateFrame(${t});
      const cacheable = typeof stage.hudKey === 'function';
      const key = cacheable ? stage.hudKey() : null;
      return { box: stage.plateBox, hud: typeof stage.hudPass === 'function' && (!cacheable || key != null), key, cacheable };
    })()`);
    if (!Array.isArray(box) || box.length !== 4 || !box.every(Number.isFinite)) {
      throw new OmError('--plate needs ST.plateBox as [left, top, right, bottom] in plate pixels');
    }
    const left = Math.max(0, box[0]), top = Math.max(0, box[1]);
    const right = Math.min(cssWidth * raster, box[2]), bottom = Math.min(cssHeight * raster, box[3]);
    if (!(right > left && bottom > top)) throw new OmError('ST.plateBox is outside the stage');
    // Leave room around the fractional crop for the Lanczos kernel.
    const x = Math.max(0, Math.floor((left - 3) / raster));
    const y = Math.max(0, Math.floor((top - 3) / raster));
    const clip = {
      x, y, width: Math.min(cssWidth, Math.ceil((right + 3) / raster)) - x,
      height: Math.min(cssHeight, Math.ceil((bottom + 3) / raster)) - y, scale: raster,
    };
    const png = await film.shot({ format: 'png', clip });
    const hudKey = cacheable ? JSON.stringify(key) : undefined;
    let overlay;
    if (hud && (!cacheable || hudKey !== lastHudKey)) {
      await film.evaluate('window.ST.hudPass(true)');
      try {
        await film.send('Emulation.setDefaultBackgroundColorOverride', { color: { r: 0, g: 0, b: 0, a: 0 } });
        overlay = (await film.shot({
          format: 'png', clip: { x: 0, y: 0, width: cssWidth, height: cssHeight, scale },
        })).toString('base64');
      } finally {
        try {
          if (!transparent) await film.send('Emulation.setDefaultBackgroundColorOverride', {});
        } finally {
          await film.evaluate('window.ST.hudPass(false)');
        }
      }
    }
    const frame = await worker.resample({
      png: png.toString('base64'), width, height, transparent, index, hud, overlay,
      crop: [left - x * raster, top - y * raster, right - x * raster, bottom - y * raster],
    });
    if (overlay) lastHudKey = hudKey;
    return frame;
  };
}
