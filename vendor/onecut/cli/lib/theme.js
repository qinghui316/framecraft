import { spawnSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { copyFileSync, existsSync, mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { basename, dirname, extname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { copyFaces, declareFaces, fontFaceRule, library } from './fonts.js';
import { OmError, openProject, readJson, readSource, writeSource } from './project.js';

const PKG = fileURLToPath(new URL('../../', import.meta.url));
const database = () => readJson(join(PKG, 'looks', 'looks.json'), 'theme presets');
const COLORS = ['ground', 'deep', 'card', 'line', 'mute', 'ink', 'accent', 'accent2'];
const ROLES = ['display', 'text', 'mono'];
const FOREGROUNDS = ['ink', 'mute', 'accent', 'accent2'];
const MATERIALS = new Set(['studio-light', 'studio-dark', 'editorial-matte', 'graphic-flat']);
const HEX = /^#[0-9a-f]{6}$/i;

export function resolveMaterial(theme) {
  if (MATERIALS.has(theme?.material)) return theme.material;
  const ground = theme?.color?.ground;
  return typeof ground === 'string' && HEX.test(ground) && luminance(ground) < 0.18 ? 'studio-dark' : 'studio-light';
}

export function listThemes() {
  return Object.entries(database().looks).map(([name, theme]) => ({ name, ...theme }));
}

export function resolveTheme(spec) {
  const preset = listThemes().find(({ name }) => name === spec);
  if (preset) return preset;
  if (typeof spec !== 'string' || extname(spec).toLowerCase() !== '.json') {
    throw new OmError(`unknown theme "${spec}" — run \`om theme list\` or pass a theme.json file`);
  }
  const value = readJson(spec, 'theme');
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new OmError('theme JSON must be an object');
  return { name: basename(spec, extname(spec)), ...value };
}

function decodeHex(color) {
  return [1, 3, 5].map((i) => Number.parseInt(color.slice(i, i + 2), 16));
}

function luminance(color) {
  const [r, g, b] = decodeHex(color).map((channel) => {
    const s = channel / 255;
    return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrast(a, b) {
  const x = luminance(a), y = luminance(b);
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
}

function matchingFaces(index, family, weight) {
  return index.filter((face) => {
    const [min, max = min] = face.weight.split(' ').map(Number);
    return face.family === family && face.style === 'normal' && weight >= min && weight <= max
      && face.file.endsWith('.woff') && existsSync(join(PKG, 'fonts', face.file));
  });
}

function themeFonts(theme, index) {
  const errors = [];
  const faces = [];
  if (typeof theme?.name !== 'string' || !theme.name.trim()) errors.push('name must be a nonempty string');
  if (typeof theme?.mood !== 'string' || !theme.mood.trim()) errors.push('mood must be a nonempty string');
  for (const key of COLORS) {
    if (typeof theme?.color?.[key] !== 'string' || !HEX.test(theme.color[key])) errors.push(`color.${key} must be #RRGGBB`);
  }
  for (const role of ROLES) {
    const type = theme?.type?.[role];
    const matches = matchingFaces(index, type?.face, type?.weight);
    if (!Number.isInteger(type?.weight) || !matches.length) errors.push(`type.${role} must use a bundled face and weight`);
    if (!Number.isFinite(type?.tracking)) errors.push(`type.${role}.tracking must be a number in em`);
    // Prefer an exact static weight when both static and variable faces are available.
    const face = matches.find((entry) => Number(entry.weight) === type.weight) ?? matches[0];
    if (face) faces.push(face);
  }
  return { errors, faces };
}

export function checkTheme(theme) {
  const { errors } = themeFonts(theme, library());
  const ratios = {};
  for (const token of FOREGROUNDS) {
    const foreground = theme?.color?.[token];
    if (typeof foreground !== 'string' || !HEX.test(foreground)) continue;
    ratios[token] = {};
    for (const surface of ['ground', 'card']) {
      const background = theme.color[surface];
      if (typeof background === 'string' && HEX.test(background)) ratios[token][surface] = contrast(foreground, background);
    }
  }
  const warnings = [];
  for (const [token, minimum] of [['ink', 4.5], ['mute', 3]]) {
    const ratio = ratios[token]?.ground;
    if (ratio < minimum) errors.push(`${token}/ground is ${ratio.toFixed(2)}:1 (minimum ${minimum}:1)`);
  }
  if (ratios.accent?.ground < 1.8) warnings.push(`accent/ground is ${ratios.accent.ground.toFixed(2)}:1 (advisory >= 1.8:1)`);
  if (ratios.accent2?.ground < 1.5) warnings.push(`accent2/ground is ${ratios.accent2.ground.toFixed(2)}:1 (advisory >= 1.5:1)`);
  return { name: theme?.name, ok: errors.length === 0, ratios, errors, warnings };
}

const SERIFS = new Set(['Playfair Display', 'Cormorant Garamond', 'EB Garamond', 'IM Fell English', 'Libre Baskerville', 'CMU Serif', 'Cinzel', 'Marcellus']);
const quote = (family) => JSON.stringify(family);
function typeStacks(theme, cjk) {
  return Object.fromEntries(ROLES.map((role) => {
    const { face, weight, tracking } = theme.type[role];
    const fallback = role === 'mono' ? 'ui-monospace, monospace' : SERIFS.has(face) ? 'Georgia, serif' : 'system-ui, sans-serif';
    const cjkFallback = cjk && cjk !== face ? [quote(cjk)] : [];
    const stack = [quote(face), ...cjkFallback, fallback].join(', ');
    return [role, { face, weight, tracking, stack }];
  }));
}

function surfaceVars({ ground, line, accent, ink }, material = 'studio-light', name = '') {
  const dark = luminance(ground) < 0.18;
  const inkRgb = (typeof ink === 'string' && HEX.test(ink)) ? decodeHex(ink).join(', ') : (dark ? '0, 0, 0' : '15, 23, 42');
  const accentRgb = decodeHex(accent).join(', ');

  let stageLight = 'none';
  let elevation = 'none';
  let elevationLg = 'none';
  let edge = `1px solid ${line}`;
  let sheen = 'none';
  let grain = '0.014';

  if (material === 'studio-light') {
    stageLight = 'radial-gradient(ellipse 85% 58% at 50% 0%, rgba(255, 255, 255, .88), transparent 72%)';
    elevation = `0 0 0 1px rgba(${inkRgb}, .04), 0 2px 6px rgba(${inkRgb}, .05), 0 16px 36px rgba(${inkRgb}, .08)`;
    elevationLg = `0 0 0 1px rgba(${inkRgb}, .05), 0 8px 20px rgba(${inkRgb}, .07), 0 28px 60px rgba(${inkRgb}, .11)`;
    edge = `1px solid rgba(${inkRgb}, .08)`;
    sheen = 'inset 0 1px 0 rgba(255, 255, 255, .85)';
    grain = '0.014';
  } else if (material === 'studio-dark') {
    stageLight = `radial-gradient(ellipse 80% 52% at 50% 0%, rgba(${accentRgb}, .10), transparent 68%)`;
    elevation = '0 2px 6px rgba(0, 0, 0, .55), 0 18px 42px rgba(0, 0, 0, .44)';
    elevationLg = '0 8px 22px rgba(0, 0, 0, .62), 0 32px 72px rgba(0, 0, 0, .52)';
    edge = '1px solid rgba(255, 255, 255, .11)';
    sheen = 'inset 0 1px 0 rgba(255, 255, 255, .10)';
    grain = '0.014';
  } else if (material === 'editorial-matte') {
    stageLight = 'radial-gradient(ellipse 90% 65% at 35% 10%, rgba(255, 255, 255, .42), transparent 74%)';
    elevation = `0 1px 3px rgba(${inkRgb}, .05), 0 10px 24px rgba(${inkRgb}, .06)`;
    elevationLg = `0 4px 12px rgba(${inkRgb}, .06), 0 22px 44px rgba(${inkRgb}, .09)`;
    edge = `1px solid ${line}`;
    sheen = 'none';
    grain = '0.022';
  } else {
    // graphic-flat: razor-sharp borders and clean color fields with zero blurred shadow or glass gloss
    stageLight = 'none';
    elevation = 'none';
    elevationLg = 'none';
    edge = `1px solid ${line}`;
    sheen = 'none';
    grain = name === 'ultramarine' ? '0' : '0.020';
  }

  return [
    `--surface-shadow: ${dark ? '0 2px 4px rgba(0, 0, 0, .55), 0 16px 36px rgba(0, 0, 0, .40)' : `0 2px 4px rgba(${inkRgb}, .07), 0 14px 32px rgba(${inkRgb}, .11)`};`,
    `--surface-border: 1px solid ${dark ? 'rgba(255, 255, 255, .12)' : 'rgba(0, 0, 0, .09)'};`,
    `--surface-highlight: inset 0 1px 0 rgba(255, 255, 255, ${dark ? '.14' : '.72'});`,
    `--accent-glow: rgba(${accentRgb}, ${dark ? '.18' : '.12'});`,
    `--surface-material: ${material};`,
    `--stage-light: ${stageLight};`,
    `--surface-elevation: ${elevation};`,
    `--surface-elevation-lg: ${elevationLg};`,
    `--surface-edge: ${edge};`,
    `--surface-sheen: ${sheen};`,
    `--accent-soft: rgba(${accentRgb}, ${dark ? '.16' : '.09'});`,
    `--accent-ring: 0 0 0 1px rgba(${accentRgb}, .34), 0 0 0 4px rgba(${accentRgb}, .12);`,
    `--stage-grain: ${grain};`,
  ];
}

const cjkTracking = (tracking) => Math.max(-0.02, Math.min(0.01, tracking));

function themeScript(theme, faces, cjk) {
  const type = typeStacks(theme, cjk?.face);
  const material = resolveMaterial(theme);
  const color = Object.fromEntries(COLORS.map((key) => [key, theme.color[key]]));
  const vars = COLORS.map((key) => `--${key}: ${color[key]};`);
  for (const [role, spec] of Object.entries(type)) {
    vars.push(`--${role}: ${spec.stack};`, `--${role}-weight: ${spec.weight};`, `--${role}-tracking: ${spec.tracking}em;`);
  }
  vars.push(`--cjk: ${cjk ? quote(cjk.face) + ', ' : ''}sans-serif;`);
  vars.push(`--display-tracking-cjk: ${cjkTracking(type.display.tracking)}em;`, ...surfaceVars(color, material, theme.name));
  const css = `:root {\n  ${vars.join('\n  ')}\n}\n${faces.map((face) => fontFaceRule(face)).join('\n')}`;
  const meta = { name: theme.name, material, color, type };
  const loads = [
    ...Object.values(type).map(({ face, weight }) => [`${weight} 16px ${quote(face)}`, 'Aa09']),
    ...(cjk?.weights ?? []).map((weight) => [`${weight} 16px ${quote(cjk.face)}`, '中文']),
  ];
  return `// Generated by om theme apply.
(function (root) {
  'use strict';
  const doc = root.document;
  const theme = ${JSON.stringify(meta, null, 2)};
  const style = doc.getElementById('om-theme-vars') || doc.createElement('style');
  style.id = 'om-theme-vars';
  style.textContent = ${JSON.stringify(css)};
  if (!style.parentNode) doc.head.appendChild(style);
  theme.font = (role, size) => theme.type[role].weight + ' ' + size + 'px ' + theme.type[role].stack;
  theme.track = (role, size) => (theme.type[role].tracking * size).toFixed(2) + 'px';
  const loads = ${JSON.stringify(loads)};
  theme.ready = doc.fonts ? Promise.all(loads.map(([font, text]) => doc.fonts.load(font, text)))
    .then(() => doc.fonts.ready) : Promise.resolve();
  root.OM_THEME = theme;
  const attach = () => { if (root.OM) root.OM.theme = theme; };
  attach();
  if (!root.OM) doc.addEventListener('DOMContentLoaded', attach, { once: true });
})(window);
`;
}

const THEME_TAG = /<script\b[^>]*\ssrc\s*=\s*["']?(?:\.\/)?vendor\/theme\.js(?=["'\s>?#])/i;
const RUNTIME_SRC = /\ssrc\s*=\s*["']?(?:\.\/)?vendor\/(?:gsap\.min|om|om-motion)\.js(?=["'\s>?#])/i;
const DATA_SCRIPT = /\stype\s*=\s*["']?(?:application\/(?:json|ld\+json)|importmap|speculationrules)(?=["'\s>])/i;
function addThemeTag(html) {
  const visible = html.replace(/<!--[\s\S]*?-->/g, (comment) => ' '.repeat(comment.length));
  if (THEME_TAG.test(visible)) return html;
  const head = /<head\b[^>]*>([\s\S]*?)<\/head>/i.exec(visible);
  if (!head) throw new OmError('index.html has no <head>');
  const start = head.index + head[0].indexOf('>') + 1;
  const firstScript = [...head[1].matchAll(/<script\b[^>]*>[\s\S]*?<\/script\s*>/gi)].find(([script]) => {
    const tag = script.slice(0, script.indexOf('>') + 1);
    return !RUNTIME_SRC.test(tag) && !DATA_SCRIPT.test(tag);
  });
  const at = start + (firstScript?.index ?? head[1].length);
  const eol = html.includes('\r\n') ? '\r\n' : '\n';
  return html.slice(0, at) + `<script src="vendor/theme.js"></script>${eol}` + html.slice(at);
}

function replaceFile(file, data) {
  if (existsSync(file) && readFileSync(file).equals(Buffer.from(data))) return;
  mkdirSync(dirname(file), { recursive: true });
  const staged = file + '.' + randomUUID() + '.tmp';
  try {
    writeFileSync(staged, data);
    renameSync(staged, file);
  } finally {
    rmSync(staged, { force: true });
  }
}

const GLYPH_AUDIT_PY = `import json, sys
from fontTools.ttLib import TTFont
spec = json.loads(sys.argv[1])
covered = set()
for fp in spec["fonts"]:
    try:
        font = TTFont(fp)
        for table in font["cmap"].tables:
            if table.isUnicode():
                covered.update(table.cmap.keys())
    except Exception:
        pass
missing = sorted({ch for ch in spec["text"] if ord(ch) > 32 and ord(ch) not in covered})
print(json.dumps(missing[:40], ensure_ascii=False))
`;

function auditGlyphs(fontPaths, text) {
  if (!fontPaths.length || !text) return [];
  const commands = process.platform === 'win32' ? [['python'], ['py', '-3']] : [['python3'], ['python']];
  for (const [py, ...args] of commands) {
    const r = spawnSync(py, [...args, '-X', 'utf8', '-c', GLYPH_AUDIT_PY, JSON.stringify({ fonts: fontPaths, text })], {
      encoding: 'utf8', timeout: 15_000, windowsHide: true,
    });
    if (r.status === 0 && r.stdout.trim()) {
      try { return JSON.parse(r.stdout.trim()); } catch { return []; }
    }
  }
  return [];
}

export function applyTheme(project, spec, { cjk = database().cjk.default, out = null, textFrom = null } = {}) {
  if (typeof project === 'string') project = openProject(project);
  const theme = typeof spec === 'string' ? resolveTheme(spec) : spec;
  const choices = database().cjk;
  let cjkSpec = null;
  let customCjkFile = null;
  if (cjk && cjk !== 'default' && Object.hasOwn(choices, cjk)) {
    cjkSpec = choices[cjk];
  } else if (typeof cjk === 'string' && existsSync(resolve(cjk)) && /\.(?:ttf|otf|woff2?)$/i.test(cjk)) {
    customCjkFile = resolve(cjk);
    const base = basename(customCjkFile);
    cjkSpec = { face: basename(base, extname(base)), weights: [500], customFile: base };
  } else {
    throw new OmError('--cjk must be noto, lxgw, none, or a local font file (.ttf/.otf/.woff/.woff2)');
  }
  const index = library();
  const { errors, faces } = themeFonts(theme, index);
  if (errors.length) throw new OmError(errors.join('; '));
  if (!customCjkFile) {
    for (const weight of cjkSpec?.weights ?? []) {
      const [face] = matchingFaces(index, cjkSpec.face, weight);
      if (!face) throw new OmError(`missing CJK font ${cjkSpec.face} ${weight}`);
      faces.push(face);
    }
  } else {
    const ext = extname(customCjkFile).toLowerCase();
    faces.push({
      family: cjkSpec.face,
      weight: '100 900',
      style: 'normal',
      file: cjkSpec.customFile,
      format: ext === '.woff2' ? 'woff2' : ext === '.woff' ? 'woff' : ext === '.otf' ? 'opentype' : 'truetype',
      custom: true,
    });
  }
  const needed = [...new Map(faces.map((face) => [face.file, face])).values()];
  const bundled = needed.filter((f) => !f.custom);
  const { html, token } = readSource(project);
  const next = addThemeTag(declareFaces(html, bundled, { existingOnly: true }));
  const fontDir = join(project.root, 'assets', 'fonts');
  copyFaces(fontDir, bundled);
  if (customCjkFile) {
    mkdirSync(fontDir, { recursive: true });
    copyFileSync(customCjkFile, join(fontDir, cjkSpec.customFile));
  }
  const file = out ? resolve(out) : join(project.root, 'vendor', 'theme.js');
  replaceFile(file, themeScript(theme, needed, cjkSpec));
  if (!out && next !== html) writeSource(project, next, token, `theme ${theme.name}`);
  const sampleText = html.replace(/<script[\s\S]*?<\/script>/gi, '').replace(/<style[\s\S]*?<\/style>/gi, '').replace(/<[^>]+>/g, ' ')
    + (textFrom && existsSync(resolve(textFrom)) ? ' ' + readFileSync(resolve(textFrom), 'utf8') : '');
  const missingGlyphs = textFrom ? auditGlyphs(needed.map((f) => join(fontDir, f.file)), sampleText) : [];
  return { name: theme.name, file, faces: needed.map((face) => face.file), cjk, ...(missingGlyphs.length ? { missingGlyphs } : {}) };
}

const PYTHON_RGBA = `import sys
from PIL import Image, ImageOps
with Image.open(sys.argv[1]) as source:
    image = ImageOps.exif_transpose(source).convert("RGBA")
    image.thumbnail((360, 360), Image.Resampling.NEAREST)
    sys.stdout.buffer.write(image.tobytes())
`;

function readPixels(file) {
  const commands = process.platform === 'win32' ? [['python'], ['py', '-3']] : [['python3'], ['python']];
  const limits = { timeout: 20_000, maxBuffer: 1024 * 1024, windowsHide: true };
  for (const [python, ...args] of commands) {
    const result = spawnSync(python, [...args, '-c', PYTHON_RGBA, file], limits);
    if (result.status === 0 && result.stdout.length >= 4) return result.stdout;
  }
  const ff = spawnSync('ffmpeg', ['-v', 'error', '-i', file, '-frames:v', '1', '-filter_threads', '1',
    '-vf', 'scale=360:360:flags=neighbor', '-threads:v', '1', '-pix_fmt', 'rgba', '-f', 'rawvideo', '-'], limits);
  if (ff.status === 0 && ff.stdout.length >= 4) return ff.stdout;
  throw new OmError(`cannot decode ${file} with Python Pillow or FFmpeg`);
}

const encodeHex = (channels) => '#' + channels.map((v) => Math.round(v).toString(16).padStart(2, '0')).join('');
function blend(a, b, t) {
  const target = decodeHex(b);
  return encodeHex(decodeHex(a).map((v, i) => v + (target[i] - v) * t));
}

function dominantColors(shots) {
  const bins = new Map();
  for (const shot of shots) {
    const pixels = readPixels(resolve(shot));
    for (let i = 0; i < pixels.length; i += 4) {
      if (pixels[i + 3] < 128) continue;
      const r = pixels[i], g = pixels[i + 1], b = pixels[i + 2];
      const key = ((r >> 3) << 10) | ((g >> 3) << 5) | (b >> 3);
      const bin = bins.get(key) ?? [0, 0, 0, 0];
      bin[0]++;
      bin[1] += r;
      bin[2] += g;
      bin[3] += b;
      bins.set(key, bin);
    }
  }
  if (!bins.size) throw new OmError('screenshots contain no opaque pixels to measure');
  return [...bins.values()].sort((a, b) => b[0] - a[0]).map(([count, ...sum]) => {
    const rgb = sum.map((value) => value / count);
    const chroma = Math.max(...rgb) - Math.min(...rgb);
    // Polar hue in the RGB plane keeps nearby shades together when choosing an accent pair.
    const [r, g, b] = rgb;
    const hue = Math.atan2(Math.sqrt(3) * (g - b), 2 * r - g - b);
    return { hex: encodeHex(rgb), chroma, hue };
  });
}

function rawPalette([base, ...colors]) {
  const ground = base.hex;
  const measured = colors.map((color) => ({ ...color, ratio: contrast(color.hex, ground) }));
  const neutral = (color) => color.chroma < 48;
  const pick = (predicate) => measured.find(predicate)?.hex;
  const extreme = contrast('#000000', ground) >= contrast('#ffffff', ground) ? '#000000' : '#ffffff';
  const ink = pick((c) => neutral(c) && c.ratio >= 4.5) ?? pick((c) => c.ratio >= 4.5) ?? extreme;
  let mute = pick((c) => neutral(c) && c.ratio >= 3 && c.ratio < 6);
  if (!mute) {
    // Find the first tint toward ink that passes, checking the rounded sRGB color.
    for (let step = 1; step <= 100; step++) {
      mute = blend(ground, ink, step / 100);
      if (contrast(mute, ground) >= 3) break;
    }
  }
  const accents = measured.filter((c) => c.chroma >= 55 && c.ratio >= 1.25);
  const primary = accents[0];
  const secondary = primary && accents.find((c) => Math.cos(c.hue - primary.hue) <= 0.5);
  const accent = primary?.hex ?? blend(ground, ink, 0.7);
  return {
    ground,
    deep: pick((c) => luminance(c.hex) < luminance(ground) && c.ratio > 1.12 && c.ratio < 2) ?? blend(ground, '#000000', 0.18),
    card: pick((c) => c.ratio < 1.2 && luminance(c.hex) > luminance(ground)) ?? blend(ground, '#ffffff', 0.09),
    line: pick((c) => neutral(c) && c.ratio >= 1.2 && c.ratio < 2.3) ?? blend(ground, ink, 0.2),
    ink,
    mute,
    accent,
    accent2: secondary?.hex ?? blend(ground, accent, 0.55),
  };
}

function capChroma(hex, maxChroma) {
  const channels = decodeHex(hex);
  const hi = Math.max(...channels), lo = Math.min(...channels);
  const chroma = hi - lo;
  if (chroma <= maxChroma) return hex;
  const midpoint = (hi + lo) / 2;
  // Moving each channel toward the same gray preserves the hue and the lightness.
  return encodeHex(channels.map((channel) => midpoint + (channel - midpoint) * maxChroma / chroma));
}

export function palette(shots, { mode = 'clean' } = {}) {
  if (!['clean', 'light', 'dark', 'raw'].includes(mode)) throw new OmError('--mode must be clean, light, dark or raw');
  const colors = dominantColors(shots);
  if (mode === 'raw') return rawPalette(colors);

  const dark = mode === 'dark' || (mode === 'clean' && luminance(colors[0].hex) < 0.18);
  const studio = database().looks[dark ? 'obsidian' : 'porcelain'].color;
  const neutrals = Object.fromEntries(COLORS.slice(0, 6).map((key) => [key, capChroma(studio[key], 10)]));
  if (!dark) neutrals.deep = '#eceff3';
  // Exclude pale background casts and keep vivid source colors from turning into neon.
  const brand = colors.find(({ chroma, hex }) => chroma >= 36 && chroma / Math.max(...decodeHex(hex)) >= 0.35);
  let accent = brand ? capChroma(brand.hex, 165) : studio.accent;
  const source = accent;
  const extreme = dark ? '#ffffff' : '#000000';
  for (let step = 1; contrast(accent, neutrals.ground) < 3; step++) {
    accent = blend(source, extreme, step / 100);
  }
  return { ...neutrals, accent, accent2: blend(accent, '#ffffff', dark ? 0.25 : 0.55) };
}

export function themeFromShots(shots, { faces = 'porcelain', mode = 'clean', out = null } = {}) {
  if (!shots.length) throw new OmError('usage: om theme from-shot <img1> [img2…] [--faces name] [--mode clean|light|dark|raw] [--out theme.json]');
  const base = listThemes().find(({ name }) => name === faces);
  if (!base) throw new OmError(`unknown face preset "${faces}" — run \`om theme list\``);
  const measured = palette(shots, { mode });
  const material = mode === 'raw'
    ? (luminance(measured.ground) < 0.18 ? 'studio-dark' : 'editorial-matte')
    : (luminance(measured.ground) < 0.18 ? 'studio-dark' : 'studio-light');
  const theme = {
    name: out ? basename(out, extname(out)) : 'from-shot',
    material,
    mood: 'Palette measured from the supplied screenshots.',
    color: measured,
    type: base.type,
  };
  const check = checkTheme(theme);
  if (!check.ok) throw new OmError(check.errors.join('; '));
  if (out) replaceFile(resolve(out), JSON.stringify(theme, null, 2) + '\n');
  return theme;
}

// Use the same Chrome capture path as om still so the sheet shows the bundled faces.
export async function themeSheet(out = 'themes.png', { keepHtml = false } = {}) {
  const themes = listThemes();
  const width = 1600, cardHeight = 310;
  const index = library();
  const fonts = new Map();
  const cjk = database().cjk.noto;
  for (const weight of [500, 700]) {
    const [face] = matchingFaces(index, cjk.face, weight);
    if (face) fonts.set(face.file, face);
  }
  const tokens = [
    ['ground', 'Ground'], ['deep', 'Deep'], ['card', 'Surface'], ['line', 'Line'],
    ['mute', 'Mute'], ['ink', 'Ink'], ['accent', 'Accent'], ['accent2', 'Accent 2'],
  ];
  const cards = themes.map((theme) => {
    const { faces } = themeFonts(theme, index);
    for (const face of faces) fonts.set(face.file, face);
    const type = typeStacks(theme);
    const material = resolveMaterial(theme);
    const useLightCjk = SERIFS.has(theme.type.display.face) || theme.type.display.weight <= 500;
    const cjkWeight = useLightCjk ? 500 : 700;
    const buttonInk = contrast('#ffffff', theme.color.accent) >= contrast('#101314', theme.color.accent)
      ? '#ffffff' : '#101314';
    const style = [
      ...COLORS.map((key) => `--${key}:${theme.color[key]};`),
      ...ROLES.flatMap((role) => {
        const { stack, weight, tracking } = type[role];
        return [`--${role}: ${stack};`, `--${role}-weight: ${weight};`, `--${role}-tracking: ${tracking}em;`];
      }),
      ...surfaceVars(theme.color, material, theme.name),
      `--button-ink: ${buttonInk};`,
      `--cjk-specimen-weight: ${cjkWeight};`,
      `--display-tracking-cjk: ${cjkTracking(type.display.tracking)}em;`,
    ].join(' ');
    const swatches = tokens.map(([key, label]) => (
      `<div class="chip"><i style="background:var(--${key})"></i><span>${label}</span><code>${theme.color[key]}</code></div>`
    )).join('');
    return `<article class="tile" data-material="${material}" style='${style}'>
      <div class="tile-light"></div>
      <div class="tile-head">
        <span class="name">${theme.name}</span>
        <span class="meta">${material} · ${theme.type.display.face} ${theme.type.display.weight}</span>
      </div>
      <div class="specimen">
        <div class="copy">
          <h2>Motion in focus</h2>
          <div class="cjk" lang="zh-CN">开口就能写</div>
          <p>${theme.mood}</p>
        </div>
        <div class="sample">
          <div class="command"><code>om check --source</code><i class="status"></i></div>
          <div class="readout"><span>carry</span><b>1.00</b></div>
          <div class="actions"><span>Ready · 60fps</span><span class="render">Render</span></div>
        </div>
      </div>
      <div class="swatches">${swatches}</div>
    </article>`;
  }).join('');
  const legendTile = `<article class="tile legend">
    <div class="tile-head"><span class="name">onecut · look spec</span><span class="meta">4 Material Families · 11 OFL Looks</span></div>
    <div class="legend-grid">
      <div><strong>studio-light</strong><span>Overhead softbox, 3-layer cool elevation, hairline specular sheen</span></div>
      <div><strong>studio-dark</strong><span>Rim cyclorama, luminous 1 px edge, event-only accent glow</span></div>
      <div><strong>editorial-matte</strong><span>Warm paper ambient light, matte ink rules, zero plastic gloss</span></div>
      <div><strong>graphic-flat</strong><span>Pure color figure/ground, sharp lines, zero blurred drop shadow</span></div>
    </div>
    <div class="legend-foot"><span>om theme apply &lt;name&gt; &lt;dir&gt;</span><span>·</span><span>WCAG AA contrast verified</span></div>
  </article>`;
  const fontCss = [...fonts.values()].map((face) => fontFaceRule(face, '../fonts')).join('\n');
  const template = join(PKG, 'looks', 'sheet.html');
  const html = readFileSync(template, 'utf8')
    .replace('/* theme-fonts */', () => fontCss)
    .replace('/* sheet-layout */', `:root { --card-height: ${cardHeight}px; --cjk: ${quote(cjk.face)}, sans-serif; }`)
    .replace('<!-- theme-cards -->', () => cards + legendTile);
  const { capture } = await import('./capture.js');
  const rows = Math.ceil((themes.length + 1) / 2);
  const { shots, errors } = await capture(template, {
    html, lenient: true, size: [width, rows * cardHeight],
  });
  if (errors.length) throw new OmError(`theme sheet: ${errors.join('; ')}`);
  const file = resolve(out);
  replaceFile(file, shots[0].png);
  if (keepHtml) replaceFile(`${file}.html`, html);
  return file;
}

export async function themeCommand([command = 'list', ...args], flags) {
  const option = (key) => {
    const value = flags[key];
    if (value === true || value === '') throw new OmError(`--${key} needs a value`);
    return value;
  };
  switch (command) {
    case 'list': {
      const themes = listThemes();
      const output = flags.json ? themes : themes.map(({ name, mood, color, type }) => [
        `${name}  ${mood}`,
        '  ' + ROLES.map((role) => `${role} ${type[role].face} ${type[role].weight}`).join('  |  '),
        '  ' + COLORS.map((token) => `${token} ${color[token]}`).join('  '),
      ].join('\n')).join('\n');
      return { output };
    }
    case 'check': {
      const themes = args[0] ? [resolveTheme(args[0])] : listThemes();
      const results = themes.map(checkTheme);
      const output = flags.json ? results : results.map(({ name, ok, ratios, errors, warnings = [] }) => [
        `${name}: ${ok ? 'PASS' : 'FAIL'}`,
        ...Object.entries(ratios).map(([token, values]) =>
          '  ' + token.padEnd(9) + Object.entries(values).map(([surface, ratio]) => `${surface} ${ratio.toFixed(2)}:1`).join('  ')),
        ...warnings.map((w) => '  warn: ' + w),
        ...errors.map((error) => '  ' + error),
      ].join('\n')).join('\n');
      return { output, ok: results.every((result) => result.ok) };
    }
    case 'apply': {
      if (!args[0]) throw new OmError('usage: om theme apply <name|theme.json> [dir] [--cjk noto|lxgw|none|<fontfile>] [--out file] [--text-from file]');
      const result = applyTheme(openProject(args[1]), args[0], {
        cjk: option('cjk'), out: option('out'), textFrom: option('text-from'),
      });
      const missing = result.missingGlyphs?.length ? ` · missing glyphs: ${result.missingGlyphs.join('')}` : '';
      return { output: `applied ${result.name} → ${result.file} · ${result.faces.length} fonts · CJK ${result.cjk}${missing}` };
    }
    case 'from-shot': {
      const out = option('out');
      const result = themeFromShots(args, { faces: option('faces'), mode: option('mode'), out });
      return { output: out ? `extracted ${result.name} → ${resolve(out)}` : result };
    }
    case 'sheet': {
      const file = await themeSheet(option('out'), { keepHtml: !!flags['keep-html'] });
      return { output: `theme sheet → ${file}` };
    }
    default: throw new OmError('usage: om theme list | check | apply | from-shot | sheet');
  }
}
