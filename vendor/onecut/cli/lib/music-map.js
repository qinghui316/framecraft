import { spawnSync } from 'node:child_process';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { OmError } from './project.js';
import { findPython } from './python.js';

const ANALYZER = fileURLToPath(new URL('./music_map.py', import.meta.url));

export function musicMap(track, { bpm, bars = 64, click } = {}) {
  if (bpm != null && !(Number.isFinite(Number(bpm)) && Number(bpm) > 0)) throw new OmError('--bpm must be a positive number');
  if (!Number.isInteger(Number(bars)) || Number(bars) < 1) throw new OmError('--bars must be a positive integer');
  const [command, prefix] = findPython('music-map', 'numpy, scipy', 'numpy scipy');
  const args = [...prefix, '-X', 'utf8', ANALYZER, '--bars', String(bars)];
  if (bpm != null) args.push('--bpm', String(bpm));
  if (click != null) args.push('--click', resolve(click));
  const result = spawnSync(command, [...args, '--', resolve(track)], { encoding: 'utf8', maxBuffer: 16 << 20, windowsHide: true });
  if (result.status !== 0) throw new OmError(`music-map: ${result.error?.message || result.stderr.trim() || 'analysis failed'}`);
  return JSON.parse(result.stdout);
}

export function musicMapReport(map) {
  const { bpm, beat0, beat0Low, lowOffsetMs, phaseWarning, barSec, firstFullBar, heaviest8Bars, key, bars, breaks, dropouts, click } = map;
  return [
    `${map.file}  ${map.durationSec}s  ${bpm == null ? 'no regular beat detected' : `${bpm} BPM, beat 0 at ${beat0}s, ${barSec}s per bar`}`,
    `First full bar ${firstFullBar ?? '—'} · heaviest section starts at bar ${heaviest8Bars ?? '—'} · key ${key ?? '—'}`,
    ...(beat0Low == null ? [] : [`Low-band beat 0 at ${beat0Low}s (${lowOffsetMs} ms)${phaseWarning ? ' — compare the grids with --click' : ''}`]),
    `Break bars ${breaks.join(', ') || '—'} · dropouts ${dropouts.map(([from, to]) => `${from}–${to}s`).join(', ') || '—'}`,
    ...(bars.length ? ['Bar     Level    Sub    Hats (dBFS)', ...bars.map(({ bar, levelDb, subDb, hatsDb }) =>
      [bar, levelDb, subDb, hatsDb].map((value) => String(value).padStart(7)).join(''))] : []),
    ...(click ? [`Click tracks  ${click.full}  ${click.low}`] : []),
  ].join('\n');
}
