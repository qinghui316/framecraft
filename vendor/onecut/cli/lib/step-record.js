import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { OmError } from './project.js';
import { runPython } from './python.js';

const SCRIPT = fileURLToPath(new URL('./step_record.py', import.meta.url));
export const STEP_RECORD_USAGE = [
  'usage: om step-record <url|file> --out <dir> --dur <sec> [--t0 0] [--fps 30] [--sub 4] [--shutter 0.5]',
  '                      [--width 1440] [--height 1080] [--dpr 1] [--readback canvas|screenshot] [--sel canvas]',
  '                      [--wait expr] [--settle sec] [--setup js] [--mp4 out.mp4] [--gpu|--no-gpu]',
  'requires Playwright Chromium, Pillow and NumPy (FFmpeg for --mp4)',
].join('\n');

export function stepRecord(source, flags) {
  const args = [];
  for (const key of ['out', 'dur', 't0', 'fps', 'sub', 'shutter', 'width', 'height', 'dpr',
    'readback', 'sel', 'wait', 'settle', 'setup', 'mp4']) {
    const value = flags[key];
    if (value === undefined) continue;
    if (typeof value !== 'string' || value === '') throw new OmError(`--${key} needs a value`);
    args.push(`--${key}=${key === 'out' || key === 'mp4' ? resolve(value) : value}`);
  }
  for (const key of ['gpu', 'no-gpu']) {
    if (flags[key] === undefined) continue;
    if (flags[key] !== true) throw new OmError(`--${key} does not take a value`);
    args.push(`--${key}`);
  }
  return runPython('step-record', 'playwright, PIL, numpy', 'playwright Pillow numpy', SCRIPT, [...args, '--', source]);
}
