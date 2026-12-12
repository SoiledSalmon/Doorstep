export function isAllowedTestNumber(number: string | null | undefined, denyList: readonly string[]): boolean {
  const compact = number?.replace(/[\s-]/g, '') ?? '';
  if (!/^\+?\d+$/.test(compact) || denyList.length === 0) return false;
  const local = compact.replace(/^(\+91|0)/, '');
  return local.length > 0 && !denyList.includes(compact) && !denyList.includes(local);
}
