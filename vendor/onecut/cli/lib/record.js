import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { runPython } from './python.js';

const SCRIPT = fileURLToPath(new URL('./record_footage.py', import.meta.url));
export const RECORD_USAGE = 'usage: om record <config.json> [--out footage/] [--json] (requires Playwright Chromium, Pillow and FFmpeg)';

export async function record(config, { out = 'footage' } = {}) {
  const stdout = await runPython('record', 'playwright, PIL', 'playwright Pillow', SCRIPT,
    ['--out', resolve(out), '--', resolve(config)]);
  return JSON.parse(stdout);
}

export function recordReport({ out, info }) {
  return [out, ...Object.entries(info).map(([name, { n, mark }]) =>
    `  ${name}.webm    ${n} frames, ${mark == null ? 'marker missing' : `marker at frame ${mark}`}`)].join('\n');
}
