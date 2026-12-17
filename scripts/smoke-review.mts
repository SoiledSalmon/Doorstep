import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { createDoorstepClient } from '../packages/shared/src/api.ts';

const api = createDoorstepClient(process.env.DOORSTEP_SMOKE_ORIGIN ?? 'http://127.0.0.1:18000');
const mapper = await api.POST('/auth/login', { body: { username: 'mapper-1', password: 'changeme' } });
const adminPassword = process.env.DOORSTEP_SMOKE_ADMIN_PASSWORD;
assert.ok(adminPassword, 'Set DOORSTEP_SMOKE_ADMIN_PASSWORD for this smoke.');
const admin = await api.POST('/auth/login', { body: { username: 'admin', password: adminPassword } });
assert.ok(mapper.data && admin.data);
const mapperHeaders = { Authorization: 'Bearer ' + mapper.data.accessToken };
const adminHeaders = { Authorization: 'Bearer ' + admin.data.accessToken };
const device = randomUUID();
assert.equal((await api.POST('/devices', {
  headers: mapperHeaders, body: { deviceId: device, label: 'Review propagation smoke' },
})).response.status, 201);
const zoneId = mapper.data.account.zoneIds[0];
assert.ok(zoneId);
const deviceHeader = { 'X-Device-Id': device };
const { data: zone } = await api.GET('/zones/{zoneId}/package', {
  headers: mapperHeaders, params: { path: { zoneId }, header: deviceHeader },
});
assert.ok(zone);
const capturedAt = new Date().toISOString();
const positions = Array.from({ length: 100 }, (_, i) => ({
  lon: 77.5902 + Math.floor(i / 10) * 0.00017, lat: 12.9702 + (i % 10) * 0.00019, accuracyM: 4, capturedAt,
}));
const pin = positions.find(point => zone.structures.every(structure =>
  Math.hypot(point.lon - structure.centroid.coordinates[0], point.lat - structure.centroid.coordinates[1]) > 0.00012));
assert.ok(pin, 'Seed zone needs room for the synthetic duplicate pair');
const ids = [randomUUID(), randomUUID()];
const push = await api.POST('/sync/push', {
  headers: mapperHeaders, params: { header: deviceHeader },
  body: { operations: ids.map((structureId, index) => ({
    seq: index + 1, clientOpId: randomUUID(), type: 'structure.create' as const, capturedAt,
    payload: { structureId, zoneId, pin, material: 'concrete' as const, photoMissing: true },
  })) },
});
assert.deepEqual(push.data?.results.map(result => result.status), ['applied', 'applied'], JSON.stringify(push.error || push.data));

const { data: duplicates } = await api.GET('/review/items', {
  headers: adminHeaders, params: { query: { zoneId, lane: 'duplicate', limit: 500 } },
});
const item = duplicates?.data.find(row => row.structure.id === ids[0]);
assert.ok(item?.duplicateCandidateIds[0]);
const candidateId = item.duplicateCandidateIds[0];
const { data: candidate } = await api.GET('/review/duplicates/{candidateId}', {
  headers: adminHeaders, params: { path: { candidateId } },
});
assert.ok(candidate);
assert.deepEqual(new Set([candidate.structureA.id, candidate.structureB.id]), new Set(ids));

async function approve(structureId: string, version: number) {
  return api.POST('/review/approvals', {
    headers: adminHeaders, params: { header: { 'Idempotency-Key': randomUUID() } },
    body: { items: [{ structureId, version }] },
  });
}

const blocked = await approve(ids[0], item.structure.version);
assert.equal(blocked.data?.results[0].error?.error.code, 'DUPLICATE_UNDECIDED');
async function markDistinct() {
  return api.POST('/review/duplicates/{candidateId}/decision', {
    headers: adminHeaders, params: { path: { candidateId }, header: { 'Idempotency-Key': randomUUID() } },
    body: { decision: 'distinct', version: candidate!.version },
  });
}
assert.equal((await markDistinct()).data?.candidate.decision, 'distinct');
assert.equal((await markDistinct()).error?.error.code, 'ALREADY_DECIDED');
const result = await approve(ids[0], item.structure.version);
assert.equal(result.data?.results[0].status, 'issued', JSON.stringify(result.data));
const code = result.data?.results[0].code;
assert.ok(code);
assert.equal((await approve(ids[0], item.structure.version)).data?.results[0].error?.error.code, 'VERSION_CONFLICT');
const pulled = await api.GET('/sync/pull', {
  headers: mapperHeaders, params: { header: deviceHeader, query: { cursor: zone.cursor } },
});
assert.ok(pulled.data?.changes.some(change => change.entityId === ids[0] &&
  change.data && 'code' in change.data && change.data.code === code));
console.log('Duplicate review gated code issuance, rejected a stale decision, and delivered the issued code to the mapper.');
