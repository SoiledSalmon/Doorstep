import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { parse } from 'yaml';
import { messageForError } from '../src/errors.ts';

test('every contract error has a safe action and unknown codes use the generic message', () => {
  const contract = parse(readFileSync(new URL('../../../api/openapi.yaml', import.meta.url), 'utf8'));
  const generic = messageForError('UNRECOGNIZED_UPSTREAM_ERROR');
  for (const code of contract.components.schemas.ErrorCode.enum) {
    const message = messageForError(code);
    assert.ok(message && !message.includes(code), code);
    if (code !== 'INTERNAL_ERROR') assert.notEqual(message, generic, code);
  }
  assert.equal(messageForError('constructor'), generic);
});
