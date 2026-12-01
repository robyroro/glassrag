/** WCAG 2.x relative luminance and contrast ratio, and a reader for the token file. */

const HEX = /^#([0-9a-f]{6})$/i;

function channel(value: number): number {
  const c = value / 255;
  return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
}

export function relativeLuminance(hex: string): number {
  const match = HEX.exec(hex);
  if (!match?.[1]) {
    throw new Error(`expected a #rrggbb colour, got ${hex}`);
  }
  const digits = match[1];
  const [r, g, b] = [0, 2, 4].map((i) => channel(parseInt(digits.slice(i, i + 2), 16)));
  return 0.2126 * (r ?? 0) + 0.7152 * (g ?? 0) + 0.0722 * (b ?? 0);
}

export function contrastRatio(a: string, b: string): number {
  const [lighter, darker] = [relativeLuminance(a), relativeLuminance(b)].sort((x, y) => y - x);
  return ((lighter ?? 0) + 0.05) / ((darker ?? 0) + 0.05);
}

export type TokenTable = Record<string, { light: string; dark: string }>;

const TOKEN = /--([a-z0-9-]+):\s*light-dark\(\s*(#[0-9a-f]{6})\s*,\s*(#[0-9a-f]{6})\s*\)/gi;

export function parseTokens(css: string): TokenTable {
  const table: TokenTable = {};
  for (const [, name, light, dark] of css.matchAll(TOKEN)) {
    if (name && light && dark) {
      table[name] = { light: light.toLowerCase(), dark: dark.toLowerCase() };
    }
  }
  return table;
}
