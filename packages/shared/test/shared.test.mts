import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { normalizeCode, spokenCode } from '../src/codes.ts';
import { isAllowedTestNumber } from '../src/test-number.ts';

const fixture = (name: string) =>
  JSON.parse(readFileSync(new URL('../../../fixtures/' + name, import.meta.url), 'utf8'));
const vectors = fixture('codes/vectors.json');

test('ID-09 and ID-10 shared code vectors', () => {
  for (const { code, spoken } of vectors.valid) {
    assert.deepEqual(normalizeCode(code), { code, unit: null });
    assert.equal(spokenCode(code), spoken);
  }
  for (const { input, code, unit } of vectors.normalise) {
    assert.deepEqual(normalizeCode(input), { code, unit });
  }
  for (const { input, error } of vectors.invalid) {
    assert.deepEqual(normalizeCode(input), { error });
  }
  for (const { code, unit, spoken } of vectors.spokenWithUnit) {
    assert.equal(spokenCode(code, unit), spoken);
  }
});

test('DS-20 refuses unset and formatted emergency destinations', () => {
  const denied: string[] = fixture('emergency-numbers.json').numbers;
  for (const number of denied) {
    for (const input of [number, '+91 ' + number, '0-' + number]) {
      assert.equal(isAllowedTestNumber(input, denied), false, input);
    }
  }
  assert.equal(isAllowedTestNumber('', denied), false);
  assert.equal(isAllowedTestNumber('abc', denied), false);
  assert.equal(isAllowedTestNumber('+91 90000-00001', denied), true);
});
