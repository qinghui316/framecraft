import { spawnSync } from 'node:child_process';
import { resolve } from 'node:path';
import { N, RATE, biquad, undb } from './dsp.js';
import { OmError } from './project.js';

export function recordedFiles(hit) {
  if (typeof hit.file === 'string' && hit.file) return [hit.file];
  return Array.isArray(hit.files) ? hit.files.filter((file) => typeof file === 'string' && file) : [];
}

export function audioSources(root, hits, musicFile) {
  const files = hits.flatMap(recordedFiles);
  if (musicFile) files.push(musicFile);
  return [...new Set(files.map((file) => resolve(root, file)))].sort();
}

export function recordedAudio(root) {
  const decoded = new Map(), rotations = new Map();
  const decode = (path) => {
    if (decoded.has(path)) return decoded.get(path);
    const { error, status, stderr, stdout } = spawnSync('ffmpeg', ['-v', 'error', '-nostdin', '-i', path,
      '-map', '0:a:0', '-f', 'f32le', '-ac', '2', '-ar', String(RATE), 'pipe:1'], { maxBuffer: 256 * 1024 * 1024 });
    if (status !== 0) throw new OmError(`could not decode audio ${path}: ${error?.message || stderr.toString().trim() || `ffmpeg exit ${status}`}`);
    const length = Math.floor(stdout.length / 8);
    if (!length) throw new OmError(`no audio samples in ${path}`);
    const L = new Float32Array(length), R = new Float32Array(length);
    for (let i = 0; i < length; i++) {
      // Read from the Buffer itself, including when its byteOffset is not float-aligned.
      const l = stdout.readFloatLE(i * 8), r = stdout.readFloatLE(i * 8 + 4);
      L[i] = Number.isFinite(l) ? l : 0;
      R[i] = Number.isFinite(r) ? r : 0;
    }
    const audio = [L, R];
    decoded.set(path, audio);
    return audio;
  };
  return {
    track: (file) => decode(resolve(root, file)),
    hit(hit, files, random, musicOn, maxFrames) {
      const paths = files.map((file) => resolve(root, file));
      const bank = JSON.stringify([hit.name, paths]);
      const index = rotations.get(bank) ?? 0;
      rotations.set(bank, (index + 1) % paths.length);
      const channels = decode(paths[index]);
      const rate = hit.rate ?? 1;
      const variation = hit.varispeed ?? 0;
      if (!Number.isFinite(rate) || rate <= 0 || !Number.isFinite(variation) || variation < 0 || variation >= 1) {
        throw new OmError(`OM.sfx('${hit.name}') needs a positive rate and 0 <= varispeed < 1`);
      }
      const speed = rate * (1 + variation * (random() * 2 - 1));
      const [first, end] = trimBounds(channels, hit.trimDb);
      const n = Math.max(0, Math.min(maxFrames, Math.ceil((end - first) / speed)));
      const hp = hit.hp ?? (musicOn ? 180 : 0);
      return channels.map((channel) => {
        const out = new Float32Array(n);
        for (let i = 0; i < n; i++) {
          const pos = Math.min(end - 1, first + i * speed);
          const j = Math.floor(pos), next = Math.min(j + 1, end - 1);
          out[i] = channel[j] + (channel[next] - channel[j]) * (pos - j);
        }
        return hp > 0 ? biquad(out, 'hp', hp) : out;
      });
    },
  };
}

function trimBounds([L, R], trimDb) {
  let first = 0, end = L.length;
  if (Number.isFinite(trimDb)) {
    const threshold = undb(trimDb);
    const quiet = (i) => Math.max(Math.abs(L[i]), Math.abs(R[i])) < threshold;
    while (first < end && quiet(first)) first++;
    while (first < end && quiet(end - 1)) end--;
  }
  return [first, end];
}

export function loopTrack(track, channels, { fadeIn = 0.03, fadeOut = 0.25, start = 0, offset = 0 } = {}) {
  if (!Number.isFinite(start) || start < 0) throw new OmError('OM.music start must be a non-negative number in seconds');
  if (!Number.isFinite(offset) || offset < 0) throw new OmError('OM.music offset must be a non-negative number in seconds');
  const length = channels[0].length;
  const startFrames = Math.min(track.n, Math.round(start * RATE));
  const offsetFrames = length ? Math.round(offset * RATE) % length : 0;
  const activeFrames = Math.max(0, track.n - startFrames);
  const overlap = activeFrames + offsetFrames > length ? Math.min(N(0.025), Math.floor(length / 4)) : 0;
  const inFrames = Math.max(0, Math.round(fadeIn * RATE)), outFrames = Math.max(0, Math.round(fadeOut * RATE));
  let pos = offsetFrames;
  for (let i = startFrames; i < track.n; i++) {
    const cross = overlap ? Math.max(0, (pos - length + overlap) / overlap) : 0;
    const fade = Math.min(1, inFrames ? (i - startFrames) / inFrames : 1, outFrames ? (track.n - 1 - i) / outFrames : 1);
    const head = Math.max(0, pos - length + overlap);
    track.L[i] = (channels[0][pos] * (1 - cross) + channels[0][head] * cross) * fade;
    track.R[i] = (channels[1][pos] * (1 - cross) + channels[1][head] * cross) * fade;
    if (++pos === length) pos = overlap;
  }
}

export function spliceTrack(track, channels, { clips = [], fadeIn = 0.025, fadeOut = 0.025 } = {}) {
  if (!Array.isArray(clips) || !clips.length) throw new OmError('OM.music clips must be a non-empty array of { at, from, dur } objects');
  const length = channels[0].length;
  if (!length) throw new OmError('cannot splice an empty audio track');
  const raisedCosine = (u) => 0.5 * (1 - Math.cos(Math.PI * u));
  for (const clip of clips) {
    const { at, from = 0, dur, gain = 1, fadeIn: clipIn = fadeIn, fadeOut: clipOut = fadeOut } = clip ?? {};
    if (!Number.isFinite(at) || at < 0) throw new OmError('OM.music clip requires non-negative at (film seconds)');
    if (!Number.isFinite(from) || from < 0) throw new OmError('OM.music clip requires non-negative from (source seconds)');
    if (!Number.isFinite(dur) || dur <= 0) throw new OmError('OM.music clip requires positive dur (seconds)');
    if (!Number.isFinite(gain) || gain < 0 || gain > 2) throw new OmError('OM.music clip gain must be between 0 and 2');
    if (!Number.isFinite(clipIn) || clipIn < 0 || !Number.isFinite(clipOut) || clipOut < 0) {
      throw new OmError('OM.music clip fadeIn and fadeOut must be non-negative seconds');
    }
    const destStart = Math.round(at * RATE);
    if (destStart >= track.n) continue;
    const count = Math.min(track.n - destStart, Math.round(dur * RATE));
    if (count <= 0) continue;
    const srcStart = Math.round(from * RATE) % length;
    const inN = Math.min(Math.round(clipIn * RATE), Math.floor(count / 2));
    const outN = Math.min(Math.round(clipOut * RATE), Math.floor(count / 2));
    for (let i = 0; i < count; i++) {
      const envIn = inN > 0 && i < inN ? raisedCosine(i / inN) : 1;
      const tail = count - 1 - i;
      const envOut = outN > 0 && tail < outN ? raisedCosine(tail / outN) : 1;
      const env = gain * Math.min(envIn, envOut);
      const srcIdx = (srcStart + i) % length;
      track.L[destStart + i] += channels[0][srcIdx] * env;
      track.R[destStart + i] += channels[1][srcIdx] * env;
    }
  }
}

// High-band envelope autocorrelation detector for dense contact chains (~8–66 Hz "frog croak" buzz).
export function periodicity(samples, sr = RATE) {
  const mono = Array.isArray(samples) ? samples[0] : samples;
  if (!mono || mono.length < Math.round(sr * 0.25)) return { peak: 0, lagSec: null, hz: null, hfShare: 0, croakRisk: false };
  const hf = biquad(mono, 'hp', 1200);
  let totalE = 0, hfE = 0;
  for (let i = 0; i < mono.length; i++) {
    totalE += mono[i] * mono[i];
    hfE += hf[i] * hf[i];
  }
  const hfShare = totalE > 1e-12 ? hfE / totalE : 0;
  // Downsample rectified envelope to 500 Hz for fast autocorrelation over 15–120 ms lags
  const hop = Math.max(1, Math.round(sr / 500));
  const envN = Math.floor(hf.length / hop);
  const env = new Float32Array(envN);
  let mean = 0;
  for (let i = 0; i < envN; i++) {
    let sum = 0;
    const base = i * hop;
    for (let j = 0; j < hop; j++) sum += Math.abs(hf[base + j]);
    env[i] = sum / hop;
    mean += env[i];
  }
  mean /= Math.max(1, envN);
  let denom = 0;
  for (let i = 0; i < envN; i++) {
    env[i] -= mean;
    denom += env[i] * env[i];
  }
  if (denom <= 1e-12) return { peak: 0, lagSec: null, hz: null, hfShare: Math.round(hfShare * 1000) / 1000, croakRisk: false };
  const envSr = sr / hop;
  const minLag = Math.max(2, Math.round(0.015 * envSr));
  const maxLag = Math.min(envN - 2, Math.round(0.120 * envSr));
  let best = 0, bestLag = minLag;
  for (let lag = minLag; lag <= maxLag; lag++) {
    let acc = 0;
    for (let i = 0; i < envN - lag; i++) acc += env[i] * env[i + lag];
    const corr = acc / denom;
    if (corr > best) { best = corr; bestLag = lag; }
  }
  const lagSec = bestLag / envSr;
  return {
    peak: Math.round(best * 1000) / 1000,
    lagSec: Math.round(lagSec * 10000) / 10000,
    hz: Math.round((1 / lagSec) * 10) / 10,
    hfShare: Math.round(hfShare * 1000) / 1000,
    croakRisk: best >= 0.45,
  };
}

// Continuous variable-speed resampling across a time window (tape stop / ramp effects).
export function varispeedWindow(channels, { from = 0, to = null, startRate = 1, endRate = 1, rateFn = null, sr = RATE } = {}) {
  const [L, R] = Array.isArray(channels) ? channels : [channels, channels];
  const i0 = Math.max(0, Math.min(L.length, Math.round(from * sr)));
  const i1 = to == null ? L.length : Math.max(i0, Math.min(L.length, Math.round(to * sr)));
  const outL = L.slice(), outR = R.slice();
  const span = Math.max(1, i1 - i0);
  let pos = i0;
  for (let i = 0; i < span; i++) {
    const u = i / span;
    const rate = Math.max(0.02, rateFn ? rateFn(u) : startRate + (endRate - startRate) * u);
    const idx = Math.min(L.length - 1, Math.max(0, pos));
    const j = Math.floor(idx), next = Math.min(L.length - 1, j + 1), f = idx - j;
    outL[i0 + i] = L[j] + (L[next] - L[j]) * f;
    outR[i0 + i] = R[j] + (R[next] - R[j]) * f;
    pos += rate;
  }
  return [outL, outR];
}

// Gate an entire stereo Track (including reverb tails) cleanly down to floorDb over given windows.
export function gateTrack(track, windows = [], { floorDb = -40, fade = 0.04, sr = RATE } = {}) {
  if (!Array.isArray(windows) || !windows.length) return track;
  const floor = floorDb <= -90 ? 0 : undb(floorDb);
  const fadeN = Math.max(1, Math.round(fade * sr));
  for (const win of windows) {
    const from = Array.isArray(win) ? win[0] : win.from;
    const to = Array.isArray(win) ? win[1] : win.to;
    const localFloor = win?.floorDb != null ? (win.floorDb <= -90 ? 0 : undb(win.floorDb)) : floor;
    const a = Math.max(0, Math.round(from * sr));
    const b = Math.min(track.n, Math.round(to * sr));
    for (let i = a; i < b; i++) {
      const envIn = i - a < fadeN ? (i - a) / fadeN : 1;
      const envOut = b - 1 - i < fadeN ? (b - 1 - i) / fadeN : 1;
      const depth = Math.min(envIn, envOut);
      const gain = 1 - depth * (1 - localFloor);
      track.L[i] *= gain;
      track.R[i] *= gain;
    }
  }
  return track;
}
