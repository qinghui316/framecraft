// The onecut renderer: Chrome loads the film, we seek to each frame time, take a picture and
// stream it into ffmpeg; the soundtrack is put under the picture as it is. Any page error, missing
// frame or timeout stops the render with a non-zero exit — a film is never delivered from a run that
// did not go clean.
//
// Sound is encoded while the picture renders, and browsers share small runs of frames.
import { spawn, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { cpus, tmpdir } from 'node:os';
import { dirname, isAbsolute, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { checkLoudness, encodeAudio, hasAudio } from './audio.js';
import { openFilm } from './capture.js';
import { cleanupOnInterrupt } from './cdp.js';
import { extractClip } from './frames.js';
import { OmError } from './project.js';
import { openPlateWorker, planPlate, plateCapture } from './render-plate.js';
import { captureShutter, shutterTimes } from './render-shutter.js';

export { plateZooms } from './render-plate.js';

const PRE_ROLL = 2;
const SHUTTER = 0.5; // 180 degrees: the shutter is open for half of each frame interval

// Where a media element's file is on disk (the page reports the URL it resolved, or the attribute as written).
function localPath(src, root) {
  if (!src) return null;
  if (src.startsWith('file:')) return fileURLToPath(src);
  if (/^[a-z][a-z0-9+.-]*:/i.test(src)) return null; // http(s), data, blob
  return isAbsolute(src) ? src : resolve(root, src.split(/[?#]/)[0]);
}

// Browsers working on one film. Measured on a 14-core Mac: throughput rises to 8 browsers and then stays flat.
export const defaultWorkers = () => Math.max(1, Math.min(8, Math.round(cpus().length * 0.6)));

// Per container: how the picture is encoded (opaque or with alpha) and how the sound goes with it.
const BT709 = ['-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709', '-color_range', 'tv'];
const yuv = (pix) => `scale=out_color_matrix=bt709:out_range=tv:flags=accurate_rnd+full_chroma_int,format=${pix}`;
const CONTAINERS = {
  mp4: {
    picture: ({ preset, crf, fps }) => ({ vf: yuv('yuv420p'), args: ['-c:v', 'libx264', '-preset', preset, '-crf', String(crf), '-g', String(fps * 2), ...BT709, '-movflags', '+faststart'] }),
    sound: { file: 'sound.m4a', codec: ['-c:a', 'aac', '-b:a', '256k', '-ar', '48000'] },
  },
  mov: {
    // ProRes: 422 HQ for an opaque film, 4444 with a 16-bit alpha for an overlay
    picture: ({ alpha }) => (alpha
      ? { vf: yuv('yuva444p10le'), args: ['-c:v', 'prores_ks', '-profile:v', '4', '-alpha_bits', '16', '-vendor', 'apl0', ...BT709] }
      : { vf: yuv('yuv422p10le'), args: ['-c:v', 'prores_ks', '-profile:v', '3', '-vendor', 'apl0', ...BT709] }),
    sound: { file: 'sound.mov', codec: ['-c:a', 'pcm_s16le', '-ar', '48000'] },
  },
  webm: {
    picture: ({ alpha, fps }) => ({ vf: yuv(alpha ? 'yuva420p' : 'yuv420p'), args: ['-c:v', 'libvpx-vp9', '-crf', '20', '-b:v', '0', '-row-mt', '1', '-deadline', 'good', '-cpu-used', '2', '-g', String(fps * 2), ...(alpha ? ['-auto-alt-ref', '0'] : []), ...BT709] }),
    sound: { file: 'sound.webm', codec: ['-c:a', 'libopus', '-b:a', '192k', '-ar', '48000'] },
  },
  // GIF: a near-lossless picture first, then a palette made for this film and applied in a second pass
  gif: {
    picture: ({ fps }) => ({ vf: yuv('yuv444p'), args: ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '8', '-g', String(fps * 2), ...BT709] }),
    sound: null,
  },
};
export const FORMATS = Object.keys(CONTAINERS);

export async function renderOm(project, { fps, out, format = 'mp4', transparent = false, noAudio = false, blur = 1, blurCap = blur === true ? 48 : blur, shutter = SHUTTER, scale = 1, plate = null, plateRange = 1.6, strictPlate = false, query = '', dur = null, width: overrideWidth = null, height: overrideHeight = null, sfx = null, keepFrames = null, resume = null, verifyReads = false, video = 'extract', frameFormat = 'png', workers = defaultWorkers(), shotFormat = null, paintWaits = 0, chunk = 8, preset = 'veryfast', crf = 16, software = false, gpu = false, onFrame = null, variables = null, allowPageErrors = false, prepare = null, verify = null, onLog = () => {}, onNote = onLog, onWarn = () => {} }) {
  if (!['extract', 'seek'].includes(video)) throw new OmError('--video must be extract or seek');
  if (!['jpg', 'png'].includes(frameFormat)) throw new OmError('--frames must be jpg or png');
  const box = CONTAINERS[format];
  if (!box) throw new OmError(`format must be one of ${FORMATS.join(', ')}`);
  if (!Number.isFinite(scale) || scale <= 0) throw new OmError('--scale must be a positive number');
  if (plate != null && (!Number.isFinite(plate) || plate <= 0)) throw new OmError('--plate must be a positive number');
  if (!Number.isFinite(plateRange) || plateRange < 1) throw new OmError('--plate-range must be at least 1');
  const shutterFrac = Number.isFinite(shutter) ? Math.max(0, Math.min(1, shutter)) : SHUTTER;
  const cap = Math.max(1, Math.min(48, Math.round(blurCap) || 1));
  const samples = blur === true ? Math.min(8, Math.floor(240 / fps)) : Math.round(blur);
  const N = shutterFrac === 0 ? 1 : Math.max(1, Math.min(cap, samples || 1));
  // Shutter comparisons, alpha, and resumable frame caches all need lossless screenshots.
  const shot = transparent || N > 1 || plate != null || keepFrames || resume ? 'png' : shotFormat || 'jpeg';
  const t0 = Date.now();
  const at = () => `+${((Date.now() - t0) / 1000).toFixed(1)}s`;
  const chromeArgs = software
    ? ['--disable-gpu-compositing', '--use-angle=swiftshader']
    : gpu
      ? ['--enable-gpu', '--ignore-gpu-blocklist', '--enable-webgl']
      : [];
  const viewSize = overrideWidth && overrideHeight ? [Math.round(overrideWidth), Math.round(overrideHeight)] : null;
  const open = (log) => openFilm(project.index, { video, variables, paintWaits, shotFormat: shot, transparent, noAudio, size: viewSize, query, scale, chromeArgs, ...(log ? { onLog } : {}) });
  const want = Math.max(1, Math.round(workers) || 1);
  let film = await open(true);
  // prepare(page): work that needs the loaded film before the first frame (om render refreshes the soundtrack from
  // it). If it rewrites index.html, reload before sizing the worker pool and opening more browsers.
  if (prepare) {
    let rewrote = false;
    try { rewrote = await prepare(film); } catch (e) { await film.close({ fast: true }); throw e; }
    if (rewrote) {
      await film.close({ fast: true });
      film = await open(true);
    }
  }
  const films = [film];
  const sig = await film.evaluate('window.__omEngine.signature()').catch(() => null);
  if (sig) onNote(sig.on ? `signature on: "Made with onecut" in a free corner for the last 1.2s (data-om-signature="off" on the root removes it)` : `signature off (${sig.why})`);
  const tmp = mkdtempSync(join(tmpdir(), 'om-render-'));
  const forgetTmp = cleanupOnInterrupt(() => rmSync(tmp, { recursive: true, force: true }));
  const picture = join(tmp, format === 'gif' ? 'picture.mp4' : `picture.${format}`);
  const stats = { stillFramesSkipped: 0, cutAwareFrames: 0, maxSubframes: 1, subframeHistogram: {}, resumedFrames: 0 };
  const frameCacheDir = (keepFrames || resume)
    ? resolve(typeof keepFrames === 'string' ? keepFrames : typeof resume === 'string' ? resume : join(project.om, 'frames'))
    : null;
  if (frameCacheDir) mkdirSync(frameCacheDir, { recursive: true });
  let enc = null, plateWorker = null;
  try {
    const duration = dur != null && Number.isFinite(dur) && dur > 0 ? dur : film.info.duration;
    const frames = Math.round(duration * fps);
    if (!(frames > 0)) throw new OmError('the composition has zero length');
    const baseW = overrideWidth || film.info.width;
    const baseH = overrideHeight || film.info.height;
    const width = Math.round(baseW * scale), height = Math.round(baseH * scale);
    if (width < 2 || height < 2 || width % 2 || height % 2) throw new OmError(`${width}x${height}: video needs an even width and height`);
    const platePlan = plate == null ? null : await planPlate(film, { duration, scale: plate, outputScale: scale, range: plateRange, strict: strictPlate, onWarn });
    if (platePlan) plateWorker = openPlateWorker();
    const count = Math.min(want, Math.ceil(frames / 30));
    const opened = await Promise.allSettled(Array.from({ length: count - 1 }, () => open(false)));
    films.push(...opened.filter((r) => r.status === 'fulfilled').map((r) => r.value));
    const failedOpen = opened.find((r) => r.status === 'rejected');
    if (failedOpen) throw failedOpen.reason;
    onLog(`film     ${width}x${height}, ${duration}s at ${fps} fps = ${frames} frames, ${format}${transparent ? ' with alpha' : ''}, video ${video}`);
    onLog(`workers  ${count}  ${at()}`);

    // Footage and sound tracks the page declares.
    // a window without data-duration is open-ended; Infinity comes back from the page as null
    const items = (await film.media()).map((m) => ({ ...m, duration: m.duration == null ? Infinity : m.duration }));
    const tracks = [];
    const clips = items.filter((m) => m.tag === 'video' && m.src);
    if (video === 'extract' && clips.length) {
      const cache = join(project.om, 'cache', 'frames');
      mkdirSync(cache, { recursive: true });
      const queue = clips.slice();
      await Promise.all(Array.from({ length: Math.min(4, queue.length) }, async () => {
        for (let m; (m = queue.shift());) {
          const file = localPath(m.src, project.root);
          if (!file || !existsSync(file)) throw new OmError(`video #${m.id}: ${m.src} is not a file in the project`);
          const span = Math.min(m.duration, Math.max(0, duration - m.start)) * m.rate;
          const table = await extractClip(file, { from: m.mediaStart, to: m.mediaStart + span, cacheDir: cache, format: frameFormat, onLog });
          await Promise.all(films.map((f) => f.setFrames(m.id, table)));
        }
      }));
      stats.clips = clips.length;
      onLog(`footage  ${clips.length} clip(s) ready  ${at()}`);
    }
    // An overlay or explicit --no-audio export drops every audio stream without requiring unbuilt audio files; a GIF has none.
    const wantAudio = !!(box.sound && !transparent && !noAudio);
    if (wantAudio) {
      if (sfx) {
        const sfxFile = resolve(sfx);
        if (!existsSync(sfxFile)) throw new OmError(`audio ${sfxFile} does not exist`);
        tracks.push({ file: sfxFile, start: 0, duration: Infinity, mediaStart: 0, rate: 1, volume: 1 });
      } else {
        for (const m of items) {
          const file = localPath(m.src, project.root);
          if (m.tag === 'audio' && file) tracks.push({ file, start: m.start, duration: m.duration, mediaStart: m.mediaStart, rate: m.rate, volume: m.volume });
          else if (m.tag === 'video' && !m.muted && file && hasAudio(file)) tracks.push({ file, start: m.start, duration: m.duration, mediaStart: m.mediaStart, rate: m.rate, volume: m.volume });
        }
        for (const t of tracks) if (!existsSync(t.file)) throw new OmError(`audio ${t.file} does not exist`);
      }
    }
    const withSound = wantAudio ? tracks : [];
    const soundFile = box.sound && join(tmp, box.sound.file);
    const sound = withSound.length ? encodeAudio(withSound, soundFile, { duration, codec: box.sound.codec }).then(async (r) => {
      // a single wrapped file must come out as loud as it went in (checked on the encoded track, while the picture renders)
      r.loudness = checkLoudness(soundFile, withSound.length === 1 ? withSound.map((t) => t.file) : []);
      return r;
    }) : Promise.resolve({ mode: 'none', tracks: 0 });
    sound.catch(() => {}); // awaited below; a failure there must not surface early as an unhandled rejection

    // The shutter resolves to exactly one picture per output frame before encoding.
    const enc0 = box.picture({ preset, crf, fps, alpha: transparent });
    const vf = enc0.vf.replace('scale=', `scale=${width}:${height}:`);
    const args = ['-v', 'error', '-y', '-f', 'image2pipe', '-framerate', String(fps), '-c:v', shot === 'png' ? 'png' : 'mjpeg', '-i', '-', '-vf', vf,
      ...enc0.args, '-r', String(fps), picture];
    enc = spawn('ffmpeg', args, { stdio: ['pipe', 'ignore', 'pipe'] });
    let encErr = '';
    enc.stderr.on('data', (b) => { encErr += b; });
    const encoded = new Promise((ok, fail) => {
      enc.on('error', (e) => fail(new OmError(`could not start ffmpeg: ${e.message}`)));
      enc.on('close', (code) => (code === 0 ? ok() : fail(new OmError(`ffmpeg stopped (${code}): ${encErr.trim().split('\n').pop()}`))));
    });
    encoded.catch(() => {}); // a render that stops early kills ffmpeg; that must not surface as an unhandled rejection
    enc.stdin.on('error', () => {}); // the close handler above reports why

    const write = async (buf) => {
      if (enc.exitCode != null) throw new OmError(`ffmpeg stopped early: ${encErr.trim().split('\n').pop()}`);
      // an encoder that dies while the pipe is full never drains: wake on its exit too, then report it
      if (!enc.stdin.write(buf)) await new Promise((ok) => {
        const done = () => { enc.stdin.off('drain', done); enc.off('close', done); ok(); };
        enc.stdin.once('drain', done);
        enc.once('close', done);
      });
      if (enc.exitCode != null) throw new OmError(`ffmpeg stopped early: ${encErr.trim().split('\n').pop()}`);
    };
    // Work goes out in small runs of consecutive frames (chunk), dealt round-robin: a heavy scene is spread over all
    // browsers, and because each browser always gets the same runs, a render repeats exactly (a first-come queue would
    // give a browser different frames each time, and Chrome's painting remembers what it painted before).
    // The encoder gets the frames in order.
    // A browser that skipped frames first replays the timelines through them (no painting): what a timeline remembers is
    // then what a render from frame 0 would have.
    const timesFor = (i, count = N) => shutterTimes(i / fps, duration, shutterFrac / fps, count);
    const frameExt = shot === 'png' ? 'png' : 'jpg';
    const cacheSig = frameCacheDir
      ? createHash('sha1').update(JSON.stringify({ fps, width, height, shutter: shutterFrac, query, N, cap, plate: platePlan?.scale ?? null })).digest('hex').slice(0, 8)
      : '';
    const cachedFramePath = (i) => frameCacheDir ? join(frameCacheDir, `frame-${cacheSig}-${String(i).padStart(6, '0')}.${frameExt}`) : null;
    const ready = new Map(); // frame -> image, waiting for its turn
    let writeAt = 0, pumping = false, failed = null, wake = () => {};
    const ahead = count * chunk * 2; // how far past the encoder a browser may run
    const pump = async () => {
      if (pumping) return;
      pumping = true;
      try {
        while (ready.has(writeAt)) { const buf = ready.get(writeAt); ready.delete(writeAt); writeAt++; wake(); await write(buf); }
      } finally { pumping = false; }
    };
    let lastLog = Date.now();
    const tr = Date.now();
    await Promise.all(films.map(async (f, wi) => {
      let pos = -1, c = wi; // last frame this browser has been through
      const seek = async (t) => {
        await f.seek(t);
        if (f.errors.length && !allowPageErrors) throw new OmError(`the page reported an error at ${t.toFixed(2)}s:\n  ${[...new Set(f.errors)].slice(0, 6).join('\n  ')}`);
      };
      try {
        const capture = platePlan
          ? await plateCapture(f, seek, plateWorker, platePlan, { width, height, scale, transparent, index: wi })
          : async (t) => { await seek(t); return f.shot(); };
        for (;;) {
          const start = c * chunk;
          if (failed || start >= frames) return;
          while (!failed && start - writeAt >= ahead) await new Promise((ok) => { wake = ok; setTimeout(ok, 100); });
          c += count;
          if (start > pos + 1) {
            // catch up: the timelines through the skipped frames without painting, then PRE_ROLL painted frames so the
            // compositor is in the state a continuous render would have (without them the chunk's first frames differ slightly)
            const painted = Math.min(PRE_ROLL, start - pos - 1), quiet = start - pos - 1 - painted;
            if (quiet > 0) await f.advance(Array.from({ length: quiet }, (_, j) => timesFor(pos + 1 + j)).flat());
            for (let j = start - painted; j < start; j++) for (const t of timesFor(j)) await f.seek(t);
          }
          for (let i = start; i < Math.min(frames, start + chunk); i++) {
            if (failed) return;
            const cachePath = cachedFramePath(i);
            if (resume && cachePath && existsSync(cachePath)) {
              const cached = readFileSync(cachePath);
              stats.resumedFrames++;
              if (onFrame) onFrame(i, [cached]);
              ready.set(i, cached);
              pos = i;
              await pump();
              continue;
            }
            const result = N === 1
              ? { png: await capture(i / fps), captured: 1 }
              : await captureShutter(i / fps, {
                timesFor: (count) => timesFor(i, count), count: N, cap, capture, restore: seek, transparent,
                motion: async (from, to) => {
                  const res = await f.evaluate(`(() => {
                    if (typeof window.__omMotion !== 'function') return { defined: false, value: null };
                    const v = window.__omMotion(${from}, ${to});
                    return { defined: true, finite: Number.isFinite(v), raw: String(v), value: v };
                  })()`);
                  if (!res?.defined) return null;
                  if (!res.finite || typeof res.value !== 'number' || res.value < 0) {
                    throw new OmError(`window.__omMotion(${from.toFixed(3)}, ${to.toFixed(3)}) returned non-finite displacement: ${res.raw}`);
                  }
                  return res.value * scale;
                },
              });
            if (result.still) stats.stillFramesSkipped++;
            if (result.cut) stats.cutAwareFrames++;
            const usedSamples = result.captured || 1;
            stats.maxSubframes = Math.max(stats.maxSubframes, usedSamples);
            stats.subframeHistogram[usedSamples] = (stats.subframeHistogram[usedSamples] || 0) + 1;
            if (cachePath) writeFileSync(cachePath, result.png);
            if (onFrame) onFrame(i, result.shots || [result.png]);
            ready.set(i, result.png);
            pos = i;
            await pump();
          }
          if (Date.now() - lastLog > 2000) { onLog(`frame    ${writeAt}/${frames}  ${(writeAt / ((Date.now() - tr) / 1000)).toFixed(1)} fps`); lastLog = Date.now(); }
        }
      } catch (e) { failed = failed || e; wake(); throw e; }
    }));
    await pump();
    enc.stdin.end();
    await encoded;
    stats.renderSeconds = (Date.now() - tr) / 1000;
    onLog(`encoded  ${at()}`);
    if (N > 1) onLog(`shutter  ${stats.stillFramesSkipped} still frames skipped, ${stats.cutAwareFrames} cut-aware frames, up to ${stats.maxSubframes} samples`);

    const es = await film.stats();
    Object.assign(stats, { engine: es, workers: count });
    const stalls = films.reduce((n, f) => n + f.stalls, 0);
    if (stalls) onWarn(`${stalls} screenshot(s) had to be asked for again (the machine is very busy); the frames are complete`);
    const errors = films.flatMap((f) => f.errors);
    for (const w of new Set((await Promise.all(films.map((f) => f.stats()))).flatMap((x) => x.warnings))) onWarn(`video ${w}: the clip is shorter than its data-duration — it holds the last frame`);
    if (errors.length && !allowPageErrors) throw new OmError(`the page reported errors:\n  ${[...new Set(errors)].slice(0, 6).join('\n  ')}`);
    if (errors.length) onWarn(`${new Set(errors).size} page error(s) ignored (--allow-page-errors): ${[...new Set(errors)][0]}`);

    // Count the frames before anything else touches the picture: exactly one per frame time, or the render failed.
    const probe = spawnSync('ffprobe', ['-v', 'error', '-count_packets', '-select_streams', 'v:0', '-show_entries', 'stream=nb_read_packets', '-of', 'csv=p=0', picture], { encoding: 'utf8' });
    const got = Number(/\d+/.exec(probe.stdout)?.[0]);
    if (got !== frames) throw new OmError(`expected ${frames} frames, the picture has ${probe.stdout.trim() || 'none'}${probe.stderr ? ` (${probe.stderr.trim().split('\n').pop()})` : ''}`);

    const final = join(tmp, `film.${format}`);
    const mux = await sound;
    if (format === 'gif') makeGif(picture, final, fps);
    else if (mux.mode === 'none') copyFileSync(picture, final);
    else {
      // both streams are already encoded: the mux only copies them
      const r = spawnSync('ffmpeg', ['-v', 'error', '-y', '-i', picture, '-i', soundFile, '-map', '0:v', '-map', '1:a', '-c', 'copy', ...(format === 'webm' ? [] : ['-movflags', '+faststart']), final], { encoding: 'utf8' });
      if (r.status !== 0) throw new OmError(`could not put the sound under the picture: ${(r.stderr || '').trim().split('\n').pop()}`);
    }
    if (mux.loudness) stats.loudness = mux.loudness;
    stats.audio = mux.mode;
    onLog(`muxed    ${at()}`);
    if (verify) verify(final); // a file that fails its check never reaches out/
    let readCheck = null;
    if (verifyReads && format !== 'gif') {
      const declared = await film.evaluate(`(() => {
        const root = document.querySelector('[data-composition-id]');
        const attr = root?.getAttribute('data-read-windows');
        if (attr) return JSON.parse(attr);
        return window.__meta?.read || null;
      })()`).catch(() => null);
      if (Array.isArray(declared) && declared.length) {
        // 1. Check per-frame camera stillness across each declared read window
        const camDrift = await film.evaluate(`(() => {
          const camFn = window.__cam || window.cam || (window.ST && typeof window.ST.plateCamera === 'function' ? (t) => window.ST.plateCamera(t) : null);
          if (typeof camFn !== 'function') return null;
          const wins = ${JSON.stringify(declared)};
          for (const w of wins) {
            const t0 = Array.isArray(w) ? w[0] : w.t0;
            const t1 = Array.isArray(w) ? w[1] : w.t1;
            const f0 = Math.ceil(t0 * ${fps}), f1 = Math.floor(t1 * ${fps});
            let base = null;
            for (let i = f0; i <= f1; i++) {
              const p = camFn(i / ${fps});
              if (!p) continue;
              if (!base) { base = p; continue; }
              if (Math.abs((p.x ?? 0) - (base.x ?? 0)) > 0.05 || Math.abs((p.y ?? 0) - (base.y ?? 0)) > 0.05
                || Math.abs((p.zoom ?? 1) - (base.zoom ?? 1)) > 0.0005 || Math.abs((p.rot ?? 0) - (base.rot ?? 0)) > 0.0005) {
                return { t0, t1, at: +(i / ${fps}).toFixed(3) };
              }
            }
          }
          return null;
        })()`).catch(() => null);
        // 2. Check encoded pixel stillness (scaling live exclusion boxes by output scale)
        const scaledDeclared = scale === 1 ? declared : declared.map((w) => (
          Array.isArray(w) || !Array.isArray(w?.live)
            ? w
            : { ...w, live: w.live.map((b) => Array.isArray(b) ? b.map((v) => v * scale) : b) }
        ));
        const { inspectReadWindows } = await import('./qa-oracle.js');
        readCheck = inspectReadWindows(final, { fps, width, height, duration }, scaledDeclared);
        if (camDrift || readCheck.status === 'fail') {
          const failedOut = out.replace(/(\.[^.]+)$/, '.FAILED$1');
          mkdirSync(dirname(failedOut), { recursive: true });
          copyFileSync(final, failedOut);
          const why = camDrift ? `camera moved inside read window ${camDrift.t0}–${camDrift.t1}s at ${camDrift.at}s` : 'sustained pixel movement inside read window';
          throw new OmError(`read window stability check failed (${why}) — saved diagnostic render to ${failedOut}`);
        }
      }
    }
    stats.totalSeconds = (Date.now() - t0) / 1000;
    stats.frames = frames;
    const webglRenderer = gpu
      ? await film.evaluate(`(() => {
          try {
            const c = document.createElement('canvas');
            const gl = c.getContext('webgl2') || c.getContext('webgl');
            if (!gl) return 'unavailable';
            const dbg = gl.getExtension('WEBGL_debug_renderer_info');
            return dbg ? String(gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL)) : String(gl.getParameter(gl.RENDERER));
          } catch { return 'unknown'; }
        })()`).catch(() => 'unknown')
      : null;
    if (gpu) onLog(`gpu      ${webglRenderer}`);
    deliver(final, out, format === 'gif' ? null : {
      fps, scale, width, height, blur: N, adaptive: cap > N, plate: platePlan,
      stillFramesSkipped: stats.stillFramesSkipped, cutAwareFrames: stats.cutAwareFrames,
      maxSubframes: stats.maxSubframes, frames, seconds: stats.totalSeconds,
      ...(shutterFrac !== SHUTTER ? { shutter: shutterFrac } : {}),
      ...(query ? { query } : {}),
      ...(gpu ? { gpu: webglRenderer } : {}),
      ...(noAudio ? { noAudio: true } : {}),
      ...(frameCacheDir ? { frameCache: frameCacheDir, resumedFrames: stats.resumedFrames, subframeHistogram: stats.subframeHistogram } : {}),
      ...(readCheck ? { readWindows: readCheck.status } : {}),
    });
    return { out, stats, frames };
  } catch (e) {
    try { enc?.kill('SIGKILL'); } catch { /* gone */ }
    throw e;
  } finally {
    if (process.env.OM_CPU) { // measuring: CPU seconds of every browser process group and the encoder
      const rows = spawnSync('ps', ['-Ao', 'pgid=,time=,comm='], { encoding: 'utf8' }).stdout.split('\n').map((l) => l.trim().split(/\s+/));
      const sec = (t) => t.split(':').reduce((a, x) => a * 60 + Number(x), 0);
      const groups = new Set(films.map((f) => String(f.pid)));
      onLog(`cpu      browsers ${rows.filter((r) => groups.has(r[0])).reduce((a, r) => a + sec(r[1]), 0).toFixed(1)}s`);
    }
    try {
      await Promise.all([plateWorker?.close(), ...films.map((f) => f.close({ fast: true }))]);
    } finally {
      rmSync(tmp, { recursive: true, force: true });
      forgetTmp();
    }
  }
}

function deliver(final, out, manifest) {
  const dir = dirname(out);
  mkdirSync(dir, { recursive: true });
  const staging = mkdtempSync(join(dir, '.om-export-'));
  const video = join(staging, 'video');
  const sidecar = join(staging, 'render.json');
  try {
    copyFileSync(final, video);
    if (manifest) writeFileSync(sidecar, JSON.stringify(manifest, null, 2) + '\n', 'utf8');
    renameSync(video, out);
    if (manifest) renameSync(sidecar, `${out}.render.json`);
  } finally {
    rmSync(staging, { recursive: true, force: true });
  }
}

// Two passes: a palette made from this film's own colours, then the picture mapped onto it.
function makeGif(picture, out, fps) {
  const palette = join(picture, '..', 'palette.png');
  const a = spawnSync('ffmpeg', ['-v', 'error', '-y', '-i', picture, '-vf', 'palettegen=max_colors=256:stats_mode=diff', palette], { encoding: 'utf8' });
  if (a.status !== 0) throw new OmError(`could not make the GIF palette: ${(a.stderr || '').trim().split('\n').pop()}`);
  const b = spawnSync('ffmpeg', ['-v', 'error', '-y', '-i', picture, '-i', palette, '-lavfi', `fps=${Math.min(fps, 50)}[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle`, '-loop', '0', out], { encoding: 'utf8' });
  if (b.status !== 0) throw new OmError(`could not write the GIF: ${(b.stderr || '').trim().split('\n').pop()}`);
}
