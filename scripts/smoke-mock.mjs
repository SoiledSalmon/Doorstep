import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import { dirname, join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { createDoorstepClient } from '../packages/shared/src/api.ts';

const require = createRequire(import.meta.url);
const manifest = require.resolve('@stoplight/prism-cli/package.json');
const cli = join(dirname(manifest), require(manifest).bin.prism);
const port = 4017;
const child = spawn(process.execPath, [
  cli, 'mock', 'build/mock-openapi.json', '--host', '127.0.0.1', '--port', String(port),
], { stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true });
let logs = '';
for (const output of [child.stdout, child.stderr]) output.on('data', chunk => { logs += chunk; });

try {
  const api = createDoorstepClient('http://127.0.0.1:' + port);
  let config;
  for (let attempt = 0; attempt < 80 && child.exitCode === null; attempt++) {
    try {
      ({ data: config } = await api.GET('/config', { headers: { Authorization: 'Bearer doorstep-prism-mapper' } }));
      if (config) break;
    } catch (error) {
      if (!(error instanceof TypeError)) throw error;
    }
    await delay(125);
  }
  assert.ok(config?.emergencyNumberDenyList.includes('112'), logs.split('\n').slice(-18).join('\n'));
  const { data: session } = await api.POST('/auth/login', {
    body: { username: 'pilot-mapper', password: 'fixture-only' },
  });
  assert.equal(session?.account.role, 'mapper');
  const { data: zones } = await api.GET('/zones', {
    headers: { Authorization: 'Bearer ' + session.accessToken },
  });
  assert.equal(zones?.[0].id, '00000000-0000-4000-8000-000000000001', logs.split('\n').slice(-18).join('\n'));
  console.log('Prism served typed configuration and the seeded zone through /api/v1');
} finally {
  child.kill();
}
