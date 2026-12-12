import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { createDoorstepClient } from '../packages/shared/src/api.ts';
import type { components } from '../packages/shared/src/api-types.ts';

type Run = components['schemas']['ImageryRunInput'];
const password = process.env.DOORSTEP_SMOKE_ADMIN_PASSWORD;
assert.ok(password, 'Use the disposable stack administrator password.');
const api = createDoorstepClient(process.env.DOORSTEP_SMOKE_ORIGIN ?? 'http://127.0.0.1:18080');
const admin = (await api.POST('/auth/login', { body: { username: 'admin', password } })).data;
const mapper = (await api.POST('/auth/login', { body: { username: 'mapper-1', password: 'changeme' } })).data;
assert.ok(admin && mapper);
const headers = { Authorization: 'Bearer ' + admin.accessToken };
const mapperHeaders = { Authorization: 'Bearer ' + mapper.accessToken };
const zoneId = (await api.GET('/zones', { headers: mapperHeaders })).data?.[0].id;
assert.ok(zoneId);
const device = randomUUID();
await api.POST('/devices', { headers: mapperHeaders, body: { deviceId: device, label: 'Imagery smoke' } });
const deviceHeader = { 'X-Device-Id': device };
const { data: zone } = await api.GET('/zones/{zoneId}/package', {
  headers: mapperHeaders, params: { path: { zoneId }, header: deviceHeader },
});
assert.ok(zone);
const shift = (parseInt(randomUUID().slice(0, 7), 16) / 0xfffffff) * 0.0003;
function square(x: number, y: number, side = 0.000001): components['schemas']['Polygon'] {
  return { type: 'Polygon', coordinates: [[[x, y], [x+side, y], [x+side, y+side], [x, y+side], [x, y]]] };
}
const body: Run = {
  runKey: 'fixture-' + randomUUID(), zoneId,
  baseline: { years: [2020, 2023], ran: true },
  recent: { ran: true, earlierWindow: '2024-01-01/2024-03-01', recentWindow: '2025-01-01/2025-03-01' },
  cells: [
    { cell: square(77.5914 + shift, 12.9702), signals: ['baseline'], rank: 999, baselineDelta: 2 },
    { cell: square(77.5914 + shift, 12.9703), signals: ['baseline', 'recent'], rank: 0.1, baselineDelta: 1, recentScore: 0.2 },
  ],
};
const ingest = (value: Run) => api.POST('/imagery/runs', { headers, body: value });
const invalid = await ingest({ ...body, cells: [...body.cells, { cell: square(0, 0), signals: ['baseline'], rank: 1 }] });
assert.equal(invalid.response.status, 422);
const prior = await api.GET('/imagery/runs', { headers, params: { query: { zoneId } } });
assert.ok(!prior.data?.some(run => run.runKey === body.runKey));
assert.equal((await ingest({ ...body, recent: { ...body.recent, recentWindow: '2025-02-01/2025-04-01' } })).response.status, 422);
const first = await ingest(body);
assert.equal(first.response.status, 201, JSON.stringify(first.error));
assert.ok(first.data?.createdTaskIds.length === 2);
assert.deepEqual(first.data.cells[0].signals, ['baseline', 'recent']);
assert.ok(first.data.cells[0].rank > first.data.cells[1].rank);
const repeat = await ingest(body);
assert.equal(repeat.response.status, 200);
assert.deepEqual(repeat.data, first.data);
const overlap = await ingest({ ...body, runKey: 'fixture-overlap-' + randomUUID(), cells: [body.cells[1]] });
assert.deepEqual(overlap.data?.updatedTaskIds, [first.data.createdTaskIds[0]]);
assert.deepEqual(overlap.data?.createdTaskIds, []);
const task = await api.GET('/tasks/{taskId}', { headers: mapperHeaders, params: { path: { taskId: first.data.createdTaskIds[0] } } });
assert.equal(task.data?.priority, 3);
assert.equal(task.data?.target.type, 'zone_cell');
assert.equal(task.data.evidence.length, 2);
const changes = await api.GET('/sync/pull', {
  headers: mapperHeaders, params: { header: deviceHeader, query: { cursor: zone.cursor } },
});
assert.ok(changes.data?.changes.some(item => item.entityId === task.data?.id));
const skipped = await ingest({ ...body, runKey: 'fixture-skipped-' + randomUUID(), cells: [],
  baseline: { years: [], ran: false }, recent: { ran: false, skippedReason: 'too few cloud-free scenes' } });
assert.equal(skipped.response.status, 201, JSON.stringify(skipped.error));
assert.deepEqual(skipped.data?.createdTaskIds, []);
console.log('Verified atomic invalid-run rejection, season alignment, two-signal rank, repeat import, overlapping evidence, and mapper delivery.');
