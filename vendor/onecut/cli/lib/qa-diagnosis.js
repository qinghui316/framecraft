// Automated judgement-note diagnosis for om qa results. Maps telemetry metrics to
// actionable root causes and fix patterns documented in references/judgement-notes.md.

export function diagnoseQa(r) {
  if (!r || typeof r !== 'object') return [];
  const items = [];

  if (r.firstFrame?.empty) {
    const at = r.firstFrame.contentAt != null ? `0.00–${r.firstFrame.contentAt}s` : '0.00s';
    items.push({
      id: 'JN-01',
      severity: 'fail',
      title: 'Empty poster frame 0',
      at,
      why: 'Frame 0 renders blank or near-empty, so social feeds, studio thumbs and GIF covers open on dead space.',
      fix: 'Start with the primary UI or subject already in frame (or mid-entry), rather than fading in from a blank ground.',
      ref: 'judgement-notes.md#jn-01',
    });
  }

  if (r.opening?.flat) {
    const stillAt = r.opening.still?.map((x) => `${x.from}–${x.to}s`).join(', ');
    items.push({
      id: 'JN-02',
      severity: 'fail',
      title: 'Flat opening in first 5s',
      at: stillAt || '0.00–5.00s',
      why: `Peak energy in the opening 5s is ${r.opening.peak}${stillAt ? ` with stillness at ${stillAt}` : ''}, reading like a calm slide.`,
      fix: 'Open on a real move (whip, zoomThrough or physical hit) before 1.5s and land a decisive beat within 5s.',
      ref: 'judgement-notes.md#jn-02',
    });
  }

  const boundaries = r.continuity?.boundaries || [];
  const bare = boundaries.filter((b) => b.kind === 'bare');
  const anchored = boundaries.filter((b) => b.kind === 'anchored');
  if ((r.continuity?.carryScore != null && r.continuity.carryScore < 0.7) || bare.length > 0) {
    const score = r.continuity?.carryScore;
    const spots = [...bare, ...anchored].slice(0, 6).map((b) => `${b.at}s(${b.label}:${b.kind})`).join(', ');
    items.push({
      id: 'JN-03',
      severity: (score != null && score < 0.5) || bare.length > 0 ? 'fail' : 'warn',
      title: 'Slideshow cut without visual carry',
      at: spots || 'scene boundaries',
      why: `Continuity score ${score ?? '?'} (${bare.length} bare, ${anchored.length} anchored) — adjacent shots replace each other instead of growing out of a shared element.`,
      fix: 'Keep at least one tracked [data-om-id] or OM.region subject visible and transforming across each scene boundary (morphRect, hop, iris or OM.operator whip).',
      ref: 'judgement-notes.md#jn-03',
    });
  }

  if (r.readWindows?.status === 'fail') {
    const spans = (r.readWindows.windows || [])
      .flatMap((w) => (w.pulses || []).filter((p) => p.status === 'fail').map((p) => `${p.from}–${p.to}s`))
      .join(', ');
    items.push({
      id: 'JN-04',
      severity: 'fail',
      title: 'Movement during reading window',
      at: spans || 'declared read window',
      why: 'Sustained pixel drift or animated background inside a reading window blurs text and tires the eye.',
      fix: 'Use OM.operator({ mode: "read" }) to lock camera speed strictly to 0, or exclude an intentional <video> area via live: [x,y,w,h].',
      ref: 'judgement-notes.md#jn-04',
    });
  }

  if (r.cadence?.status === 'warn') {
    items.push({
      id: 'JN-05',
      severity: 'warn',
      title: 'Uniform slideshow cadence',
      at: `${r.cadence.shots} shots (CV ${r.cadence.cv})`,
      why: `Shot lengths (${(r.cadence.durations || []).join(', ')}s) are too even (CV < 0.25), making transitions feel mechanical.`,
      fix: 'Vary shot durations by >= 4x (mix quick 0.4–0.6s impacts/flips with 2.0–3.2s reading holds).',
      ref: 'judgement-notes.md#jn-05',
    });
  }

  if (r.curves?.status === 'fail') {
    items.push({
      id: 'JN-06',
      severity: 'fail',
      title: 'Fast travel without shutter blur',
      at: `peak ${r.curves.peakPxPerFrame} px/frame`,
      why: 'Subject displacement exceeds 80 px/frame on sharp single-sample captures, causing stroboscopic judder.',
      fix: 'Render with `om render --blur` and wire `window.__omMotion = op.bind(root)` so fast beats trigger adaptive 180° shutter integration.',
      ref: 'judgement-notes.md#jn-06',
    });
  }

  if (r.framingVariety?.staticBoxTrap) {
    items.push({
      id: 'JN-07',
      severity: 'fail',
      title: 'Static box framing trap',
      at: `${r.framingVariety.areaRatio}x area / ${Math.round(r.framingVariety.centerTravel * 100)}% travel`,
      why: 'The main subject sits locked in nearly the same screen rectangle for too long without scale or shot-size change.',
      fix: 'Drive framing with OM.operator using margin/zoom shifts (1.0x -> 1.8x) or hand off to a full-frame title beat.',
      ref: 'judgement-notes.md#jn-07',
    });
  }

  if (r.pops?.length > 0) {
    items.push({
      id: 'JN-08',
      severity: 'fail',
      title: 'Single-frame visual pop',
      at: r.pops.slice(0, 8).map((p) => `${p.at}s`).join(', '),
      why: 'An element flashed in/out for a single frame (often GSAP fromTo immediateRender or off-by-one boundary toggle).',
      fix: 'Inspect frames with `om look --at <sec>`, pass `immediateRender: false`, or compute visibility purely from `t`.',
      ref: 'judgement-notes.md#jn-08',
    });
  }

  if (r.continuity?.inframe?.length > 0) {
    items.push({
      id: 'JN-09',
      severity: 'fail',
      title: 'Tracked subject clipped outside frame',
      at: r.continuity.inframe.map((f) => `${f.at}s(${f.id})`).join(', '),
      why: 'A `[data-om-inframe]` element left or clipped the viewport edge while declared visible.',
      fix: 'Increase `margin` in OM.operator or widen `zoomBounds` lower bound so framing keeps the whole element inside safe bounds.',
      ref: 'judgement-notes.md#jn-09',
    });
  }

  if (r.flatFilm) {
    items.push({
      id: 'JN-10',
      severity: 'fail',
      title: 'Overall film motion too flat',
      at: `mean ${r.motion?.mean ?? 0}`,
      why: 'Sustained low frame difference across the full runtime makes the deliverable read as a static deck.',
      fix: 'Add parallax planes, kinetic type climax (`titleFlip`), or scale transitions across beats.',
      ref: 'judgement-notes.md#jn-10',
    });
  }

  return items;
}

export function formatDiagnosis(items) {
  if (!items?.length) return [];
  const lines = ['Judgement / Fix hints:'];
  for (const item of items) {
    const badge = item.severity === 'fail' ? '✗' : '!';
    lines.push(`  ${badge} [${item.id}] ${item.title} @ ${item.at} — ${item.fix} (${item.ref})`);
  }
  return lines;
}
