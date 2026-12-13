import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { hasAudio } from './audio.js';
import { musicMap } from './music-map.js';
import { defaultPoolDir, scanMusicPool } from './music-pool.js';
import { OmError } from './project.js';
import { findPython } from './python.js';

const r2 = (x) => (Number.isFinite(x) ? Math.round(x * 100) / 100 : null);
const r3 = (x) => (Number.isFinite(x) ? Math.round(x * 1000) / 1000 : null);

function probeDuration(file) {
  const r = spawnSync('ffprobe', [
    '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', file,
  ], { encoding: 'utf8', windowsHide: true });
  if (r.status !== 0) throw new OmError(`music-id: cannot probe ${file}: ${(r.stderr || '').trim() || 'ffprobe failed'}`);
  const dur = Number.parseFloat(String(r.stdout || '').trim());
  if (!Number.isFinite(dur) || dur <= 0) throw new OmError(`music-id: invalid audio duration for ${file}`);
  return dur;
}

function median(values) {
  const clean = values.filter((v) => Number.isFinite(v)).sort((a, b) => a - b);
  if (!clean.length) return null;
  const mid = Math.floor(clean.length / 2);
  return clean.length % 2 ? clean[mid] : (clean[mid - 1] + clean[mid]) / 2;
}

function mean(values) {
  const clean = values.filter((v) => Number.isFinite(v));
  return clean.length ? clean.reduce((a, b) => a + b, 0) / clean.length : null;
}

function modeString(values) {
  const counts = new Map();
  for (const v of values) {
    if (!v) continue;
    counts.set(v, (counts.get(v) || 0) + 1);
  }
  return [...counts.entries()].sort((a, b) => b[1] - a[1])[0]?.[0] ?? null;
}

function sliceStarts(duration, every) {
  const starts = [0];
  for (let t = every; t < Math.max(0.5, duration - 1.5) && starts.length < 12; t += every) {
    starts.push(r2(t));
  }
  return starts;
}

function extractSlice(inputFile, outFile, startSec, clipDur) {
  const r = spawnSync('ffmpeg', [
    '-v', 'error', '-y', '-ss', String(startSec), '-t', String(clipDur),
    '-i', inputFile, '-vn', '-ac', '1', '-ar', '44100', '-c:a', 'pcm_s16le', outFile,
  ], { encoding: 'utf8', windowsHide: true, maxBuffer: 16 << 20 });
  if (r.status !== 0 || !existsSync(outFile)) {
    throw new OmError(`music-id: ffmpeg slice failed at ${startSec}s: ${(r.stderr || '').trim() || 'unknown error'}`);
  }
}

function scorePoolTrack(track, profile) {
  let score = 0;
  const reasons = [];
  if (profile.bpm != null && track.bpm != null) {
    const direct = Math.abs(track.bpm - profile.bpm);
    const half = Math.abs(track.bpm * 2 - profile.bpm);
    const double = Math.abs(track.bpm - profile.bpm * 2);
    const best = Math.min(direct, half + 4, double + 4);
    const tempoScore = Math.max(0, 75 * (1 - Math.min(1, best / Math.max(12, profile.bpm * 0.25))));
    score += tempoScore;
    if (direct <= 4) reasons.push('exact BPM match');
    else if (best <= 8) reasons.push('close tempo fit');
  } else if (track.bpm != null) {
    score += 35;
  }

  if (profile.key && track.key && profile.key === track.key) {
    score += 15;
    reasons.push('same key');
  } else if (profile.key && track.key && profile.key.split(' ')[0] === track.key.split(' ')[0]) {
    score += 8;
    reasons.push('same root');
  }

  if ((track.dropAtSec != null) || (track.dropouts?.length)) {
    score += 10;
    if (track.dropouts?.length) reasons.push('has clean break');
  }

  const suggestedStartSec = track.dropAtSec ?? (
    track.firstFullBar != null && track.beat0 != null && track.barSec != null
      ? r3(track.beat0 + track.firstFullBar * track.barSec)
      : 0
  );

  return {
    file: track.file,
    relPath: track.relPath,
    category: track.category,
    bpm: track.bpm ?? null,
    key: track.key ?? null,
    durationSec: track.durationSec ?? null,
    suggestedStartSec,
    dropouts: track.dropouts ?? [],
    score: Math.round(score),
    reasons,
  };
}

const SHAZAM_PROBE = `import asyncio, json, sys
from shazamio import Shazam
async def run(files):
    shazam = Shazam()
    out = []
    for f in files:
        res = await shazam.recognize(f)
        track = res.get("track") or {}
        if track:
            out.append({"file": f, "title": track.get("title"), "artist": track.get("subtitle")})
    print(json.dumps(out))
asyncio.run(run(sys.argv[1:]))`;

async function tryOnlineLookup(sliceFiles) {
  const sample = sliceFiles.slice(0, 3);
  const token = process.env.AUDD_API_TOKEN;
  if (token) {
    const matches = [];
    for (const slice of sample) {
      try {
        const form = new FormData();
        form.append('api_token', token);
        form.append('file', new Blob([readFileSync(slice)]), 'slice.wav');
        const res = await fetch('https://api.audd.io/', { method: 'POST', body: form });
        if (!res.ok) continue;
        const body = await res.json();
        if (body?.status === 'success' && body.result) {
          matches.push({ title: body.result.title, artist: body.result.artist, album: body.result.album ?? null });
        }
      } catch { /* graceful fallback below */ }
    }
    return {
      attempted: true,
      provider: 'audd',
      matches,
      note: matches.length ? null : 'AudD returned no fingerprint match on sampled slices; using offline pool matches.',
    };
  }

  let py = null;
  try { py = findPython('music-id --online', 'shazamio', 'shazamio'); } catch { py = null; }
  if (py) {
    const [cmd, prefix] = py;
    const r = spawnSync(cmd, [...prefix, '-X', 'utf8', '-c', SHAZAM_PROBE, ...sample], {
      encoding: 'utf8', timeout: 30_000, windowsHide: true,
    });
    if (r.status === 0) {
      try {
        const matches = JSON.parse(r.stdout || '[]');
        return {
          attempted: true,
          provider: 'shazamio',
          matches,
          note: matches.length ? null : 'shazamio returned no fingerprint match on sampled slices; using offline pool matches.',
        };
      } catch { /* fall through */ }
    }
    return {
      attempted: true,
      provider: 'shazamio',
      matches: [],
      note: `shazamio lookup could not complete (${(r.stderr || '').trim().split('\n').pop() || 'network/decoder error'}); using offline analysis.`,
    };
  }

  return {
    attempted: true,
    provider: 'none',
    matches: [],
    note: 'Online lookup skipped: neither Python `shazamio` nor `AUDD_API_TOKEN` is configured. Showing offline BPM/key & ~/.onecut/music matches.',
  };
}

export async function identifyMusic(inputFile, {
  every = 12,
  clipDur = 10,
  pool = defaultPoolDir(),
  online = false,
  out = null,
} = {}) {
  const source = resolve(inputFile);
  if (!existsSync(source)) throw new OmError(`music-id: file not found: ${source}`);
  const stepSec = Number(every);
  const windowSec = Number(clipDur);
  if (!Number.isFinite(stepSec) || stepSec <= 0) throw new OmError('--every must be a positive number of seconds');
  if (!Number.isFinite(windowSec) || windowSec <= 0) throw new OmError('--clip must be a positive number of seconds');
  if (!hasAudio(source)) throw new OmError(`music-id: ${source} has no audio stream`);

  const durationSec = r2(probeDuration(source));
  const starts = sliceStarts(durationSec, stepSec);
  const scratch = mkdtempSync(join(tmpdir(), 'om-music-id-'));
  const sliceFiles = [];
  const slices = [];

  try {
    for (let i = 0; i < starts.length; i++) {
      const startSec = starts[i];
      const len = r2(Math.min(windowSec, Math.max(0.5, durationSec - startSec)));
      if (len < 0.5) continue;
      const slicePath = join(scratch, `slice-${String(i).padStart(2, '0')}.wav`);
      extractSlice(source, slicePath, startSec, len);
      sliceFiles.push(slicePath);
      const mapped = musicMap(slicePath, { bars: 16 });
      slices.push({
        index: i,
        startSec,
        endSec: r2(startSec + mapped.durationSec),
        durationSec: mapped.durationSec,
        bpm: mapped.bpm,
        key: mapped.key,
        levelDb: r2(mean(mapped.bars.map((b) => b.levelDb))),
        subDb: r2(mean(mapped.bars.map((b) => b.subDb))),
        dropouts: mapped.dropouts,
      });
    }

    const profile = {
      bpm: r2(median(slices.map((s) => s.bpm))),
      key: modeString(slices.map((s) => s.key)),
      levelDb: r2(mean(slices.map((s) => s.levelDb))),
      subDb: r2(mean(slices.map((s) => s.subDb))),
    };

    const poolScan = scanMusicPool(pool, { map: true, bars: 32 });
    const matches = poolScan.tracks
      .filter((t) => !t.error)
      .map((t) => scorePoolTrack(t, profile))
      .sort((a, b) => b.score - a.score)
      .slice(0, 5);

    const onlineResult = online ? await tryOnlineLookup(sliceFiles) : { attempted: false, provider: null, matches: [], note: null };

    const result = {
      file: source,
      durationSec,
      everySec: stepSec,
      clipDurSec: windowSec,
      profile,
      slices,
      pool: { dir: poolScan.dir, exists: poolScan.exists, trackCount: poolScan.tracks.length, matches },
      online: onlineResult,
    };

    if (out) {
      const target = resolve(out);
      mkdirSync(dirname(target), { recursive: true });
      writeFileSync(target, JSON.stringify(result, null, 2) + '\n', 'utf8');
      result.out = target;
    }
    return result;
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }
}

export function musicIdReport(result) {
  const { file, durationSec, profile, slices, pool, online } = result;
  const lines = [
    `music-id   ${file} (${durationSec}s · ${slices.length} slice${slices.length === 1 ? '' : 's'})`,
    `profile    ${profile.bpm != null ? `${profile.bpm} BPM` : 'free-tempo / unmapped'} · key ${profile.key ?? '—'} · level ${profile.levelDb ?? '—'} dBFS · sub ${profile.subDb ?? '—'} dBFS`,
  ];
  for (const s of slices) {
    lines.push(`  slice ${String(s.index).padStart(2, '0')}  ${String(s.startSec).padStart(5)}–${String(s.endSec).padEnd(5)}s  ${s.bpm != null ? `${s.bpm} BPM` : '— BPM'}  ${s.key ?? '—'}  lvl ${s.levelDb ?? '—'} dB`);
  }
  if (pool.matches.length) {
    lines.push(`pool       ${pool.dir} (${pool.trackCount} tracks, top ${pool.matches.length})`);
    for (const m of pool.matches) {
      lines.push(`  ${String(m.score).padStart(3)}%  [${m.category}] ${m.relPath}  ${m.bpm ?? '—'} BPM · ${m.key ?? '—'} · cue@${m.suggestedStartSec}s${m.reasons.length ? ` (${m.reasons.join(', ')})` : ''}`);
    }
  } else {
    lines.push(`pool       ${pool.dir} (${pool.exists ? '0 matching tracks' : 'not initialized — run `om music-pool --init`'})`);
  }
  if (online?.attempted) {
    if (online.matches?.length) {
      for (const m of online.matches) lines.push(`online     [${online.provider}] ${m.artist} — ${m.title}`);
    } else if (online.note) {
      lines.push(`online     ${online.note}`);
    }
  }
  return lines.join('\n');
}
