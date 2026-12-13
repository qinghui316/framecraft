// The bundled font library (all SIL OFL 1.1). Typography carries most of a film's polish, so the
// agent should reach for a real typeface instead of the system default.
import { copyFileSync, existsSync, mkdirSync, readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { OmError, readSource, writeSource } from './project.js';

const LIB = resolve(fileURLToPath(import.meta.url), '../../../fonts');
export const library = () => JSON.parse(readFileSync(join(LIB, 'index.json'), 'utf8'));
export const fontFaceRule = (f, prefix = 'assets/fonts') =>
  `@font-face { font-family: "${f.family}"; src: url("${prefix}/${f.file}") format("woff"); font-weight: ${f.weight}; font-style: ${f.style}; }`;

export function copyFaces(dir, faces) {
  mkdirSync(dir, { recursive: true });
  for (const f of faces) copyFileSync(join(LIB, f.file), join(dir, f.file));
  for (const extra of ['OFL.txt', 'LICENSES.md']) {
    if (!existsSync(join(dir, extra))) copyFileSync(join(LIB, extra), join(dir, extra));
  }
}

export function families() {
  const map = new Map();
  for (const f of library()) {
    if (!map.has(f.family)) map.set(f.family, { family: f.family, note: f.note || '', faces: [] });
    map.get(f.family).faces.push(`${f.weight.replace(' ', '–')}${f.style === 'italic' ? 'i' : ''}`);
  }
  return [...map.values()];
}

const FONT_BLOCK = /<style\b[^>]*\sid\s*=\s*["']om-fonts["'][^>]*>([\s\S]*?)<\/style>/i;

export function declareFaces(html, faces, { existingOnly = false } = {}) {
  const block = FONT_BLOCK.exec(html);
  if (!block && existingOnly) return html;
  const missing = new Map(faces.map((face) => [face.file, fontFaceRule(face)]));
  const rules = (block?.[1] ?? '').replace(/@font-face\s*{[^}]*src:\s*url\(\s*["']?(?:\.\/)?assets\/fonts\/([^"')\s]+)["']?\s*\)[^}]*}/gi, (rule, file) => {
    const latest = missing.get(file);
    missing.delete(file);
    return latest ?? rule;
  });
  const added = missing.size ? `\n${[...missing.values()].join('\n')}\n` : '';
  if (block) {
    const opening = /^<style\b[^>]*>/i.exec(block[0])[0];
    return html.replace(block[0], () => `${opening}${rules}${added}</style>`);
  }
  const css = `<style id="om-fonts">${added}</style>`;
  if (/<\/head>/i.test(html)) return html.replace(/<\/head>/i, (m) => `${css}\n${m}`);
  throw new OmError('index.html has no <head>');
}

// Copy a family into <project>/assets/fonts and declare it in one managed <style id="om-fonts"> block.
export function addFamily(project, name) {
  const faces = library().filter((f) => f.family.toLowerCase() === name.toLowerCase());
  if (!faces.length) throw new OmError(`no font "${name}" — run \`om fonts\` to list them`);
  const { html, token } = readSource(project);
  const next = declareFaces(html, faces);
  copyFaces(join(project.root, 'assets', 'fonts'), faces);
  if (next !== html) writeSource(project, next, token, `font ${faces[0].family}`);
  return { family: faces[0].family, faces: faces.map((f) => `${f.weight}${f.style === 'italic' ? ' italic' : ''}`) };
}
