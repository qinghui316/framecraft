import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { openLocalFilm } from './capture.js';
import { OmError } from './project.js';
import { runPython } from './python.js';

const PKG = fileURLToPath(new URL('../..', import.meta.url));
const PAGE = join(PKG, 'gallery', 'gallery.html');
const COMPOSE = join(dirname(fileURLToPath(import.meta.url)), 'gallery_sheet.py');
const SHOT_FRACTIONS = [.08, .25, .41, .58, .75, .94];

export async function gallery({ only, fps = 60, out = 'gallery-sheets' } = {}) {
  fps = Number(fps);
  if (!Number.isSafeInteger(fps) || fps <= 0) throw new OmError('--fps needs a positive integer');
  const requested = only?.split(',').map((name) => name.trim());
  const destination = resolve(out);
  const scratch = mkdtempSync(join(tmpdir(), 'om-gallery-'));
  try {
    const film = await openLocalFilm(`${PAGE}?capture`, { size: [1920, 1080], scale: 1 / 3 });
    const manifest = { fps, out: destination, demos: [] };
    try {
      const catalog = await film.evaluate('window.__demos');
      if (!Array.isArray(catalog)) throw new OmError('the motion gallery did not load its demos');
      const unknown = requested?.filter((name) => !catalog.some((demo) => demo.name === name));
      if (unknown?.length) throw new OmError(`unknown gallery demos: ${unknown.map((name) => name || '(empty)').join(', ')}`);
      for (const { name, group, dur, shots } of catalog) {
        if (requested && !requested.includes(name)) continue;
        const tracks = await film.evaluate(`(() => {
          if (!selectDemo(${JSON.stringify(name)})) throw Error('demo not found');
          return Array.from({ length: ${Math.floor(dur * fps) + 1} }, (_, i) => window.__track(i / ${fps}));
        })()`);
        const frames = [];
        for (const [i, t] of (shots ?? SHOT_FRACTIONS.map((f) => f * dur)).entries()) {
          await film.seek(t);
          const file = join(scratch, `${name}-${i}.png`);
          writeFileSync(file, await film.shot({ format: 'png' }));
          frames.push({ t, file });
        }
        manifest.demos.push({ name, group, dur, tracks, frames });
      }
      if (film.errors.length) throw new OmError(`gallery page errors:\n  ${film.errors.join('\n  ')}`);
    } finally {
      await film.close();
    }
    const job = join(scratch, 'sheets.json');
    writeFileSync(job, JSON.stringify(manifest), 'utf8');
    const demos = JSON.parse(await runPython('om gallery', 'PIL', 'Pillow', COMPOSE, [job]));
    return { out: destination, fps, demos };
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }
}

export function galleryReport({ out, fps, demos }) {
  return [
    ...demos.map(({ name, peak, moves }) =>
      `${name}  ${peak.toFixed(1)} px/frame @${fps}${moves.length ? `  longest move t80 ${moves[0].t80.toFixed(2)}` : ''}`),
    `${demos.length} sheets in ${out}`,
  ].join('\n');
}
