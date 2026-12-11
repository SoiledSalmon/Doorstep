import assert from 'node:assert/strict';
import { test } from 'node:test';
import { serverOrigin } from '../../../apps/mobile/src/server.ts';

test('SY-15 accepts a server QR and normalizes its API prefix', () => {
  const url = 'https://pilot.example/api/v1/';
  assert.equal(serverOrigin('doorstep://server?u=' + encodeURIComponent(url)), 'https://pilot.example');
  assert.equal(serverOrigin('http://10.0.2.2:4010'), 'http://10.0.2.2:4010');
  assert.throws(() => serverOrigin('doorstep://server'));
  assert.throws(() => serverOrigin('https://user:secret@example.test/'));
  assert.throws(() => serverOrigin('https://example.test/unrelated/path'));
});
