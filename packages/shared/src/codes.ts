import vectors from '../../../fixtures/codes/vectors.json' with { type: 'json' };

const { alphabet } = vectors;
const phonetic: Readonly<Record<string, string>> = vectors.phonetic;

type CodeResult =
  | { code: string; unit: number | null }
  | { error: 'CODE_FORMAT_INVALID' | 'CODE_CHECKSUM_INVALID' };

export function normalizeCode(input: string): CodeResult {
  const [rawCode, rawUnit, extra] = input.split('/');
  const compact = rawCode.toUpperCase().replace(/[ \t-]/g, '').replace(/O/g, '0').replace(/[IL]/g, '1');
  const unitText = rawUnit?.trim();
  const unit = unitText ? Number(unitText) : null;
  if (extra !== undefined || compact.length !== 7 ||
      [...compact].some(char => !alphabet.includes(char)) ||
      (unit !== null && (!/^\d+$/.test(unitText!) || unit < 1 || unit > 999))) {
    return { error: 'CODE_FORMAT_INVALID' };
  }

  let sum = 0;
  for (let index = 0; index < compact.length; index++) {
    const value = alphabet.indexOf(compact[index]) * (index % 2 === 0 ? 1 : 2);
    sum += Math.floor(value / 32) + value % 32;
  }
  if (sum % 32 !== 0) return { error: 'CODE_CHECKSUM_INVALID' };
  return { code: `${compact.slice(0, 2)}-${compact.slice(2, 6)}-${compact[6]}`, unit };
}

export function spokenCode(code: string, unit: number | null = null): string {
  const speak = (group: string) => [...group].map(char => phonetic[char]).join(' ');
  const spoken = code.split('-').map(speak).join(', ');
  return unit === null ? spoken : `${spoken}, unit ${speak(String(unit))}`;
}
