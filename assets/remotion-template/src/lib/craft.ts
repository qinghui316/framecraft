/** Material and typography values adapted from OneCut's visual-craft.md. */
export interface MaterialFamily {
  background: string;
  surface: string;
  ink: string;
  overheadLight: string;
  rimLight: string;
  shadows: readonly string[];
  edge: {widthPx: number; color: string};
  highlight: string;
  grainOpacity: readonly [min: number, max: number];
  tabletop?: {background: string; surface: string; edge: string};
  pbr?: {
    key: {color: string; intensity: number; position: readonly [number, number, number]};
    fill: {color: string; intensity: number; position: readonly [number, number, number]};
    rim: {color: string; intensity: number; position: readonly [number, number, number]};
    roughness: readonly [min: number, max: number];
    toneMapping: 'ACESFilmic';
  };
}

export type MaterialFamilyName = 'studio-light' | 'studio-dark' | 'editorial-matte' | 'graphic-flat' | '3d-pbr';

export const MATERIAL_FAMILIES = {
  'studio-light': {
    background: '#e9ecf1', surface: '#f8f9fb', ink: '#202738',
    overheadLight: 'radial-gradient(ellipse at 50% 8%, #ffffff80, #ffffff00 72%)',
    rimLight: '#ffffff50',
    shadows: ['0 1px 3px #202d4724', '0 12px 36px #25324a18'],
    edge: {widthPx: 1, color: '#a1aec050'}, highlight: 'inset 0 1px 0 #ffffffdc',
    grainOpacity: [0.014, 0.018],
  },
  'studio-dark': {
    background: '#131721', surface: '#202637', ink: '#f2f5fc',
    overheadLight: 'radial-gradient(ellipse at 50% 0%, #718cbe36, #718cbe00 70%)',
    rimLight: '#9ebbf047',
    shadows: ['0 2px 4px #03050a99', '0 16px 42px #03050a73'],
    edge: {widthPx: 1, color: '#bfcef330'}, highlight: 'inset 0 1px 0 #ffffff1a',
    grainOpacity: [0.014, 0.018],
  },
  'editorial-matte': {
    background: '#e9dbca', surface: '#f5ebda', ink: '#34281f',
    overheadLight: 'radial-gradient(ellipse at 45% 8%, #fff8e7a0, #fff8e700 75%)',
    rimLight: 'none', shadows: ['0 3px 10px #52382224'],
    edge: {widthPx: 1, color: '#98806a'}, highlight: 'none',
    grainOpacity: [0.018, 0.022],
    tabletop: {background: '#b99572', surface: '#d8bb95', edge: '#846248'},
  },
  'graphic-flat': {
    background: '#263cae', surface: '#f5efda', ink: '#151b3d',
    overheadLight: 'none', rimLight: 'none', shadows: [],
    edge: {widthPx: 2, color: '#151b3d'}, highlight: 'none',
    grainOpacity: [0, 0.02], // 0 for vector color, 0.02 for a print texture.
  },
  '3d-pbr': {
    background: '#252a32', surface: '#818b98', ink: '#f1f4f8',
    overheadLight: 'linear-gradient(180deg, #7b869630, #7b869600 72%)',
    rimLight: '#b5ccf3', shadows: ['0 2px 6px #090c1570', '0 18px 40px #090c1540'],
    edge: {widthPx: 0, color: '#65707d'}, highlight: 'specular',
    grainOpacity: [0.014, 0.022],
    pbr: {
      key: {color: '#fff2e1', intensity: 3, position: [-3, 6, 4]},
      fill: {color: '#d2e0ff', intensity: 1.2, position: [5, 3, 2]},
      rim: {color: '#b5ccf3', intensity: 2, position: [0, 4, -5]},
      roughness: [0.12, 0.85], toneMapping: 'ACESFilmic',
    },
  },
} as const satisfies Record<MaterialFamilyName, MaterialFamily>;

export function concentricRadius(innerRadius: number, padding: number): number {
  const radius = innerRadius + padding;
  if (innerRadius < 0 || padding < 0 || !Number.isFinite(radius)) {
    throw new RangeError('Radius and padding must be finite and nonnegative, with a finite sum');
  }
  return radius;
}

export type TypographyRole = 'hero' | 'title' | 'body' | 'label';
export interface Typeface {
  fontFamily: string;
  fontWeight: number;
  letterSpacing: string;
}
export interface OpticalTypography {
  fontSizePx: number;
  lineHeight: number;
  fontVariantNumeric: 'tabular-nums';
  serif: {latin: Typeface; cjk: Typeface};
  sans: {latin: Typeface; cjk: Typeface};
}

export function opticalTypography(fontSizePx: number, role: TypographyRole): OpticalTypography {
  if (!Number.isFinite(fontSizePx) || fontSizePx <= 0) throw new RangeError('Font size must be finite and positive');
  const display = role === 'hero' || role === 'title';
  const displaySize = Math.min(1, Math.max(0, (fontSizePx - 64) / 56));
  const latinTracking = display ? `${(-0.025 - 0.015 * displaySize).toFixed(3)}em` : '0em';
  const cjkTracking = display ? `${(-0.01 * displaySize).toFixed(3)}em` : '0em';
  const lineHeight = display ? Number((1.08 - 0.13 * displaySize).toFixed(3)) : role === 'body' ? 1.4 : 1.2;
  return {
    fontSizePx, lineHeight, fontVariantNumeric: 'tabular-nums',
    serif: {
      latin: {fontFamily: 'Cormorant Garamond, Georgia, serif', fontWeight: 500, letterSpacing: latinTracking},
      cjk: {fontFamily: 'Noto Sans SC, sans-serif', fontWeight: 500, letterSpacing: cjkTracking},
    },
    sans: {
      latin: {fontFamily: 'Inter, Arial, sans-serif', fontWeight: display ? 700 : 500, letterSpacing: latinTracking},
      cjk: {fontFamily: 'Noto Sans SC, sans-serif', fontWeight: display ? 700 : 500, letterSpacing: cjkTracking},
    },
  };
}

export function checkScaleHierarchy(heroPx: number, bodyPx: number): boolean {
  return Number.isFinite(heroPx) && Number.isFinite(bodyPx) && bodyPx > 0 && heroPx / bodyPx >= 2.2;
}

/** Generate once per look and tile as a static background at native tile size. */
export function antiBandingGrainSvg(seed = 1, opacity = 0.018): string {
  if (!Number.isFinite(seed)) throw new RangeError('Grain seed must be finite');
  if (!Number.isFinite(opacity) || opacity < 0 || opacity > 1) throw new RangeError('Grain opacity must be in [0, 1]');
  // A fixed-seed LCG drives two one-pixel ink paths, one light and one dark.
  // The alpha is baked into the asset so every frame gets the same grain.
  const size = 32;
  let state = seed >>> 0;
  const dark: string[] = [];
  const light: string[] = [];
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
      const ink = (state >>> 31) === 0 ? dark : light;
      ink.push(`M${x} ${y}h1v1h-1z`);
    }
  }
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size}" viewBox="0 0 ${size} ${size}" shape-rendering="crispEdges"><g opacity="${opacity}"><path fill="black" d="${dark.join('')}"/><path fill="white" d="${light.join('')}"/></g></svg>`;
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

/** OneCut studio presets from looks/looks.json (MIT, see craft-gallery/LICENSE-MIT.txt). */
export type StudioLookName = 'paper' | 'dusk' | 'tabletop' | 'ultramarine' | 'riso' | 'ember' |
  'thermal' | 'porcelain' | 'obsidian' | 'studio-glass' | 'editorial-cn';

export interface StudioLookFont {
  readonly face: string;
  readonly weight: number;
  /** Tracking in em. */
  readonly tracking: number;
}

export interface StudioLook {
  readonly ground: string;
  readonly deep: string;
  readonly card: string;
  readonly line: string;
  readonly mute: string;
  readonly ink: string;
  readonly accent: string;
  readonly accent2: string;
  readonly materialFamily: MaterialFamilyName;
  readonly displayFont: StudioLookFont;
  readonly bodyFont: StudioLookFont;
  readonly monoFont: StudioLookFont;
}

const studioMono = {face: 'Inter', weight: 500, tracking: 0} as const;

export const STUDIO_LOOKS = {
  paper: {
    ground: '#f8f7f2', deep: '#ece8df', card: '#ffffff', line: '#e3ded2',
    mute: '#716d63', ink: '#1b1a17', accent: '#11764c', accent2: '#9d3136',
    materialFamily: 'editorial-matte',
    displayFont: {face: 'Playfair Display', weight: 700, tracking: -0.025},
    bodyFont: {face: 'Inter', weight: 500, tracking: -0.01}, monoFont: studioMono,
  },
  dusk: {
    ground: '#171521', deep: '#0b0911', card: '#242032', line: '#413951',
    mute: '#9d96ad', ink: '#f1ebdf', accent: '#a491ff', accent2: '#edc66e',
    materialFamily: 'studio-dark',
    displayFont: {face: 'Poppins', weight: 700, tracking: -0.035},
    bodyFont: {face: 'Inter', weight: 450, tracking: -0.01}, monoFont: studioMono,
  },
  tabletop: {
    ground: '#f0eae0', deep: '#dcd3c6', card: '#fdfaf5', line: '#d3c8ba',
    mute: '#6c6257', ink: '#231d18', accent: '#bc422b', accent2: '#286d55',
    materialFamily: 'editorial-matte',
    displayFont: {face: 'Inter', weight: 750, tracking: -0.035},
    bodyFont: {face: 'Inter', weight: 500, tracking: -0.015}, monoFont: studioMono,
  },
  ultramarine: {
    ground: '#293cce', deep: '#14218e', card: '#202ba9', line: '#656fe4',
    mute: '#c2cbfc', ink: '#ffffff', accent: '#ffdc57', accent2: '#ff9e79',
    materialFamily: 'graphic-flat',
    displayFont: {face: 'Archivo Black', weight: 400, tracking: -0.032},
    bodyFont: {face: 'Inter', weight: 500, tracking: -0.01}, monoFont: studioMono,
  },
  riso: {
    ground: '#f3ebd9', deep: '#ded0b8', card: '#fff9ed', line: '#d8ccb5',
    mute: '#71655b', ink: '#2c2530', accent: '#bb2377', accent2: '#205bb8',
    materialFamily: 'graphic-flat',
    displayFont: {face: 'Roboto Condensed', weight: 850, tracking: -0.015},
    bodyFont: {face: 'Inter', weight: 500, tracking: 0}, monoFont: studioMono,
  },
  ember: {
    ground: '#fcf6ee', deep: '#efe0cd', card: '#fffaf3', line: '#dfceba',
    mute: '#806959', ink: '#312219', accent: '#b84323', accent2: '#c36a27',
    materialFamily: 'editorial-matte',
    displayFont: {face: 'Cormorant Garamond', weight: 700, tracking: -0.02},
    bodyFont: {face: 'Inter', weight: 450, tracking: -0.005}, monoFont: studioMono,
  },
  thermal: {
    ground: '#ebe9e6', deep: '#d8d3cd', card: '#faf9f7', line: '#d6d0ce',
    mute: '#665d62', ink: '#221e24', accent: '#ac303d', accent2: '#514bb6',
    materialFamily: 'graphic-flat',
    displayFont: {face: 'Anton', weight: 400, tracking: 0.01},
    bodyFont: {face: 'Roboto Condensed', weight: 500, tracking: 0.005}, monoFont: studioMono,
  },
  porcelain: {
    ground: '#f8f9fa', deep: '#eceff2', card: '#ffffff', line: '#e2e6eb',
    mute: '#5c6370', ink: '#111318', accent: '#15803d', accent2: '#86efac',
    materialFamily: 'studio-light',
    displayFont: {face: 'Inter', weight: 700, tracking: -0.025},
    bodyFont: {face: 'Inter', weight: 500, tracking: -0.01}, monoFont: studioMono,
  },
  obsidian: {
    ground: '#0b0c10', deep: '#050608', card: '#14161e', line: '#272b38',
    mute: '#949ba8', ink: '#f3f4f6', accent: '#34d399', accent2: '#10b981',
    materialFamily: 'studio-dark',
    displayFont: {face: 'Inter', weight: 700, tracking: -0.025},
    bodyFont: {face: 'Inter', weight: 500, tracking: -0.01}, monoFont: studioMono,
  },
  'studio-glass': {
    ground: '#fafafa', deep: '#eff1f5', card: '#ffffff', line: '#e4e7ec',
    mute: '#5f6672', ink: '#14171f', accent: '#2563eb', accent2: '#93c5fd',
    materialFamily: 'studio-light',
    displayFont: {face: 'Poppins', weight: 700, tracking: -0.025},
    bodyFont: {face: 'Inter', weight: 500, tracking: -0.01}, monoFont: studioMono,
  },
  'editorial-cn': {
    ground: '#faf8f5', deep: '#efeae2', card: '#ffffff', line: '#e4ddd3',
    mute: '#635d56', ink: '#1a1816', accent: '#15803d', accent2: '#b45309',
    materialFamily: 'editorial-matte',
    displayFont: {face: 'Playfair Display', weight: 700, tracking: -0.015},
    bodyFont: {face: 'Inter', weight: 500, tracking: -0.005}, monoFont: studioMono,
  },
} as const satisfies Record<StudioLookName, StudioLook>;
