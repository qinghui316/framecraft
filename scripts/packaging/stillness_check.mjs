#!/usr/bin/env node
/* SPDX-License-Identifier: MIT
 * Adapted from Table-VideoSOP/scripts/stillness.mjs (MIT).
 * Copyright (c) 2026 一只桌子
 *
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 *
 * The above copyright notice and this permission notice shall be included in all
 * copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 * SOFTWARE.
 */

import {spawn, spawnSync} from 'node:child_process';
import {mkdir, readFile, stat, writeFile} from 'node:fs/promises';
import path from 'node:path';
import {parseArgs} from 'node:util';

const MOTION = {fps: 30, width: 480, height: 270, pixelDelta: 6, stillArea: 0.005, maxRatio: 0.5, maxSec: 2};
const COMPOSITION = {fps: 10, width: 32, height: 18, cellDelta: 8, changedArea: 0.03, holdSec: 2, maxShare: 0.2, maxSec: 4};
const CUT = {width: 240, height: 136, edgeDelta: 16, bottomBand: 0.15, maxKept: 0.3,
  minChanged: 0.05, spikeRatio: 4, noiseFloor: 0.005, neighborFrames: 4, toleranceFrames: 2};
const HELP = 'node stillness_check.mjs --video <mp4> [--reading "1.5-3.2,8.0-10.0"] [--cut "15.0,42.5"] [--manifest <json>] [--out <dir>] [--json]';
const round = (n, digits = 3) => Number(n.toFixed(digits));

function readingWindows(value) {
  return value.split(',').map(span => {
    const match = span.trim().match(/^(\d+(?:\.\d+)?|\.\d+)\s*-\s*(\d+(?:\.\d+)?|\.\d+)$/);
    if (!match) throw new Error(`Invalid reading window ${JSON.stringify(span)}. Use start-end in seconds.`);
    const start = Number(match[1]);
    const end = Number(match[2]);
    if (!Number.isFinite(end) || end <= start) throw new Error(`Invalid reading window ${JSON.stringify(span)}.`);
    return {start, end};
  });
}

function cutTimes(value) {
  return value.split(',').map(item => {
    const t = Number(item);
    if (!item.trim() || !Number.isFinite(t) || t < 0) throw new Error(`Invalid cut time ${JSON.stringify(item)}.`);
    return t;
  });
}

function findFFmpeg() {
  const options = {windowsHide: true, encoding: 'utf8'};
  if (spawnSync('ffmpeg', ['-version'], options).status === 0) return 'ffmpeg';
  // Same installed imageio-ffmpeg fallback as _common.py.
  const python = 'import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())';
  for (const [exe, ...args] of [['python'], ['python3'], ['py', '-3']]) {
    const probe = spawnSync(exe, [...args, '-B', '-X', 'utf8', '-c', python], options);
    const ffmpeg = probe.stdout?.trim();
    if (probe.status === 0 && ffmpeg && spawnSync(ffmpeg, ['-version'], options).status === 0) return ffmpeg;
  }
  throw new Error('FFmpeg was not found on PATH or through an installed imageio-ffmpeg.');
}

function decodeArgs(video) {
  return ['-hide_banner', '-nostdin', '-v', 'error', '-xerror', '-protocol_whitelist', 'file,pipe',
    '-filter_threads', '2', '-i', video, '-map', '0:v:0', '-an', '-sn', '-dn'];
}

const scale = ({width, height}) => `scale=${width}:${height}:flags=area:out_range=full`;

function measureFrameChanges(ffmpeg, video) {
  // Keep the binary luma mask in YUV through signalstats to preserve the 0–255 range.
  const filter = [`fps=${MOTION.fps}`, scale(MOTION), 'format=yuv420p', 'tblend=all_mode=difference',
    `lut=y=if(gt(val\\,${MOTION.pixelDelta})\\,255\\,0)`,
    'signalstats', 'metadata=print:key=lavfi.signalstats.YAVG:file=-'].join(',');
  const run = spawnSync(ffmpeg, [...decodeArgs(video), '-vf', filter, '-f', 'null', '-'],
    {windowsHide: true, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024});
  if (run.error || run.status !== 0) throw new Error(run.error?.message || `FFmpeg exited ${run.status}: ${run.stderr.trim()}`);
  const changes = Array.from(run.stdout.matchAll(/lavfi\.signalstats\.YAVG=([\d.]+)/g), match => Number(match[1]) / 255);
  if (!changes.length) throw new Error('Fewer than two 30fps frames could be decoded.');
  return [0, ...changes];
}

/** Stream gray frames and reuse one buffer, including when a frame spans pipe chunks. */
async function readGray(ffmpeg, video, size, fps, consume) {
  const frame = Buffer.alloc(size.width * size.height);
  const filter = `fps=${fps},${scale(size)},format=gray`;
  const process = spawn(ffmpeg, [...decodeArgs(video), '-vf', filter, '-c:v', 'rawvideo', '-threads:v', '1', '-f', 'rawvideo', 'pipe:1'],
    {windowsHide: true, stdio: ['ignore', 'pipe', 'pipe']});
  let errorText = '';
  process.stderr.setEncoding('utf8');
  process.stderr.on('data', chunk => { errorText = (errorText + chunk).slice(-4000); });
  let spawnError;
  process.on('error', error => { spawnError = error; });
  const closed = new Promise(resolve => process.once('close', resolve));
  let index = 0;
  let filled = 0;
  for await (const chunk of process.stdout) {
    let offset = 0;
    while (offset < chunk.length) {
      const bytes = Math.min(frame.length - filled, chunk.length - offset);
      chunk.copy(frame, filled, offset, offset + bytes);
      filled += bytes;
      offset += bytes;
      if (filled === frame.length) {
        consume(frame, index++);
        filled = 0;
      }
    }
  }
  const code = await closed;
  if (spawnError || code !== 0) throw new Error(spawnError?.message || `FFmpeg exited ${code}: ${errorText.trim()}`);
  if (filled || !index) throw new Error(`Incomplete ${size.width}×${size.height} frame data.`);
  return index;
}

function span(start, end, fps) {
  return {start: round(start / fps), end: round(end / fps), duration: (end - start) / fps};
}

function stillnessScore(changes, isReading, failures) {
  const {fps, stillArea, maxRatio, maxSec} = MOTION;
  const runs = [];
  let start = null;
  let countedFrames = 0;
  let stillFrames = 0;
  for (let i = 1; i <= changes.length; i++) {
    const counted = i < changes.length && !isReading((i - 0.5) / fps);
    if (counted) countedFrames++;
    if (counted && changes[i] < stillArea) {
      start ??= i - 1;
      stillFrames++;
    } else if (start !== null) {
      runs.push(span(start, i - 1, fps));
      start = null;
    }
  }
  const ratio = countedFrames ? stillFrames / countedFrames : 0;
  const longestSec = runs.reduce((max, run) => Math.max(max, run.duration), 0);
  if (ratio > maxRatio) failures.push('still_frame_ratio_exceeded');
  if (longestSec > maxSec) failures.push('still_frame_run_exceeded');
  return {...MOTION, ratio: round(ratio, 6), longestSec: round(longestSec), stillFrames, countedFrames,
    exemptFrames: changes.length - 1 - countedFrames, runs: runs.filter(run => run.duration >= 0.5).map(roundSpan)};
}

const roundSpan = run => ({...run, duration: round(run.duration)});

async function compositionScore(ffmpeg, video, isReading, failures) {
  const {fps, cellDelta, changedArea, holdSec, maxShare, maxSec} = COMPOSITION;
  const holds = [];
  let anchor = null;
  let start = 0;
  let countedFrames = 0;
  let longest = 0;
  const close = end => {
    if (anchor) {
      const run = span(start, end, fps);
      if (run.duration > holdSec) holds.push(run);
      longest = Math.max(longest, run.duration);
    }
    anchor = null;
  };
  const frameCount = await readGray(ffmpeg, video, COMPOSITION, fps, (frame, i) => {
    if (isReading((i + 0.5) / fps)) {
      close(i);
      return;
    }
    countedFrames++;
    if (anchor) {
      let changed = 0;
      for (let j = 0; j < frame.length; j++) {
        if (Math.abs(frame[j] - anchor[j]) > cellDelta) changed++;
      }
      if (changed < changedArea * frame.length) return;
      close(i);
    }
    start = i;
    anchor = Buffer.from(frame);
  });
  close(frameCount);
  const countedSec = countedFrames / fps;
  const holdSeconds = holds.reduce((total, run) => total + run.duration, 0);
  const holdShare = countedSec ? holdSeconds / countedSec : 0;
  if (holdShare - maxShare > 1e-9) failures.push('composition_hold_share_exceeded');
  if (longest > maxSec) failures.push('composition_hold_run_exceeded');
  return {...COMPOSITION, countedSec, holdSeconds: round(holdSeconds), holdShare: round(holdShare, 6),
    longestHoldSec: round(longest), holds: holds.map(roundSpan)};
}

function cutCandidates(changes) {
  const candidates = [];
  for (let i = 1; i < changes.length; i++) {
    if (changes[i] < CUT.minChanged) continue;
    const adjacent = [...changes.slice(Math.max(1, i - CUT.neighborFrames), i),
      ...changes.slice(i + 1, i + 1 + CUT.neighborFrames)].sort((a, b) => a - b);
    const mid = adjacent.length >> 1;
    const median = adjacent.length ? (adjacent[mid] + adjacent[(adjacent.length - 1) >> 1]) / 2 : 0;
    if (changes[i] >= CUT.spikeRatio * (median + CUT.noiseFloor)) candidates.push(i);
  }
  return candidates;
}

const edgeRows = Math.floor(CUT.height * (1 - CUT.bottomBand));

function edges(gray) {
  const {width, edgeDelta} = CUT;
  const result = new Uint8Array(width * edgeRows);
  for (let y = 0; y < edgeRows; y++) {
    for (let x = 0; x < width; x++) {
      const i = y * width + x;
      const gx = x + 1 < width ? Math.abs(gray[i + 1] - gray[i]) : 0;
      const gy = y + 1 < edgeRows ? Math.abs(gray[i + width] - gray[i]) : 0;
      result[i] = Number(gx > edgeDelta || gy > edgeDelta);
    }
  }
  return result;
}

function edgeRetention(before, after) {
  const {width} = CUT;
  let total = 0;
  let kept = 0;
  for (let i = 0; i < before.length; i++) {
    if (!before[i]) continue;
    total++;
    const x = i % width;
    if (after[i] || (x > 0 && after[i - 1]) || (x + 1 < width && after[i + 1]) ||
        (i >= width && after[i - width]) || (i + width < after.length && after[i + width])) kept++;
  }
  // Nearly blank source frames lack enough edges to infer a lost composition.
  return total < before.length * 0.002 ? 1 : kept / total;
}

async function cutScore(ffmpeg, video, changes, registeredCuts, failures) {
  const candidates = new Set(cutCandidates(changes));
  const detections = [];
  const fps = MOTION.fps;
  if (candidates.size) {
    let previous;
    const frames = await readGray(ffmpeg, video, CUT, fps, (frame, i) => {
      if (candidates.has(i)) {
        const kept = edgeRetention(previous, edges(frame));
        if (kept < CUT.maxKept) {
          const time = i / fps;
          detections.push({t: round(time), keptPct: round(100 * kept, 3), changedPct: round(changes[i] * 100, 3),
            registered: registeredCuts.some(cut => Math.abs(time - cut) <= CUT.toleranceFrames / fps + 1e-9)});
        }
      }
      if (candidates.has(i + 1)) previous = edges(frame);
    });
    if (frames !== changes.length) throw new Error('Frame count mismatch between stillness and hard cut measurements.');
  }
  if (detections.some(cut => !cut.registered)) failures.push('unregistered_hard_cut');
  return {...CUT, fps, candidates: candidates.size, detections, registeredCuts};
}

async function main() {
  const {values: args} = parseArgs({options: {
    video: {type: 'string'}, reading: {type: 'string'}, cut: {type: 'string'}, out: {type: 'string'},
    manifest: {type: 'string'},
    json: {type: 'boolean'}, help: {type: 'boolean', short: 'h'},
  }});
  if (args.help) { console.log(HELP); return 0; }
  if (!args.video) throw new Error(`A video is required. ${HELP}`);
  const readings = args.reading === undefined ? [] : readingWindows(args.reading);
  const registeredCuts = args.cut === undefined ? [] : cutTimes(args.cut);
  if (args.manifest !== undefined) {
    const {segmentCuts} = JSON.parse((await readFile(args.manifest, 'utf8')).replace(/^\uFEFF/, ''));
    if (!Array.isArray(segmentCuts) || segmentCuts.some(t => !Number.isFinite(t) || t < 0)) {
      throw new Error('Expected a segmentCuts array of non-negative numbers in the render manifest.');
    }
    for (const time of segmentCuts) if (!registeredCuts.includes(time)) registeredCuts.push(time);
  }
  const video = path.resolve(args.video);
  if (!(await stat(video)).isFile()) throw new Error(`Video is not a file: ${video}`);
  const ffmpeg = findFFmpeg();
  const isReading = t => readings.some(({start, end}) => t >= start && t < end);
  const failures = [];
  const changes = measureFrameChanges(ffmpeg, video);
  const stillness = stillnessScore(changes, isReading, failures);
  const composition = await compositionScore(ffmpeg, video, isReading, failures);
  const hardCuts = await cutScore(ffmpeg, video, changes, registeredCuts, failures);
  const report = {ok: !failures.length, video, duration: round(changes.length / MOTION.fps), readings,
    stillness, composition, hardCuts, failures};
  const json = JSON.stringify(report, null, 2);
  if (args.out !== undefined) {
    await mkdir(args.out, {recursive: true});
    await writeFile(path.join(args.out, 'stillness.json'), `${json}\n`, {encoding: 'utf8', flag: 'wx'});
  }
  if (args.json) console.log(json);
  else {
    console.log(`${report.ok ? 'PASS' : 'FAIL'} | still frames ${(100 * stillness.ratio).toFixed(1)}%` +
      `, longest ${stillness.longestSec}s | composition holds ${(100 * composition.holdShare).toFixed(1)}%` +
      `, longest ${composition.longestHoldSec}s | hard cuts ${hardCuts.detections.length}`);
    if (failures.length) console.log(failures.join(', '));
  }
  return report.ok ? 0 : 2;
}

try {
  process.exitCode = await main();
} catch (error) {
  if (process.argv.includes('--json')) {
    console.log(JSON.stringify({ok: false, stillness: null, composition: null, hardCuts: null,
      failures: ['stillness_measurement_error'], error: error.message}));
  } else console.error(error.message);
  process.exitCode = 1;
}
