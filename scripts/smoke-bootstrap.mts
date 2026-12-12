import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { createDoorstepClient } from '../packages/shared/src/api.ts';
import type { components } from '../packages/shared/src/api-types.ts';

const api = createDoorstepClient(process.env.DOORSTEP_SMOKE_ORIGIN ?? 'http://127.0.0.1:18000');
const adminPassword = process.env.DOORSTEP_SMOKE_ADMIN_PASSWORD;
assert.ok(adminPassword, 'Set the disposable stack administrator password for this smoke.');
const admin = (await api.POST('/auth/login', { body: { username: 'admin', password: adminPassword } })).data;
const mapper = (await api.POST('/auth/login', { body: { username: 'mapper-1', password: 'changeme' } })).data;
assert.ok(admin && mapper);
const adminHeaders = { Authorization: 'Bearer ' + admin.accessToken };
const mapperHeaders = { Authorization: 'Bearer ' + mapper.accessToken };
const zoneId = mapper.account.zoneIds[0];
const path = { zoneId };
const device = randomUUID();
const header = { 'X-Device-Id': device };
assert.equal((await api.POST('/devices', { headers: mapperHeaders, body: { deviceId: device, label: 'Bootstrap smoke' } })).response.status, 201);
const packageForMapper = () => api.GET('/zones/{zoneId}/package', { headers: mapperHeaders, params: { path, header } });
const packageBefore = (await packageForMapper()).data;
assert.ok(packageBefore);

function square(lon: number, lat: number): components['schemas']['Polygon'] {
  const side = 0.00004;
  return { type: 'Polygon', coordinates: [[[lon, lat], [lon + side, lat], [lon + side, lat + side],
    [lon, lat + side], [lon, lat]]] };
}
const sourceId = randomUUID();
const outsideId = randomUUID();
const candidate = { sourceId, confidence: 0.8, footprint: square(77.591, 12.971) };
const outside = { sourceId: outsideId, confidence: 0.9, footprint: square(0, 0) };
const invalid = { sourceId: randomUUID(), confidence: 0.7, footprint: { type: 'Polygon' as const, coordinates: [[]] } };
const options = { headers: adminHeaders, params: { path } };
const outcomes = () => api.GET('/zones/{zoneId}/bootstrap-outcomes', options);
const before = (await outcomes()).data;
assert.ok(before);
assert.equal((await api.POST('/zones/{zoneId}/bootstrap-imports', {
  ...options, headers: mapperHeaders, body: { footprints: [candidate] },
})).response.status, 403);
assert.equal((await api.POST('/zones/{zoneId}/bootstrap-imports', {
  ...options, body: { footprints: [candidate, invalid] },
})).response.status, 422);
assert.deepEqual((await outcomes()).data, before);
const importBatch = () => api.POST('/zones/{zoneId}/bootstrap-imports', { ...options, body: { footprints: [candidate, outside] } });
const created = await importBatch();
assert.ok(created.data, JSON.stringify(created.error));
assert.equal(created.data.createdIds.length, 1);
assert.deepEqual(created.data.outsideSourceIds, [outsideId]);
const [structureId] = created.data.createdIds;
const repeat = await importBatch();
assert.deepEqual(repeat.data, { createdIds: [], existingSourceIds: [sourceId], outsideSourceIds: [outsideId] });
const published = (await packageForMapper()).data?.structures.find(item => item.id === structureId);
assert.equal(published?.status, 'candidate');
assert.equal(published.bootstrapConfidence, 0.8);
assert.equal(published.code, null);
const pull = await api.GET('/sync/pull', {
  headers: mapperHeaders, params: { header, query: { cursor: packageBefore.cursor } },
});
assert.ok(pull.data?.changes.some(change => change.entityId === structureId));
const rejected = await api.POST('/sync/push', {
  headers: mapperHeaders, params: { header },
  body: { operations: [{ seq: 1, clientOpId: randomUUID(), capturedAt: new Date().toISOString(),
    type: 'candidate.reject', payload: { structureId, reason: 'no_building' } }] },
});
assert.equal(rejected.data?.results[0]?.status, 'applied', JSON.stringify(rejected.data));
assert.equal((await outcomes()).data?.rejected, before.rejected + 1);
assert.deepEqual((await importBatch()).data?.existingSourceIds, [sourceId]);
assert.ok(!(await packageForMapper()).data?.structures.some(item => item.id === structureId));
console.log('Verified atomic rejection of invalid batches, admin-only import, repeat import, mapper delivery, and preserved rejection.');
