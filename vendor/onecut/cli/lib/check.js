// om check: what can go wrong in a composition before it is rendered. Two layers:
//   source   reads index.html without a browser (milliseconds): structure, scripts that do not parse, variables,
//            files that are not there, motion that is not a function of time, layout properties being tweened
//   page     opens the film in Chrome and samples frames: page errors, length bookkeeping, text that is cut off,
//            covered or unreadable, blank first/last frames, and whether a frame depends on what was played before it
// Errors stop a render from being right; warnings are things to look at. Layout findings can be waived per element
// with data-layout-allow-occlusion, data-layout-allow-overflow and data-layout-allow-overlap.
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { isAbsolute, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';
import zlib from 'node:zlib';
import { openFilm } from './capture.js';
import { isHdr, probeVideo } from './frames.js';
import { OmError, readJson, readSource, readVariables } from './project.js';

const GENERIC = new Set(['serif', 'sans-serif', 'monospace', 'cursive', 'fantasy', 'system-ui', 'ui-sans-serif', 'ui-serif', 'ui-monospace', 'ui-rounded', '-apple-system', 'blinkmacsystemfont', 'emoji', 'math', 'fangsong', 'inherit', 'initial', 'unset', 'revert', 'none']);

export function checkSource(project) {
  const found = [];
  const { html } = readSource(project);
  const lineOf = (i) => html.slice(0, i).split('\n').length;
  const add = (level, code, message, index) => found.push({ level, code, message, ...(index != null ? { line: lineOf(index) } : {}) });
  const noComments = html.replace(/<!--[\s\S]*?-->/g, (c) => c.replace(/[^\n]/g, ' '));

  // one composition at the root
  const roots = readdirSync(project.root).filter((n) => /\.html?$/i.test(n) && statSync(join(project.root, n)).isFile() && /\sdata-composition-id\s*=/.test(readFileSync(join(project.root, n), 'utf8')));
  if (roots.length > 1) add('error', 'several-compositions', `${roots.join(', ')} are all compositions — keep one index.html at the root and move drafts into a subfolder (tools/)`);
  const root = /<[a-z][\w-]*\b[^>]*\sdata-composition-id\s*=\s*["']([^"']*)["'][^>]*>/i.exec(noComments);
  if (!root) add('error', 'no-root', 'no element with data-composition-id — the root of the film needs data-composition-id, data-width and data-height');
  else for (const a of ['width', 'height']) if (!new RegExp(`\\sdata-${a}\\s*=\\s*["']?\\d+`).test(root[0])) add('error', 'root-size', `the root element has no data-${a}`, root.index);

  // variables and what binds to them
  let vars = [];
  try { vars = readVariables(html); } catch (e) { add('error', 'variables', e.message); }
  const ids = new Set(vars.map((v) => v.id));
  vars.forEach((v, i) => { if (!v || v.id == null || !v.type) add('error', 'variables', `variable ${i + 1} needs an id and a type`); });
  for (const m of noComments.matchAll(/\sdata-var-(text|src)\s*=\s*["']([^"']+)["']/g)) if (!ids.has(m[2])) add('error', 'unknown-variable', `data-var-${m[1]}="${m[2]}" — no such variable in data-composition-variables`, m.index);

  const local = (ref) => ref && !/^(data:|blob:|https?:|about:|#|%23|mailto:|javascript:)/i.test(ref) && !/\$\{|\+/.test(ref);
  const resolveLocal = (ref) => {
    if (!local(ref)) return null;
    let clean = ref.split(/[?#]/)[0];
    try { clean = decodeURIComponent(clean); } catch { /* a literal % in the name */ }
    if (!clean) return null;
    const file = isAbsolute(clean) ? clean : resolve(project.root, clean);
    const rel = relative(project.root, file).replace(/\\/g, '/');
    return { clean, file, rel };
  };
  const isUserAsset = (rel) => !rel.startsWith('..')
    && !/^(?:vendor|node_modules)\//i.test(rel)
    && !/(?:^|\/)om-[^/]+\.js$/i.test(rel)
    && !/(?:^|\/)gsap(?:\.min)?\.js$/i.test(rel);
  const externalScripts = [];
  const externalStyles = [];
  const checkScriptCode = (code, { htmlOffset = null, rel = null } = {}) => {
    const prefix = rel ? `${rel}: ` : '';
    const lineOfCode = (idx) => code.slice(0, idx).split('\n').length;
    try {
      new vm.Script(code, { filename: rel || 'index.html', lineOffset: htmlOffset != null ? lineOf(htmlOffset) - 1 : 0 });
    } catch (e) {
      const mLine = new RegExp(`${(rel || 'index\\.html').replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}:(\\d+)`).exec(e.stack || '')?.[1];
      if (rel) add('error', 'script-syntax', `${rel}${mLine ? `:${mLine}` : ''}: a script does not parse: ${e.message}`);
      else {
        add('error', 'script-syntax', `a script does not parse: ${e.message}${mLine ? ` (line ${mLine})` : ''}`, mLine ? undefined : htmlOffset);
        if (mLine) found[found.length - 1].line = Number(mLine);
      }
    }
    const rules = [
      [/\bMath\.random\s*\(/g, 'random', 'Math.random() gives a different film every render — use OM.random(seed)'],
      [/\bDate\.now\s*\(|\bnew Date\s*\(|\bperformance\.now\s*\(/g, 'clock', 'reads the wall clock — every frame must be a function of the timeline time'],
      [/\brepeat\s*:\s*-1\b/g, 'infinite-repeat', 'repeat: -1 never ends — the timeline has no length; repeat a fixed number of times'],
      [/\brequestAnimationFrame\s*\(/g, 'raf', 'requestAnimationFrame runs on the clock, not the timeline — drive canvas drawing with OM.clock(tl, draw, duration)'],
      [/\bsetInterval\s*\(/g, 'interval', 'setInterval runs on the clock, not the timeline'],
    ];
    for (const [re, code2, msg] of rules) {
      for (const x of code.matchAll(re)) {
        const atMsg = rel ? `${prefix.slice(0, -2)}:${lineOfCode(x.index)}: ${msg}` : msg;
        add('warning', code2, atMsg, htmlOffset != null ? htmlOffset + x.index : undefined);
      }
    }
    for (const call of tweenCalls(code)) {
      const keys = [...call.text.matchAll(/(?:^|[{,]\s*)(left|top|right|bottom|width|height|margin(?:Left|Top|Right|Bottom)?|padding(?:Left|Top|Right|Bottom)?)\s*:/g)].map((k) => k[1]);
      // position tweens always have a transform equivalent; a size tween (a progress bar's width) sometimes is the intent
      for (const k of new Set(keys)) {
        const msg = `a tween animates "${k}" — animate x, y, scale${/^(width|height)$/.test(k) ? 'X/scaleY' : ''} (transforms) instead: layout motion re-flows the page every frame and jitters`;
        add(/^(width|height)$/.test(k) ? 'warning' : 'error', 'layout-motion', rel ? `${rel}:${lineOfCode(call.index)}: ${msg}` : msg, htmlOffset != null ? htmlOffset + call.index : undefined);
      }
    }
  };

  // scripts: syntax, and motion that is not a function of time
  const scripts = [...noComments.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/gi)];
  for (const m of scripts) {
    const type = (/\stype\s*=\s*["']?([^"'\s>]+)/i.exec(m[1])?.[1] || '').toLowerCase();
    const src = /\ssrc\s*=\s*["']([^"']+)["']/i.exec(m[1])?.[1];
    if (src) {
      const resolved = resolveLocal(src);
      if (resolved && isUserAsset(resolved.rel) && existsSync(resolved.file) && statSync(resolved.file).isFile()) {
        externalScripts.push({ rel: resolved.rel, code: readFileSync(resolved.file, 'utf8') });
      }
      continue;
    }
    if (!['', 'text/javascript', 'application/javascript'].includes(type)) continue; // om-score, JSON, modules
    checkScriptCode(m[2], { htmlOffset: m.index + m[0].indexOf('>') + 1 });
  }
  for (const ext of externalScripts) checkScriptCode(ext.code, { rel: ext.rel });

  for (const link of noComments.matchAll(/<link\b([^>]*)>/gi)) {
    if (!/\brel\s*=\s*["']?[^"'>]*\bstylesheet\b/i.test(link[1])) continue;
    const href = /\bhref\s*=\s*["']([^"']+)["']/i.exec(link[1])?.[1];
    const resolved = href && resolveLocal(href);
    if (resolved && isUserAsset(resolved.rel) && existsSync(resolved.file) && statSync(resolved.file).isFile()) {
      externalStyles.push({ rel: resolved.rel, css: readFileSync(resolved.file, 'utf8') });
    }
  }

  // styles: transitions the timeline cannot drive
  const checkTransitions = (cssText, { htmlOffset = null, rel = null } = {}) => {
    for (const x of cssText.matchAll(/(?:^|[;{\s])transition\s*:\s*(?!none\b)[^;}]+/g)) {
      const line = rel ? cssText.slice(0, x.index).split('\n').length : null;
      const msg = 'a CSS transition runs on the clock and a seek does not move it — tween the property on the timeline';
      add('warning', 'css-transition', rel ? `${rel}:${line}: ${msg}` : msg, htmlOffset != null ? htmlOffset + x.index : undefined);
    }
  };
  for (const m of noComments.matchAll(/<style\b[^>]*>([\s\S]*?)<\/style>/gi)) {
    checkTransitions(m[1], { htmlOffset: m.index + m[0].indexOf('>') + 1 });
  }
  for (const ext of externalStyles) checkTransitions(ext.css, { rel: ext.rel });
  checkColorDiscipline(noComments, html, project, add, externalStyles);

  // files that must be there
  const seen = new Set();
  const checkFileRefs = (source, { inHtml = false, relSource = null } = {}) => {
    const fileRefs = [
      ...(inHtml ? [...source.matchAll(/\s(?:src|href|poster)\s*=\s*["']([^"']+)["']/gi)].map((m) => [m[1], m.index]) : []),
      ...[...source.matchAll(/url\(\s*["']?([^"')]+)["']?\s*\)/gi)].map((m) => [m[1], m.index]),
    ];
    for (const [ref, i] of fileRefs) {
      if (!local(ref) || (inHtml && /<a\s[^>]*$/i.test(source.slice(Math.max(0, i - 200), i)))) continue;
      const resolved = resolveLocal(ref);
      if (!resolved || seen.has(resolved.clean)) continue;
      seen.add(resolved.clean);
      const { file, rel } = resolved;
      const atIdx = inHtml ? i : undefined;
      const loc = relSource ? `${relSource}: ` : '';
      if (rel.startsWith('..')) add('error', 'outside-project', `${loc}${ref} is outside the project folder — copy it into assets/ (an export or another machine will not have it)`, atIdx);
      else if (!existsSync(file)) add('error', 'missing-file', `${loc}${ref} does not exist`, atIdx);
    }
  };
  checkFileRefs(noComments, { inHtml: true });
  for (const ext of externalStyles) checkFileRefs(ext.css, { relSource: ext.rel });

  // media
  const idCount = new Map();
  for (const m of noComments.matchAll(/\sid\s*=\s*["']([^"']+)["']/g)) idCount.set(m[1], (idCount.get(m[1]) || 0) + 1);
  for (const [id, n] of idCount) if (n > 1 && !/\$\{/.test(id)) add('error', 'duplicate-id', `id "${id}" is used ${n} times`);
  for (const m of noComments.matchAll(/<video\b([^>]*)>/gi)) {
    if (!/\s(src|data-om-src)\s*=/.test(m[1]) && !/<source\b/i.test(noComments.slice(m.index, m.index + 400))) add('error', 'video-src', 'a <video> has no src', m.index);
    if (!/\smuted\b/.test(m[1])) add('warning', 'video-sound', 'a <video> without muted: its own sound goes into the film', m.index);
  }

  // typefaces: a family that is not shipped with the film looks different on another machine
  const cssAll = [noComments, ...externalStyles.map((s) => s.css)].join('\n');
  const faces = new Set([...cssAll.matchAll(/@font-face\s*{[^}]*font-family\s*:\s*["']?([^;"'}]+)/gi)].map((m) => m[1].trim().toLowerCase()));
  const stacks = [
    ...[...noComments.matchAll(/<style\b[^>]*>([\s\S]*?)<\/style>/gi)].flatMap((m) => [...m[1].matchAll(/font-family\s*:\s*([^;}]+)/gi)].map((x) => [x[1], m.index + m[0].indexOf('>') + 1 + x.index, null])),
    ...[...noComments.matchAll(/\sstyle\s*=\s*(["'])([\s\S]*?)\1/gi)].flatMap((m) => [...m[2].matchAll(/font-family\s*:\s*([^;]+)/gi)].map((x) => [x[1].replace(/&quot;/g, '"'), m.index, null])),
    ...externalStyles.flatMap((ext) => [...ext.css.matchAll(/font-family\s*:\s*([^;}]+)/gi)].map((x) => [x[1], undefined, ext.rel])),
  ];
  const warned = new Set();
  for (const [stack, i, rel] of stacks) {
    // the first family that is not a generic keyword is the one this machine uses; it should travel with the film
    const first = stack.split(',').map((f) => f.trim().replace(/^["']|["']$/g, '').replace(/\s*!important$/, '')).find((f) => f && !/^var\(/.test(f) && !GENERIC.has(f.toLowerCase()));
    if (!first || faces.has(first.toLowerCase()) || warned.has(first.toLowerCase())) continue;
    warned.add(first.toLowerCase());
    add('warning', 'font-not-shipped', `${rel ? `${rel}: ` : ''}font-family "${first}" has no @font-face in the film — it renders only where that font is installed (om fonts add)`, i);
  }
  // A film about a product is made of the product: its logo as a file, its real interface, its pictures. A composition
  // that loads no image, video or logo file at all drew everything itself (the grey-box UI of one-line films, 2026-10).
  const sourceAll = [html, ...externalScripts.map((s) => s.code), ...externalStyles.map((s) => s.css)].join('\n');
  const media = [...sourceAll.matchAll(/(?:src|poster|href)\s*=\s*["'`]([^"'`]+\.(?:png|jpe?g|webp|gif|svg|avif|mp4|mov|webm))|url\(\s*["']?([^"')]+\.(?:png|jpe?g|webp|gif|svg|avif))|["'`]((?:\.\/)?(?:assets|materials|media|img|images)\/[^"'`]+\.(?:png|jpe?g|webp|gif|svg|avif|mp4|mov|webm))/gi)]
    .map((m) => m[1] || m[2] || m[3]).filter((u) => u && !/^data:|vendor\/|om-/.test(u));
  const uiReplica = root && /\sdata-ui-replica(?:\s|=|>|\/)/i.test(root[0]);
  for (const m of html.matchAll(/placehold\.co|placeholder\.com|via\.placeholder|dummyimage\.com|picsum\.photos|placekitten|fakeimg\.pl|\blorem ipsum\b/gi)) add('warning', 'placeholder', `"${m[0]}" is a placeholder — use real content: the product's own images and text, a real one found online, or an openly licensed image (source in materials.md)`, m.index);
  if (!media.length) add('warning', 'no-real-material', 'the film loads no image, video or logo file — if it is about a product, it is drawing the product instead of showing it. Collect the real material first (om grab <url|folder>) and build from it: the logo file, real screenshots or recordings, a rebuild only traced over a capture (SKILL.md step 1)');
  else if (media.every((u) => /icon|logo|favicon|wordmark|avatar/i.test(u))
    && !(uiReplica && hasVisualCapture(join(project.root, 'materials')))) {
    add('warning', 'only-logo', `the only files the film loads are icons or logos (${[...new Set(media)].slice(0, 3).join(', ')}). For interactive UI, trace a capture kept in materials/ and mark the composition root with data-ui-replica. For a fixed view, frame a crop of the real product (om grab)`);
  } else if (!existsSync(join(project.root, 'materials.md'))) add('warning', 'no-materials-list', 'no materials.md — list what the film is made of and where each piece came from (om grab writes it)');
  return found;
}

function hasVisualCapture(dir) {
  let entries;
  try {
    entries = readdirSync(dir, { withFileTypes: true });
  } catch {
    return false;
  }
  return entries.some((entry) => {
    if (entry.isDirectory()) return hasVisualCapture(join(dir, entry.name));
    return entry.isFile() && /\.(?:png|jpe?g|webp|avif|mp4|mov|webm)$/i.test(entry.name);
  });
}

const CSS_COLOR = /#[0-9a-f]{3,8}(?![\w-])|\b(?:rgba?|hsla?)\([^()]*\)/gi;
const blankSource = (source) => source.replace(/[^\n]/g, ' ');

function cssColor(token) {
  let rgb;
  if (token.startsWith('#')) {
    const hex = token.slice(1);
    if (![3, 4, 6, 8].includes(hex.length)) return null;
    const digits = hex.length <= 4 ? [...hex].map((ch) => ch + ch) : hex.match(/../g);
    rgb = digits.slice(0, 3).map((channel) => parseInt(channel, 16));
  } else {
    const [kind, body] = token.toLowerCase().split('(');
    const parts = body.slice(0, -1).trim().split(/[\s,/]+/);
    if (parts.length < 3 || parts.length > 4) return null;
    const clamp = (value, max) => Math.min(max, Math.max(0, value));
    if (kind.startsWith('rgb')) {
      rgb = parts.slice(0, 3).map((part) => clamp(part.endsWith('%') ? Number(part.slice(0, -1)) * 255 / 100 : Number(part), 255));
    } else {
      const angle = /^([+-]?(?:\d*\.?\d+)(?:e[+-]?\d+)?)(deg|grad|rad|turn)?$/.exec(parts[0]);
      if (!angle || !parts[1].endsWith('%') || !parts[2].endsWith('%')) return null;
      const degrees = Number(angle[1]) * ({ deg: 1, grad: 0.9, rad: 180 / Math.PI, turn: 360 }[angle[2]] ?? 1);
      const hue = ((degrees % 360) + 360) % 360 / 60;
      const saturation = clamp(Number(parts[1].slice(0, -1)) / 100, 1);
      const lightness = clamp(Number(parts[2].slice(0, -1)) / 100, 1);
      const chroma = (1 - Math.abs(2 * lightness - 1)) * saturation;
      const x = chroma * (1 - Math.abs(hue % 2 - 1));
      const colors = [[chroma, x, 0], [x, chroma, 0], [0, chroma, x], [0, x, chroma], [x, 0, chroma], [chroma, 0, x]];
      rgb = colors[Math.floor(hue)]?.map((channel) => 255 * (channel + lightness - chroma / 2));
    }
  }
  if (!rgb?.every(Number.isFinite)) return null;
  const [r, g, b] = rgb;
  const max = Math.max(...rgb), chroma = max - Math.min(...rgb);
  if (!chroma) return { chroma, hue: 0 };
  const sector = max === r ? (g - b) / chroma : max === g ? 2 + (b - r) / chroma : 4 + (r - g) / chroma;
  return { chroma, hue: (sector * 60 + 360) % 360 };
}

function themeHues(project) {
  const json = join(project.root, 'theme.json');
  const script = join(project.root, 'vendor', 'theme.js');
  const keys = ['accent', 'accent2', 'ground', 'deep'];
  let color;
  if (existsSync(json)) {
    try { color = readJson(json, 'theme')?.color; } catch { /* use the installed palette if the JSON is unreadable */ }
  }
  if (!color && existsSync(script)) {
    const generated = readFileSync(script, 'utf8');
    color = Object.fromEntries(keys.map((key) => [key, new RegExp('--' + key + '\\s*:\\s*(#[\\da-f]{6})\\s*;', 'i').exec(generated)?.[1]]));
  }
  const colors = keys.map((key) => color?.[key]).filter((token) => typeof token === 'string').map(cssColor).filter(Boolean);
  return colors.length ? colors.filter(({ chroma }) => chroma > 22).map(({ hue }) => hue) : null;
}

function checkColorDiscipline(noComments, html, project, add, externalStyles = []) {
  const blankBody = (_, open, body, close) => open + blankSource(body) + close;
  const markup = noComments.replace(/(<script\b[^>]*>)([\s\S]*?)(<\/script\s*>)/gi, blankBody);
  const tags = markup.replace(/(<style\b[^>]*>)([\s\S]*?)(<\/style\s*>)/gi, blankBody);
  const root = /<[a-z][\w-]*\b[^>]*\sdata-composition-id\s*=[^>]*>/i.exec(tags)
    ?? /<main\b[^>]*>/i.exec(tags);
  const optOut = root && [...root[0].matchAll(/\s([^\s=/>]+)(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?/g)]
    .some(([, name]) => name.toLowerCase() === 'data-allow-custom-palette');
  const loadsTheme = /<script\b[^>]*\ssrc\s*=\s*["']?(?:\.\/)?vendor\/theme\.js(?=["'\s>?#])/i.test(tags);
  const hues = loadsTheme && !optOut ? themeHues(project) : null;
  const offHue = (hue) => hues.every((allowed) => {
    const distance = Math.abs(allowed - hue);
    return Math.min(distance, 360 - distance) > 35;
  });
  const cjk = /<[a-z][^>]*\slang\s*=\s*["']?zh(?=[-"'\s>])/i.test(tags)
    || /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]/u.test(html);
  if (!hues && !cjk) return;

  const styleChunks = [
    ...[...markup.matchAll(/<style\b[^>]*>([\s\S]*?)<\/style>/gi)].map((style) => ({
      offset: style.index + style[0].indexOf('>') + 1,
      raw: style[1],
      rel: null,
    })),
    ...externalStyles.map((ext) => ({ offset: null, raw: ext.css, rel: ext.rel })),
  ];
  for (const { offset, raw, rel } of styleChunks) {
    const css = raw.replace(/\/\*[\s\S]*?\*\/|\burl\(\s*(?:"[^"]*"|'[^']*'|[^)]*)\s*\)|"(?:\\[\s\S]|[^"\\])*"|'(?:\\[\s\S]|[^'\\])*'/gi, blankSource)
      .replace(/@font-face\s*\{[^}]*\}/gi, blankSource);
    const atIndex = (pos) => (offset != null ? offset + pos : undefined);
    const loc = rel ? `${rel}: ` : '';
    for (const declaration of css.matchAll(/(?:^|[;{])\s*([-\w]+)\s*:\s*([^{};]*)(?=[;}]|$)/g)) {
      const [, property, value] = declaration;
      const at = declaration.index + declaration[0].length - value.length;
      if (cjk && property.toLowerCase() === 'letter-spacing') {
        const em = /^\s*(-(?:\d+\.?\d*|\.\d+))em\b/i.exec(value);
        if (em && Number(em[1]) < -0.03) {
          add('warning', 'cjk-cramped-tracking', loc + em[0].trim() + ' crowds CJK glyphs — use var(--display-tracking-cjk) or loosen spacing', atIndex(at));
        }
      }
      if (!hues) continue;
      for (const match of value.matchAll(CSS_COLOR)) {
        const color = cssColor(match[0]);
        if (!color || !offHue(color.hue)) continue;
        // Muted violet still reads as a color cast in the shadows of a neutral frame.
        const violetCast = color.chroma > 22 && color.hue >= 250 && color.hue <= 315;
        if (color.chroma > 35 || violetCast) {
          add('error', 'off-theme-color', match[0] + ` is outside the installed palette${rel ? ` (${rel})` : ''} — use a theme token or a shade of the brand hue`, atIndex(at + match.index));
        }
      }
      for (const gradient of value.matchAll(/\b(?:repeating-)?(?:linear|radial)-gradient\(/gi)) {
        const start = gradient.index + gradient[0].length;
        let end = start, depth = 1, hasStops = false;
        for (; end < value.length && depth > 0; end++) {
          const ch = value[end];
          if (ch === '(') depth++;
          if (ch === ')') depth--;
          if (ch === ',' && depth === 1) hasStops = true;
        }
        if (!hasStops || depth) continue;
        const stop = [...value.slice(start, end - 1).matchAll(CSS_COLOR)].find(([token]) => {
          if (/^hsl/i.test(token)) return false;
          const color = cssColor(token);
          if (!color || color.chroma <= 22) return false;
          const { hue } = color;
          return ((hue >= 170 && hue <= 205) || (hue >= 250 && hue <= 350)) && offHue(hue);
        });
        if (stop) add('warning', 'ai-slop-gradient', stop[0] + ` introduces an off-theme color into a gradient${rel ? ` (${rel})` : ''} — use one brand hue and studio neutrals`, atIndex(at + start + stop.index));
      }
    }
  }
}

// The argument text of every .to( / .from( / .fromTo( call in a script (strings and nesting respected).
function tweenCalls(code) {
  const out = [];
  for (const m of code.matchAll(/(?<!\bArray)\.(to|from|fromTo|staggerTo|staggerFrom)\s*\(/g)) {
    let depth = 1, i = m.index + m[0].length, q = null;
    for (; i < code.length && depth; i++) {
      const c = code[i];
      if (q) { if (c === '\\') i++; else if (c === q) q = null; continue; }
      if (c === '"' || c === "'" || c === '`') q = c;
      else if (c === '(' || c === '{' || c === '[') depth++;
      else if (c === ')' || c === '}' || c === ']') depth--;
    }
    // only the vars objects: drop nested function bodies, which may set layout once on purpose
    const text = code.slice(m.index + m[0].length, i - 1).replace(/=>\s*\(?\s*{[\s\S]*?}\s*\)?|function\s*\([^)]*\)\s*{[\s\S]*?}/g, '');
    out.push({ index: m.index, text });
  }
  return out;
}

// ---------- page ----------
const LAYOUT = (t, zones) => `(() => {
  const W = innerWidth, H = innerHeight, out = [], T = ${t};
  // what is moving at T: the targets of every tween running then (nested timelines included). An element is judged
  // only at rest — mid-fade contrast and a camera push that crops on purpose are not findings.
  const moving = new Set();
  const walk = (tl, off) => { for (const c of tl.getChildren(false, true, true)) { const s = off + c.startTime(), e = s + c.totalDuration() / (c.timeScale() || 1);
    if (c.getChildren) { if (s <= T + 1e-6 && e >= T - 1e-6) walk(c, s); } else if (s <= T + 1e-6 && e >= T - 1e-6) for (const x of c.targets()) if (x && x.nodeType === 1) moving.add(x); } };
  for (const tl of Object.values(window.__timelines || {})) if (tl && tl.getChildren) walk(tl, 0);
  const still = (el) => { for (let e = el; e && e.nodeType === 1; e = e.parentElement) if (moving.has(e)) return false; return true; };
  const opacity = (el) => { let o = 1; for (let e = el; e && e.nodeType === 1; e = e.parentElement) o *= Number(getComputedStyle(e).opacity); return o; };
  const allow = (el, k) => !!el.closest('[data-layout-allow-' + k + ']');
  const visible = (el) => { for (let e = el; e && e.nodeType === 1; e = e.parentElement) { const s = getComputedStyle(e); if (s.display === 'none' || s.visibility === 'hidden' || Number(s.opacity) < 0.05) return false; } return true; };
  const name = (el) => (el.getAttribute('data-om-id') ? '[' + el.getAttribute('data-om-id') + ']' : el.id ? '#' + el.id : el.tagName.toLowerCase() + (el.className && typeof el.className === 'string' ? '.' + el.className.trim().split(/\\s+/)[0] : ''));
  const cssMoving = new Set(document.getAnimations().filter((a) => {
    const timing = a.effect?.getComputedTiming();
    return timing && timing.localTime >= timing.delay && timing.localTime < timing.endTime - timing.endDelay;
  }).map((a) => a.effect.target));
  const readingAtRest = (el) => {
    for (let e = el; e; e = e.parentElement) if (cssMoving.has(e)) return false;
    return true;
  };
  const tilted = (el) => {
    for (let e = el; e; e = e.parentElement) {
      const s = getComputedStyle(e);
      if (s.transformStyle === 'preserve-3d') return true;
      if (s.transform.startsWith('matrix3d(')) {
        const m = new DOMMatrixReadOnly(s.transform);
        if ([m.m13, m.m23, m.m31, m.m32].some((v) => Math.abs(v) > 1e-5) || m.m33 < 0) return true;
      }
      const rotation = s.rotate.split(/\\s+/);
      if (rotation.length > 1 && parseFloat(rotation.at(-1)) &&
        (/^[xy]$/.test(rotation[0]) || (rotation.length === 4 && (Number(rotation[0]) || Number(rotation[1]))))) return true;
    }
    return false;
  };
  const intersection = (a, b) => {
    const left = Math.max(a.left, b.left), right = Math.min(a.right, b.right);
    const top = Math.max(a.top, b.top), bottom = Math.min(a.bottom, b.bottom);
    return { left, right, top, bottom, area: Math.max(0, right - left) * Math.max(0, bottom - top) };
  };
  const viewport = { left: 0, top: 0, right: W, bottom: H };
  const canvases = [...document.querySelectorAll('canvas')].filter(visible).map((el) => ({ el, rect: el.getBoundingClientRect() }));
  const zoneBoxes = ${JSON.stringify(zones)}.map(({ box, relative, ...zone }) => {
    const [left, top, right, bottom] = box.map((n, i) => relative ? n * (i % 2 ? H : W) : n);
    return { ...zone, left, top, right, bottom };
  });
  const texts = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const seen = new Set();
  for (let n; (n = walker.nextNode());) {
    const el = n.parentElement;
    // whitespace between tags is not text: it would judge the parent (or body) by all its children's text, hidden ones included
    if (!n.nodeValue.trim()) continue;
    // single letters are kinetic type (split, stacked, flown in): judged as a word, not one by one
    if (!el || seen.has(el) || el.textContent.trim().length < 2 || /^(SCRIPT|STYLE|NOSCRIPT|TITLE)$/.test(el.tagName)) continue;
    seen.add(el);
    if (!visible(el) || !still(el) || opacity(el) < 0.95) continue;
    const range = document.createRange(); range.selectNodeContents(el);
    const r = range.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) continue;
    const s = getComputedStyle(el);
    // a camera push (the text drawn larger than its layout size) crops on purpose: only contrast is judged then
    const box = el.getBoundingClientRect(), zoomed = el.offsetWidth > 0 && box.width / el.offsetWidth > 1.15;
    const text = el.textContent.trim().slice(0, 24);
    texts.push({ el, r, zoomed, legacy: text.length >= 3, name: name(el), text, size: parseFloat(s.fontSize), bold: Number(s.fontWeight) >= 600 });
  }
  const style = document.createElement('style'); style.textContent = '*{pointer-events:auto!important}'; document.head.appendChild(style);
  for (const t of texts) {
    const { r, el } = t;
    if (readingAtRest(el) && intersection(r, viewport).area > 0) {
      const desc = t.name + ' "' + t.text + '"';
      if (tilted(el)) out.push({ code: 'ui-3d-soft', message: desc + ' has a 3D transform in a reading pose; a text layer rasterized at scale 1 may soften when stretched' });
      const lines = [];
      for (const n of el.childNodes) if (n.nodeType === Node.TEXT_NODE && n.nodeValue.trim()) {
        const line = document.createRange();
        line.selectNode(n);
        lines.push(...line.getClientRects());
      }
      const visibleLines = lines.filter((line) => line.width > 0 && line.height > 0 && intersection(line, viewport).area > 0);
      const pixels = Math.min(...visibleLines.map((line) => line.height));
      if (pixels < 24 && !allow(el, 'small')) out.push({ code: 'small-read-text', message: desc + ' renders at ' + pixels.toFixed(1) + ' px high (minimum 24 px)' });
      for (const zone of zoneBoxes) {
        if (visibleLines.some((line) => intersection(intersection(line, viewport), zone).area > 0)) {
          out.push({ code: 'text-in-zone', level: zone.level, message: desc + ' overlaps protected zone ' + zone.name });
        }
      }
      for (const { el: canvas, rect } of canvases) {
        const overlap = intersection(intersection(r, rect), viewport);
        if (!overlap.area || overlap.area < 0.5 * intersection(r, viewport).area || canvas.contains(el)) continue;
        // The canvas can be a sibling of the text itself or sit under its containing UI panel.
        let panel = el;
        while (panel.parentElement && !panel.parentElement.contains(canvas)) panel = panel.parentElement;
        const matchingSize = [panel.getBoundingClientRect(), r].some((box) => {
          const ratio = rect.width * rect.height / (box.width * box.height);
          return ratio >= 0.4 && ratio <= 2.5;
        });
        if (!matchingSize) continue;
        const stack = document.elementsFromPoint((overlap.left + overlap.right) / 2, (overlap.top + overlap.bottom) / 2);
        const textLayer = stack.findIndex((hit) => hit === el || el.contains(hit));
        if (textLayer < 0 || stack.indexOf(canvas) <= textLayer) continue;
        out.push({ code: 'canvas-under-text', message: desc + ' overlaps ' + name(canvas) + ' underneath it; keep the canvas out of the reading pose' });
        break;
      }
    }
    if (t.zoomed || !t.legacy) continue;
    if ((r.left < -2 || r.top < -2 || r.right > W + 2 || r.bottom > H + 2) && r.right > 0 && r.bottom > 0 && r.left < W && r.top < H && !allow(el, 'overflow')) out.push({ code: 'text-cut', message: t.name + ' "' + t.text + '" runs off the frame' });
    // clipped by an ancestor that hides overflow
    for (let a = el.parentElement; a && a !== document.body; a = a.parentElement) {
      const s = getComputedStyle(a);
      if (s.overflow === 'visible' && s.clipPath === 'none') continue;
      const b = a.getBoundingClientRect();
      if (b.left <= 0 && b.top <= 0 && b.right >= W && b.bottom >= H) break; /* the frame itself: reported as text-cut */
      if (b.width > 0 && (r.left < b.left - 2 || r.right > b.right + 2 || r.top < b.top - 2 || r.bottom > b.bottom + 2) && r.left < b.right && r.right > b.left && r.top < b.bottom && r.bottom > b.top && !allow(el, 'overflow')) { out.push({ code: 'text-clipped', message: t.name + ' "' + t.text + '" is cut by ' + name(a) }); }
      break;
    }
    const cx = Math.min(W - 1, Math.max(0, (r.left + r.right) / 2)), cy = Math.min(H - 1, Math.max(0, (r.top + r.bottom) / 2));
    if (cx >= 0 && cy >= 0 && cx < W && cy < H && !allow(el, 'occlusion')) {
      for (const hit of document.elementsFromPoint(cx, cy)) {
        if (hit === el || el.contains(hit) || hit.contains(el)) break;
        if (allow(hit, 'occlusion')) break;
        const hs = getComputedStyle(hit), hb = hit.getBoundingClientRect();
        const decor = (hb.width >= W * 0.9 && hb.height >= H * 0.9) || Number(hs.opacity) < 0.35 || (hs.backgroundColor === 'rgba(0, 0, 0, 0)' && hs.backgroundImage === 'none' && !/^(IMG|CANVAS|VIDEO|SVG|svg)$/.test(hit.tagName) && !hit.textContent.trim());
        if (decor || !visible(hit)) continue;
        out.push({ code: 'text-covered', message: t.name + ' "' + t.text + '" is covered by ' + name(hit) });
        break;
      }
    }
  }
  style.remove();
  for (let i = 0; i < texts.length; i++) for (let j = i + 1; j < texts.length; j++) {
    const a = texts[i], b = texts[j];
    if (!a.legacy || !b.legacy || a.zoomed || b.zoomed || a.el.contains(b.el) || b.el.contains(a.el) || allow(a.el, 'overlap') || allow(b.el, 'overlap')) continue;
    const w = Math.min(a.r.right, b.r.right) - Math.max(a.r.left, b.r.left), h = Math.min(a.r.bottom, b.r.bottom) - Math.max(a.r.top, b.r.top);
    if (w > 0 && h > 0 && w * h > 0.2 * Math.min(a.r.width * a.r.height, b.r.width * b.r.height)) out.push({ code: 'text-overlap', message: a.name + ' "' + a.text + '" overlaps ' + b.name + ' "' + b.text + '"' });
  }
  return { issues: out, boxes: texts.filter((t) => t.legacy).map((t) => ({ name: t.name, text: t.text, x: t.r.left, y: t.r.top, w: t.r.width, h: t.r.height, large: t.size >= 24 || (t.bold && t.size >= 18.66) })) };
})()`;

function protectedZones(input) {
  if (input == null) return [];
  let list = readJson(input, 'protected zones');
  if (Array.isArray(list) && list.length === 4 && list.every(Number.isFinite)) list = [list];
  else if (list && typeof list === 'object' && !Array.isArray(list)) {
    list = Object.entries(list).map(([name, entry]) => (
      Array.isArray(entry) ? { box: entry, name } : { ...(entry || {}), name: entry?.name ?? name }
    ));
  }
  if (!Array.isArray(list)) throw new OmError('zones must be an array of rectangles [x0,y0,x1,y1] or a {name:[x0,y0,x1,y1]} map');
  return Array.from(list, (zone, i) => {
    const { box, unit, name = String(i + 1), level = 'warning' } = Array.isArray(zone) ? { box: zone } : zone || {};
    if (!Array.isArray(box) || box.length !== 4 || !box.every(Number.isFinite) || box[0] >= box[2] || box[1] >= box[3]
      || (unit != null && !['px', 'ratio'].includes(unit)) || !['warning', 'error'].includes(level) || typeof name !== 'string') {
      throw new OmError(`invalid protected zone ${i + 1}: expected [x0,y0,x1,y1] and optional unit, name and level`);
    }
    const normalized = box.every((n) => n >= 0 && n <= 1);
    if (unit === 'ratio' && !normalized) throw new OmError(`protected zone ${i + 1} ratios must be between 0 and 1`);
    return { box, name, level, relative: unit === 'ratio' || (unit == null && normalized) };
  });
}

export async function checkPage(project, { samples = 24, fps = 30, zones, onLog = () => {} } = {}) {
  const protectedAreas = protectedZones(zones);
  const found = [];
  const add = (level, code, message, t) => found.push({ level, code, message, ...(t != null ? { t: Math.round(t * 100) / 100 } : {}) });
  const film = await openFilm(project.index, { video: 'seek', shotFormat: 'png' });
  let cold = null;
  try {
    const info = film.info;
    const dur = info.duration;
    for (const e of new Set(film.errors)) add('error', 'page-error', e);
    if (info.id && info.timelines.length && !info.timelines.includes(info.id)) add('warning', 'timeline-id', `the timeline is registered as "${info.timelines[0]}" but the root is "${info.id}" — use window.__timelines["${info.id}"]`);
    // length bookkeeping
    const book = await film.evaluate(`(() => { const r = document.querySelector('[data-composition-id]'), tls = Object.values(window.__timelines || {}).filter((t) => t && t.duration); const a = document.getElementById('om-sound');
      return { root: r && parseFloat(r.getAttribute('data-duration')) || null, tl: tls.reduce((m, t) => Math.max(m, t.duration()), 0), sound: a ? parseFloat(a.getAttribute('data-duration')) : null }; })()`);
    if (book.root && book.tl > book.root + 0.05) add('warning', 'cut-off', `the timeline runs ${book.tl.toFixed(2)}s but the root says data-duration="${book.root}" — the end is cut off`);
    if (book.sound != null && Math.abs(book.sound - dur) > 0.1) add('warning', 'stale-sound', `the soundtrack is ${book.sound.toFixed(2)}s, the film ${dur.toFixed(2)}s — run om sound`);
    for (const [k, v] of Object.entries(info.labels || {})) if (k.startsWith('scene:') && v >= dur) add('warning', 'scene-after-end', `${k} starts at ${v.toFixed(2)}s, at or after the end (${dur.toFixed(2)}s)`);
    // footage the renderer cannot use
    for (const m of await film.media()) {
      if (m.tag !== 'video' || !m.src.startsWith('file:')) continue;
      try { if (isHdr(probeVideo(fileURLToPath(m.src)))) add('error', 'hdr-video', `#${m.id} is HDR — convert it to SDR (bt709) first; HDR footage renders with wrong colours`); } catch (e) { add('error', 'video-unreadable', `#${m.id}: ${e.message}`); }
    }

    // sample frames: every scene start and just after it, then evenly
    const last = Math.max(0, dur - 1 / fps);
    const times = new Set([0, last]);
    for (const v of Object.entries(info.labels || {}).filter(([k]) => k.startsWith('scene:')).map(([, v]) => v)) { times.add(Math.min(last, v)); times.add(Math.min(last, v + 0.3)); }
    for (let i = 1; times.size < samples && i < samples; i++) times.add(Math.round((dur * i) / samples * fps) / fps);
    const list = [...times].filter((t) => t >= 0 && t <= last).sort((a, b) => a - b).slice(0, Math.max(samples, 2));
    const seenIssue = new Map();
    let firstShot = null, lastShot = null;
    for (const t of list) {
      await film.seek(t);
      const { issues, boxes } = await film.evaluate(LAYOUT(t, protectedAreas));
      for (const x of issues) { const k = x.code + x.message; if (!seenIssue.has(k)) { seenIssue.set(k, t); add(x.level || 'warning', x.code, x.message, t); } }
      const img = decodePng(await film.shot({ format: 'png' }));
      if (t === 0) firstShot = img;
      if (t === last) lastShot = img;
      for (const b of boxes) {
        const c = contrast(img, b);
        // ~1:1 is text that is masked or not drawn here, not low contrast
        if (c && c.ratio > 1.15 && c.ratio < (b.large ? 3 : 4.5)) { const k = 'contrast' + b.name + b.text; if (!seenIssue.has(k)) { seenIssue.set(k, t); add('warning', 'low-contrast', `${b.name} "${b.text}" contrast ${c.ratio.toFixed(1)}:1 (needs ${b.large ? 3 : 4.5}:1)`, t); } }
      }
    }
    for (const [img, at, what] of [[firstShot, 0, 'first'], [lastShot, last, 'last']]) if (img && flat(img)) add('warning', 'blank-frame', `the ${what} frame is a single flat colour — start moving / end on the brand`, at);
    // the signature: the film is now at its last frame, where the engine has chosen a corner for it
    const sig = await film.evaluate('window.__omEngine.signature ? window.__omEngine.signature() : null');
    if (sig && sig.shown && !sig.shown.clear) add('warning', 'signature-covers', `the "Made with onecut" signature finds no free corner in the last 1.2s and sits ${sig.shown.corner} over the film — leave one corner of the end frame clear, pin it with data-om-signature="top-left" (or another corner) on the root, or switch it off with data-om-signature="off"`, last);
    onLog(`sampled  ${list.length} frames`);

    // the same frame reached two ways: after everything above, and straight away in a fresh page
    cold = await openFilm(project.index, { video: 'seek', shotFormat: 'png' });
    const probes = [0.23, 0.47, 0.71, 0.93].map((k) => Math.round(dur * k * fps) / fps);
    for (const t of probes) {
      await film.seek(t); await cold.seek(t);
      const a = decodePng(await film.shot({ format: 'png' })), b = decodePng(await cold.shot({ format: 'png' }));
      const d = meanDiff(a, b);
      if (d > 0.5) add('warning', 'history-dependent', `the frame at ${t.toFixed(2)}s differs (${d.toFixed(1)} grey levels on average) when jumped to directly instead of played up to — a tween's start value comes from another tween, or a callback keeps state. Scrubbing, stills and om look show the jumped version; om render replays the timeline and matches playback`, t);
    }
    onLog(`compared ${probes.length} frames reached two ways`);
  } finally {
    await film.close();
    if (cold) await cold.close();
  }
  return found;
}

export async function check(project, { page = true, ...opts } = {}) {
  const found = checkSource(project);
  if (page && !found.some((f) => f.code === 'no-root' || f.code === 'script-syntax')) {
    try { found.push(...(await checkPage(project, opts))); } catch (e) { found.push({ level: 'error', code: 'page', message: e instanceof OmError ? e.message : String(e.message || e) }); }
  }
  return found;
}

export function report(found, { root } = {}) {
  const errors = found.filter((f) => f.level === 'error'), warnings = found.filter((f) => f.level === 'warning');
  const where = (f) => (f.line ? `index.html:${f.line}  ` : f.t != null ? `${f.t.toFixed(2)}s  ` : '');
  // many texts with the same finding at the same moment (a whole panel) read as one line
  const groups = new Map();
  for (const f of [...errors, ...warnings]) { const k = `${f.level}|${f.code}|${f.t ?? ''}|${f.line ?? ''}`; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(f); }
  const lines = [...groups.values()].map((g) => {
    const f = g[0], head = `${f.level === 'error' ? '✗ error  ' : '! warning'} ${f.code.padEnd(18)} ${where(f)}`;
    return g.length > 3 ? `${head}${g.length} texts, e.g. ${g.slice(0, 2).map((x) => x.message).join(' · ')}` : g.map((x) => head + x.message).join('\n');
  });
  lines.push(`${errors.length} error${errors.length === 1 ? '' : 's'}, ${warnings.length} warning${warnings.length === 1 ? '' : 's'}${root ? `  (${root})` : ''}`);
  return lines.join('\n');
}

// ---------- pixels ----------
// A PNG from Chrome: 8-bit RGB or RGBA, not interlaced.
export function decodePng(buf) {
  let p = 8, width = 0, height = 0, type = 6;
  const idat = [];
  while (p < buf.length) {
    const len = buf.readUInt32BE(p), kind = buf.toString('latin1', p + 4, p + 8), body = buf.subarray(p + 8, p + 8 + len);
    if (kind === 'IHDR') { width = body.readUInt32BE(0); height = body.readUInt32BE(4); type = body[9]; if (body[8] !== 8 || body[12]) throw new Error('unsupported PNG'); }
    else if (kind === 'IDAT') idat.push(body);
    else if (kind === 'IEND') break;
    p += 12 + len;
  }
  const bpp = type === 6 ? 4 : 3, stride = width * bpp, raw = zlib.inflateSync(Buffer.concat(idat)), px = Buffer.alloc(width * height * 4);
  let prev = Buffer.alloc(stride), cur = Buffer.alloc(stride);
  for (let y = 0; y < height; y++) {
    const f = raw[y * (stride + 1)], line = raw.subarray(y * (stride + 1) + 1, (y + 1) * (stride + 1));
    for (let x = 0; x < stride; x++) {
      const a = x >= bpp ? cur[x - bpp] : 0, b = prev[x], c = x >= bpp ? prev[x - bpp] : 0;
      let v = line[x];
      if (f === 1) v += a; else if (f === 2) v += b; else if (f === 3) v += (a + b) >> 1;
      else if (f === 4) { const q = a + b - c, pa = Math.abs(q - a), pb = Math.abs(q - b), pc = Math.abs(q - c); v += pa <= pb && pa <= pc ? a : pb <= pc ? b : c; }
      cur[x] = v & 255;
    }
    for (let x = 0; x < width; x++) { const o = (y * width + x) * 4; px[o] = cur[x * bpp]; px[o + 1] = cur[x * bpp + 1]; px[o + 2] = cur[x * bpp + 2]; px[o + 3] = bpp === 4 ? cur[x * bpp + 3] : 255; }
    [prev, cur] = [cur, prev];
  }
  return { width, height, px };
}
const lin = (v) => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
const LUM = Array.from({ length: 256 }, (_, v) => lin(v));
// WCAG contrast inside a text box: the glyphs are one end of the luminance range, the ground the other.
function contrast(img, b) {
  const x0 = Math.max(0, Math.floor(b.x)), y0 = Math.max(0, Math.floor(b.y)), x1 = Math.min(img.width, Math.ceil(b.x + b.w)), y1 = Math.min(img.height, Math.ceil(b.y + b.h));
  if (x1 - x0 < 2 || y1 - y0 < 2) return null;
  const L = [];
  const step = Math.max(1, Math.floor(Math.sqrt(((x1 - x0) * (y1 - y0)) / 20000)));
  for (let y = y0; y < y1; y += step) for (let x = x0; x < x1; x += step) { const o = (y * img.width + x) * 4; L.push(0.2126 * LUM[img.px[o]] + 0.7152 * LUM[img.px[o + 1]] + 0.0722 * LUM[img.px[o + 2]]); }
  L.sort((a, c) => a - c);
  const lo = L[Math.floor(L.length * 0.03)], hi = L[Math.floor(L.length * 0.97)];
  return { ratio: (hi + 0.05) / (lo + 0.05) };
}
function flat(img) {
  const { px } = img; let n = 0, s = 0, s2 = 0;
  for (let i = 0; i < px.length; i += 4 * 97) { const v = (px[i] + px[i + 1] + px[i + 2]) / 3; s += v; s2 += v * v; n++; }
  return Math.sqrt(Math.max(0, s2 / n - (s / n) ** 2)) < 1;
}
function meanDiff(a, b) {
  if (a.width !== b.width || a.height !== b.height) return 255;
  let d = 0, n = 0;
  for (let i = 0; i < a.px.length; i += 4 * 7) { d += Math.abs(a.px[i] - b.px[i]) + Math.abs(a.px[i + 1] - b.px[i + 1]) + Math.abs(a.px[i + 2] - b.px[i + 2]); n += 3; }
  return d / n;
}
