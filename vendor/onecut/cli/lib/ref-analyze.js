// Motion and sound measurements shared by the reference report and render QA.
import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, readdirSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { OmError } from './project.js';
import { pythonCommands } from './python.js';

export const PROFILE_RATE = 12;
const WIDTH = 96, HEIGHT = 54;
const MAX_BUFFER = 2 ** 30;
const FLOW = fileURLToPath(new URL('./ref-flow.py', import.meta.url));
const round = (value) => +value.toFixed(3);

function run(tool, args, encoding) {
  const result = spawnSync(tool, ['-v', 'error', ...args], { encoding, maxBuffer: MAX_BUFFER });
  if (result.status !== 0) {
    const detail = result.error?.message || result.stderr?.toString().trim();
    throw new OmError(`${tool} could not read the media${detail ? `: ${detail}` : ''}`);
  }
  return result.stdout;
}

export function probeMedia(file) {
  if (!existsSync(file)) throw new OmError(`no such file ${file}`);
  const data = JSON.parse(run('ffprobe', ['-show_entries',
    'stream=codec_type,width,height,r_frame_rate,duration,sample_rate,channels:stream_disposition=attached_pic:format=duration',
    '-of', 'json', file], 'utf8'));
  const video = data.streams.find((s) => s.codec_type === 'video' && !s.disposition?.attached_pic);
  if (!video) throw new OmError(`${file} has no video stream`);
  const [n, d] = video.r_frame_rate.split('/').map(Number);
  const fps = n / d;
  if (!(fps > 0) || !Number.isFinite(fps)) throw new OmError(`${file} has no usable video frame rate`);
  return {
    fps, width: video.width, height: video.height,
    duration: Number(video.duration) || Number(data.format?.duration) || 0,
    audio: data.streams.find((s) => s.codec_type === 'audio') || null,
  };
}

export function grayFrames(file, { width = WIDTH, height = HEIGHT, rate, from, seconds } = {}) {
  const filter = [...(rate ? [`fps=${rate}`] : []), `scale=${width}:${height}:flags=area`, 'format=gray'].join(',');
  const bytes = run('ffmpeg', ['-filter_threads', '1', ...(from ? ['-ss', String(from)] : []), '-i', file,
    ...(seconds != null ? ['-t', String(seconds)] : []), '-map', '0:V:0', '-vf', filter,
    '-fps_mode', 'passthrough', '-threads:v', '1', '-f', 'rawvideo', '-']);
  const size = width * height;
  return Array.from({ length: Math.floor(bytes.length / size) }, (_, i) => bytes.subarray(i * size, (i + 1) * size));
}

export function grayDiff(a, b) {
  let sum = 0;
  for (let i = 0; i < a.length; i++) sum += Math.abs(a[i] - b[i]);
  return sum / a.length;
}

function burstsOf(energy) {
  const jumps = energy.flatMap((value, i) => value >= 12 ? [(i + 1) / PROFILE_RATE] : []);
  const bursts = [];
  let lastJump = -1;
  for (let i = 2; i < jumps.length; i++) {
    const from = jumps[i - 2], to = jumps[i];
    if (to - from > 1.5 + 1e-9) continue;
    const last = bursts.at(-1);
    if (last && from <= last.to + 0.001) {
      last.to = round(to);
      last.changes += i - lastJump;
    } else bursts.push({ from: round(from), to: round(to), changes: 3 });
    lastJump = i;
  }
  return bursts;
}

function audioProfile(file, stream) {
  if (!stream) return null;
  // Native-rate float PCM preserves sample peaks and keeps each channel independent.
  const pcm = run('ffmpeg', ['-i', file, '-map', '0:a:0', '-c:a', 'pcm_f32le', '-f', 'f32le', '-']);
  const window = Math.max(1, Math.round(Number(stream.sample_rate) / 10)) * stream.channels * 4;
  let peak = 0, quiet = 0, windows = 0;
  for (let start = 0; start < pcm.length; start += window) {
    const end = Math.min(start + window, pcm.length);
    const power = new Float64Array(stream.channels);
    for (let i = start, channel = 0; i < end; i += 4, channel = (channel + 1) % stream.channels) {
      const sample = pcm.readFloatLE(i);
      peak = Math.max(peak, Math.abs(sample));
      power[channel] += sample * sample;
    }
    if (Math.max(...power) / ((end - start) / (4 * stream.channels)) < 1e-4) quiet++; // RMS below -40 dBFS
    windows++;
  }
  return { peakDb: peak ? round(20 * Math.log10(peak)) : null, clipped: peak >= 32767 / 32768, quietRatio: windows ? round(quiet / windows) : null };
}

function flowProfile(frames, info, cuts, rate, native) {
  const input = Buffer.concat(frames);
  const args = [FLOW, String(WIDTH), String(HEIGHT), String(info.width), String(info.height),
    cuts.map((cut) => Math.round(cut * rate)).join(','), ...(native ? ['dis'] : [])];
  for (const [cmd, prefix] of pythonCommands) {
    const result = spawnSync(cmd, [...prefix, ...args], { input, encoding: 'utf8', timeout: 60_000, windowsHide: true });
    if (result.error?.code === 'ENOENT') continue;
    if (result.status === 0) {
      try {
        const parsed = JSON.parse(result.stdout);
        if (parsed && Array.isArray(parsed.moves)) {
          parsed.sampleFps = round(rate);
          parsed.moves = parsed.moves.map((m) => ({
            ...m,
            startSec: round(m.startFrame / rate),
            endSec: round(m.endFrame / rate),
          }));
        }
        return parsed;
      } catch { return null; }
    }
  }
  return null;
}

export function measureReference(file, { flow = true, nativeFlow = false, flowCuts, audio = true } = {}) {
  const info = probeMedia(file);
  const nativeFrames = flow && nativeFlow ? grayFrames(file) : null;
  const sampled = grayFrames(file, { rate: PROFILE_RATE });
  const frames = sampled.length ? sampled : nativeFrames?.slice(0, 1) || [];
  if (!frames.length) throw new OmError(`no frames decoded from ${file}`);
  const energy = frames.slice(1).map((frame, i) => grayDiff(frame, frames[i]));
  const cuts = [];
  let quiet = 0, longestQuiet = 0;
  for (let i = 0; i < energy.length; i++) {
    const value = energy[i];
    quiet = value < 0.5 ? quiet + 1 : 0;
    longestQuiet = Math.max(quiet, longestQuiet);
    if (value <= 14) continue;
    const local = energy.slice(Math.max(0, i - 4), i).concat(energy.slice(i + 1, i + 5)).sort((a, b) => a - b);
    // A coherent return to the previous shot is a flash, rather than a new shot.
    const flash = (frames[i + 2] && grayDiff(frames[i], frames[i + 2]) < value / 4)
      || (i > 0 && grayDiff(frames[i - 1], frames[i + 1]) < value / 4);
    if (value > 3 * ((local[local.length >> 1] || 0) + 1) && !flash) cuts.push(round((i + 1) / PROFILE_RATE));
  }
  const count = energy.length || 1;
  const profile = {
    file: resolve(file), durationSec: round(info.duration || frames.length / PROFILE_RATE), sampleFps: PROFILE_RATE,
    stillRatio: round(energy.filter((d) => d < 0.5).length / count),
    lowRatio: round(energy.filter((d) => d < 2).length / count),
    cuts, bursts: burstsOf(energy), longestQuietSec: round(longestQuiet / PROFILE_RATE),
    meanEnergy: round(energy.reduce((sum, d) => sum + d, 0) / count),
    audio: audio ? audioProfile(file, info.audio) : null,
    flow: flow ? flowProfile(nativeFrames || frames, info, flowCuts || cuts, nativeFrames ? info.fps : PROFILE_RATE, nativeFlow) : null,
  };
  return { profile, energy };
}

function heatmap(energy) {
  const scale = ' .:-=+*#%@';
  const levels = [0.5, 1, 2, 4, 6, 9, 13, 20, 32];
  const samples = [0, ...energy];
  const lines = ['Mean gray-level change at 12 samples/s (space < 0.5; @ >= 32). Each | marks one second.',
    '            +0           +1           +2           +3           +4           +5'];
  for (let i = 0; i < samples.length; i += 6 * PROFILE_RATE) {
    const row = [];
    for (let j = i; j < Math.min(samples.length, i + 6 * PROFILE_RATE); j += PROFILE_RATE) {
      row.push(samples.slice(j, j + PROFILE_RATE).map((d) => scale[levels.filter((n) => d >= n).length]).join(''));
    }
    lines.push(`${String(i / PROFILE_RATE).padStart(6)}s    |${row.join('|')}|`);
  }
  return lines.join('\n') + '\n';
}

function exportContactSheets(file, outDir, durationSec, fps = 30) {
  const sheets = [];
  const stills = [];
  // 4 fps, 6x4 tiled contact sheets for quick kinetic rhythm scanning
  const sheetPattern = join(outDir, 'sheet-%02d.png');
  const s = spawnSync('ffmpeg', [
    '-v', 'error', '-y', '-i', file,
    '-vf', 'fps=4,scale=320:-2,tile=6x4:padding=4:margin=4:color=0x111318',
    sheetPattern,
  ], { encoding: 'utf8', windowsHide: true });
  if (s.status === 0) {
    for (const f of readdirSync(outDir).filter((n) => /^sheet-\d+\.png$/.test(n)).sort()) {
      sheets.push(join(outDir, f));
    }
  }
  // 9 full-size stills at the midpoints of 9 equal intervals (clamped to the last real frame PTS)
  if (durationSec > 0) {
    const stillsDir = join(outDir, 'stills');
    mkdirSync(stillsDir, { recursive: true });
    const lastFramePts = Math.max(0, durationSec - 1 / Math.max(1, fps) - 0.002);
    for (let i = 0; i < 9; i++) {
      const t = Math.max(0, Math.min(lastFramePts, ((i + 0.5) / 9) * durationSec));
      const target = join(stillsDir, `${String(i + 1).padStart(2, '0')}-${t.toFixed(2)}s.png`);
      const r = spawnSync('ffmpeg', [
        '-v', 'error', '-y', '-i', file, '-ss', t.toFixed(3), '-frames:v', '1', target,
      ], { encoding: 'utf8', windowsHide: true });
      if (r.status === 0 && existsSync(target)) stills.push(target);
    }
  }
  return { sheets, stills };
}

export function analyzeReference(file, { out = join(dirname(resolve(file)), '.om-ref'), flow = true, sheets = true } = {}) {
  const { profile, energy } = measureReference(file, { flow });
  mkdirSync(out, { recursive: true });
  writeFileSync(join(out, 'energy.txt'), heatmap(energy), 'utf8');
  if (sheets) {
    const info = probeMedia(file);
    profile.artifacts = exportContactSheets(resolve(file), out, profile.durationSec, info.fps || 30);
  }
  writeFileSync(join(out, 'ref-profile.json'), JSON.stringify(profile, null, 2) + '\n', 'utf8');
  return profile;
}

export function referenceReport(profile, out) {
  const { durationSec, stillRatio, lowRatio, cuts, bursts, meanEnergy, longestQuietSec, audio, flow } = profile;
  const percentage = (part) => `${(100 * part).toFixed(1)}%`;
  return [
    `Reference  ${profile.file}  ${durationSec}s`,
    `Motion     ${percentage(stillRatio)} still, ${percentage(lowRatio)} low, mean ${meanEnergy}, longest quiet ${longestQuietSec}s`,
    `Cuts       ${cuts.length}${cuts.length ? ` at ${cuts.slice(0, 12).join(', ')}s` : ''} · ${bursts.length} burst(s)`,
    audio ? `Audio      ${audio.peakDb ?? '-∞'} dBFS peak, ${audio.clipped ? 'clipped, ' : ''}${percentage(audio.quietRatio)} quiet` : 'Audio      no track',
    flow ? `Flow       peak ${flow.peakPxPerFrame} px/sample, t80 ${flow.t80Median ?? '—'}, soft share ${flow.softShare ?? '—'}, smear ${flow.smearMedian ?? '—'}` : 'Flow       unavailable',
    `Profiles   ${resolve(out || join(dirname(profile.file), '.om-ref'))}`,
  ].join('\n');
}
