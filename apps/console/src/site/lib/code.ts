// Illustrative short-code helper for the demo. Crockford-style alphabet, Luhn mod-32 check character.
export const ALPHABET = '0123456789ABCDEFGHJKMNPQRSTVWXYZ';
export const PHONETIC: Record<string, string> = {
  '0': 'Zero', '1': 'One', '2': 'Two', '3': 'Three', '4': 'Four', '5': 'Five', '6': 'Six', '7': 'Seven', '8': 'Eight', '9': 'Nine',
  A: 'Alfa', B: 'Bravo', C: 'Charlie', D: 'Delta', E: 'Echo', F: 'Foxtrot', G: 'Golf', H: 'Hotel', J: 'Juliett', K: 'Kilo',
  M: 'Mike', N: 'November', P: 'Papa', Q: 'Quebec', R: 'Romeo', S: 'Sierra', T: 'Tango', V: 'Victor', W: 'Whiskey',
  X: 'X-ray', Y: 'Yankee', Z: 'Zulu',
};

export function weights(six: string) {
  return [...six].map((ch, i) => {
    const idx = ALPHABET.indexOf(ch);
    const v = idx * (i % 2 === 0 ? 1 : 2);
    return { ch, idx, weighted: v, folded: Math.floor(v / 32) + (v % 32) };
  });
}
export function checkChar(six: string) {
  const sum = weights(six).reduce((s, r) => s + r.folded, 0);
  return ALPHABET[(32 - (sum % 32)) % 32];
}
export const makeCode = (prefix: string, body: string) => {
  const six = prefix + body;
  return `${prefix}-${body}-${checkChar(six)}`;
};

export const compact = (raw: string) =>
  raw.toUpperCase().replace(/[\s-]/g, '').replace(/O/g, '0').replace(/[IL]/g, '1');

export const pretty = (c: string) => {
  const s = compact(c).slice(0, 7);
  if (s.length <= 2) return s;
  if (s.length <= 6) return `${s.slice(0, 2)}-${s.slice(2)}`;
  return `${s.slice(0, 2)}-${s.slice(2, 6)}-${s.slice(6)}`;
};

export type CodeState = 'empty' | 'partial' | 'format' | 'checksum' | 'ok';
export function inspect(raw: string): { state: CodeState; code: string } {
  const c = compact(raw);
  if (!c.length) return { state: 'empty', code: '' };
  if ([...c].some(ch => !ALPHABET.includes(ch))) return { state: 'format', code: pretty(c) };
  if (c.length < 7) return { state: 'partial', code: pretty(c) };
  if (c.length > 7) return { state: 'format', code: pretty(c) };
  return { state: checkChar(c.slice(0, 6)) === c[6] ? 'ok' : 'checksum', code: pretty(c) };
}

export const spoken = (code: string) =>
  code.split('-').map(g => [...g].map(ch => PHONETIC[ch] ?? ch).join(' ')).join(', ');
