import { existsSync, mkdirSync, readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { basename, extname, join, relative, resolve } from 'node:path';
import { musicMap } from './music-map.js';
import { OmError } from './project.js';

const AUDIO_EXT = new Set(['.mp3', '.wav', '.flac', '.ogg', '.m4a']);
const DEFAULT_CATEGORIES = ['tech-groove', 'minimal-pulse', 'cinematic-drop'];
const POOL_README = `Curated local music pool for onecut.

Drop cleared / CC0 or licensed instrumental tracks into category folders:
  tech-groove/      tight percussive grooves for live UI & developer launches
  minimal-pulse/    sparse ambient/plucked beds with clear silent pockets
  cinematic-drop/   tracks with strong breakdown -> drop energy shifts

Run \`om music-pool --map\` to inspect BPM, keys, drop peaks and built-in breaks.
`;

const r3 = (x) => Math.round(x * 1000) / 1000;

export const defaultPoolDir = () =>
  process.env.OM_MUSIC_POOL || join(process.env.OM_HOME || join(homedir(), '.onecut'), 'music');

function collectTracks(root, current = root, out = []) {
  for (const entry of readdirSync(current, { withFileTypes: true })) {
    const full = join(current, entry.name);
    if (entry.isDirectory()) collectTracks(root, full, out);
    else if (entry.isFile() && AUDIO_EXT.has(extname(entry.name).toLowerCase())) {
      const relPath = relative(root, full).replace(/\\/g, '/');
      const parts = relPath.split('/');
      const stat = statSync(full);
      out.push({
        file: full,
        name: entry.name,
        relPath,
        category: parts.length > 1 ? parts[0] : 'root',
        bytes: stat.size,
        mtimeMs: Math.round(stat.mtimeMs),
      });
    }
  }
  return out.sort((a, b) => a.relPath.localeCompare(b.relPath));
}

function readCache(file) {
  if (!existsSync(file)) return {};
  try { return JSON.parse(readFileSync(file, 'utf8')) || {}; } catch { return {}; }
}

export function scanMusicPool(dir = defaultPoolDir(), { init = false, map = false, bars = 64 } = {}) {
  const root = resolve(dir);
  if (init) {
    mkdirSync(root, { recursive: true });
    for (const sub of DEFAULT_CATEGORIES) mkdirSync(join(root, sub), { recursive: true });
    const readme = join(root, 'README.txt');
    if (!existsSync(readme)) writeFileSync(readme, POOL_README, 'utf8');
  }
  if (!existsSync(root)) {
    return { dir: root, exists: false, initialized: false, tracks: [] };
  }
  if (!statSync(root).isDirectory()) throw new OmError(`music pool path is not a directory: ${root}`);

  const rawTracks = collectTracks(root);
  const cacheFile = join(root, '.music-map-cache.json');
  const cache = map ? readCache(cacheFile) : {};
  let cacheDirty = false;

  const tracks = rawTracks.map((t) => {
    const item = { file: t.file, name: t.name, relPath: t.relPath, category: t.category, bytes: t.bytes };
    if (!map) return item;
    const key = t.relPath;
    const cached = cache[key];
    let analysis;
    if (cached && cached.bytes === t.bytes && cached.mtimeMs === t.mtimeMs && cached.bars === bars && cached.analysis) {
      analysis = cached.analysis;
    } else {
      try {
        const m = musicMap(t.file, { bars });
        analysis = {
          durationSec: m.durationSec,
          bpm: m.bpm,
          beat0: m.beat0,
          barSec: m.barSec,
          key: m.key,
          firstFullBar: m.firstFullBar,
          heaviest8Bars: m.heaviest8Bars,
          dropAtSec: m.beat0 != null && m.barSec != null && m.heaviest8Bars != null ? r3(m.beat0 + m.heaviest8Bars * m.barSec) : null,
          breaks: m.breaks,
          dropouts: m.dropouts,
        };
        cache[key] = { bytes: t.bytes, mtimeMs: t.mtimeMs, bars, analysis };
        cacheDirty = true;
      } catch (e) {
        return { ...item, error: e.message };
      }
    }
    return { ...item, ...analysis };
  });

  if (map && cacheDirty) {
    try { writeFileSync(cacheFile, JSON.stringify(cache, null, 2) + '\n', 'utf8'); } catch { /* read-only dir safe */ }
  }
  return { dir: root, exists: true, initialized: !!init, tracks };
}

export function musicPoolReport(result) {
  if (!result.exists) {
    return `music-pool  not initialized at ${result.dir}\n            run \`om music-pool --init\` then drop .mp3/.wav instrumentals inside category folders`;
  }
  const lines = [`music-pool  ${result.dir} (${result.tracks.length} track${result.tracks.length === 1 ? '' : 's'})`];
  if (!result.tracks.length) {
    lines.push('            empty — add cleared/CC0 or licensed instrumentals under tech-groove/, minimal-pulse/, cinematic-drop/');
    return lines.join('\n');
  }
  for (const t of result.tracks) {
    if (t.error) {
      lines.push(`  [${t.category}] ${t.name}  (map error: ${t.error})`);
    } else if (t.bpm != null || t.durationSec != null) {
      const drop = t.dropAtSec != null ? `drop@${t.dropAtSec}s (bar ${t.heaviest8Bars})` : 'drop —';
      const gaps = t.dropouts?.length ? ` · gaps ${t.dropouts.map(([a, b]) => `${a}–${b}s`).join(',')}` : '';
      lines.push(`  [${t.category}] ${t.name}  ${t.durationSec}s · ${t.bpm ?? '—'} BPM · ${t.key ?? '—'} · ${drop}${gaps}`);
    } else {
      lines.push(`  [${t.category}] ${t.relPath}  (${Math.max(1, Math.round(t.bytes / 1024))} KB)`);
    }
  }
  return lines.join('\n');
}
