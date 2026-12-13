// om render: the film as a video file, through the onecut renderer (render-om.js). Output always
// lands in <project>/out/ with a new name — a render never overwrites a file the user may already have shared.
import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, renameSync, rmSync, statSync, unlinkSync, writeFileSync } from 'node:fs';
import { dirname, extname, join, sep } from 'node:path';
import { OmError, readSource, readVariables } from './project.js';
import { FORMATS, renderOm } from './render-om.js';

const ALPHA = ['mov', 'webm'];

// The next free version, claimed at once (an empty file created exclusively), so two renders started together —
// the studio and a terminal — never pick the same name and one never overwrites the other.
export function nextOutput(project, ext) {
  const dir = join(project.root, 'out');
  mkdirSync(dir, { recursive: true });
  const base = project.root.split(sep).pop();
  for (let v = 1; ; v++) {
    const file = join(dir, `${base}-v${v}.${ext}`);
    try { writeFileSync(file, '', { flag: 'wx' }); return file; } catch (e) { if (e.code !== 'EEXIST') throw e; }
  }
}

// --transparent: an overlay layer for an editor (剪映 / Premiere / Final Cut). MOV is ProRes 4444
// with alpha (WebM VP9 alpha also works); a composition that declares a boolean variable
// `transparent` gets it set to true for this render (hide the footage, clear the background); the
// sound is dropped because the edit underneath already has it; and the result is checked for alpha.
export async function render(project, {
  format, fps, out, transparent = false, noAudio = false, blur = 1, noBlur = false, shutter = 0.5, final = false, scale = 1,
  plate, plateRange = 1.6, strictPlate = false, query = '', dur = null, width = null, height = null, sfx = null,
  keepFrames = null, resume = null, verifyReads = false,
  engine, video = 'extract', workers, frameFormat, tune = {}, allowPageErrors = false, prepare = null,
  onLog = () => {}, onNote = onLog, onWarn = () => {},
} = {}) {
  if (engine && engine !== 'om') throw new OmError(engine === 'hyperframes' ? 'the HyperFrames renderer was removed — om render uses its own engine now (drop --engine)' : '--engine must be om');
  const { html } = readSource(project);
  format = format || (transparent ? 'mov' : 'mp4');
  // Default to the frame rate the composition asks for (data-fps on the root), else 30.
  const rootTag = /<[a-z][\w-]*\b[^>]*\sdata-composition-id\s*=[^>]*>/i.exec(html)?.[0] || '';
  fps = final ? 60 : Number(fps || /\sdata-fps\s*=\s*["']?(\d+)/.exec(rootTag)?.[1] || 30);
  scale = final ? 2 : Number(scale);
  if (!FORMATS.includes(format)) throw new OmError(`format must be one of ${FORMATS.join(', ')}`);
  if (transparent && !ALPHA.includes(format)) throw new OmError(`--transparent needs a format with alpha: ${ALPHA.join(' or ')} (${format} has none)`);
  if (!Number.isInteger(Number(fps)) || Number(fps) < 1 || Number(fps) > 120) throw new OmError('fps must be an integer between 1 and 120');
  let shutterFrac = Number(shutter);
  if (!Number.isFinite(shutterFrac) || shutterFrac < 0 || shutterFrac > 360) throw new OmError('--shutter must be a fraction (0..1) or angle in degrees (0..360)');
  if (shutterFrac > 1) shutterFrac = shutterFrac / 360;
  // An explicit sample count stays fixed. Bare --blur can sample fast moves more densely.
  if (final) blur = true;
  if (noBlur || shutterFrac === 0) blur = 1;
  const adaptiveBlur = blur === true;
  blur = adaptiveBlur ? Math.min(8, Math.floor(240 / fps)) : Math.round(Number(blur) || 1);
  if (blur > 1 && (transparent || format === 'gif')) throw new OmError('--blur works with mp4, mov and webm (not with --transparent or gif)');
  if (!adaptiveBlur && blur > 1 && fps * blur > 240) throw new OmError(`--blur ${blur} at ${fps} fps needs ${fps * blur} sub-frames a second; the limit is 240 — lower --blur or --fps`);
  const switchVar = transparent && readVariables(html).some((v) => v.id === 'transparent' && v.type === 'boolean');
  const claimed = !out;
  const target = out || nextOutput(project, format);
  let r;
  try {
    r = await renderOm(project, {
      fps, out: target, format, transparent, noAudio, blur, blurCap: adaptiveBlur ? 48 : blur, shutter: shutterFrac, scale,
      plate: plate == null ? null : Number(plate), plateRange: Number(plateRange), strictPlate, query,
      dur: dur == null ? null : Number(dur), width: width == null ? null : Number(width), height: height == null ? null : Number(height),
      sfx, keepFrames, resume, verifyReads, video,
      variables: switchVar ? { transparent: true } : null, ...(workers ? { workers } : {}),
      ...(frameFormat ? { frameFormat } : {}), ...tune, allowPageErrors, prepare,
      verify: transparent ? (file) => checkOverlay(file, switchVar, onWarn) : null, onLog, onNote, onWarn,
    });
  } catch (e) {
    // the version we claimed stays free for the next try (only the empty placeholder is removed, never a film)
    if (claimed && existsSync(target) && statSync(target).size === 0) unlinkSync(target);
    throw e;
  }
  const { token } = readSource(project); // what was rendered: the source after the sound refresh
  onLog(`done     ${r.frames} frames in ${r.stats.renderSeconds.toFixed(1)}s (${(r.frames / r.stats.renderSeconds).toFixed(1)} fps), total ${r.stats.totalSeconds.toFixed(1)}s, workers ${r.stats.workers}, sound ${r.stats.audio}${r.stats.loudness?.lufs != null ? `, ${r.stats.loudness.lufs} LUFS` : ''}`);
  mkdirSync(project.om, { recursive: true });
  writeFileSync(join(project.om, 'renders.jsonl'), JSON.stringify({ at: new Date().toISOString(), out: target, token, fps, format, engine: 'om', video, workers: r.stats.workers, seconds: r.stats.totalSeconds, ...(blur > 1 ? { blur } : {}), ...(transparent ? { transparent: true } : {}) }) + '\n', { flag: 'a' });
  return target;
}

export function remux(video, audio) {
  const temporary = mkdtempSync(join(dirname(video), '.om-remux-'));
  const output = join(temporary, `video${extname(video)}`);
  try {
    const args = ['-v', 'error', '-y', '-i', video, '-i', audio, '-map', '0:v', '-map', '1:a',
      '-c:v', 'copy', '-af', 'apad', '-c:a', 'aac', '-b:a', '256k', '-shortest', output];
    const result = spawnSync('ffmpeg', args, { encoding: 'utf8', windowsHide: true });
    if (result.status !== 0) throw new OmError(`could not replace the soundtrack: ${result.error?.message || result.stderr.trim()}`);
    renameSync(output, video);
    return video;
  } finally {
    rmSync(temporary, { recursive: true, force: true });
  }
}

// Make sure an overlay really is see-through: an alpha pixel format, and a middle frame that is not opaque
// everywhere (the usual mistake is a painted html/body/root background).
function checkOverlay(target, switchVar, onWarn) {
  const run = (cmd, args) => spawnSync(cmd, args, { encoding: 'utf8', maxBuffer: 64 << 20 });
  const probe = run('ffprobe', ['-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=pix_fmt:format=duration', '-of', 'json', target]);
  const info = JSON.parse(probe.stdout || '{}');
  const pix = info.streams?.[0]?.pix_fmt || '';
  // VP9 keeps alpha in a side stream that ffprobe reports as plain yuv420p; the encoder setting is the guarantee there
  if (!/\.webm$/i.test(target) && !/^(yuva|gbrap|rgba|bgra|argb|abgr|ya)/.test(pix)) throw new OmError(`${target} has no alpha channel (pixel format ${pix || 'unknown'})`);
  const mid = String((Number(info.format?.duration) || 0) / 2);
  const a = spawnSync('ffmpeg', ['-v', 'error', ...(/\.webm$/i.test(target) ? ['-c:v', 'libvpx-vp9'] : []), '-ss', mid, '-i', target, '-vf', 'alphaextract,scale=96:-1', '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'gray', '-'], { maxBuffer: 64 << 20 });
  const px = a.stdout || Buffer.alloc(0);
  if (a.status === 0 && px.length && px.every((v) => v === 255)) {
    onWarn(`the overlay is opaque at ${Number(mid).toFixed(1)}s — give html, body and the root element a transparent background${switchVar ? '' : ' (or declare a boolean variable "transparent" that does it; --transparent sets it to true)'}`);
  }
}
