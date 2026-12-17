import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { createDoorstepClient } from '../packages/shared/src/api.ts';
import { fixtureJpeg } from './smoke-fixture-jpeg.mts';
import type { components } from '../packages/shared/src/api-types.ts';

const api = createDoorstepClient(process.env.DOORSTEP_SMOKE_ORIGIN ?? 'http://127.0.0.1:18080');
const key = () => ({ 'Idempotency-Key': randomUUID() });
const signIn = async (username: string, password = 'changeme') => {
  const { data } = await api.POST('/auth/login', { body: { username, password } });
  assert.ok(data);
  return { headers: { Authorization: 'Bearer ' + data.accessToken }, session: data };
};
const adminPassword = process.env.DOORSTEP_SMOKE_ADMIN_PASSWORD;
assert.ok(adminPassword, 'Set DOORSTEP_SMOKE_ADMIN_PASSWORD for this smoke.');
const [mapper, peer, admin, dispatcher] = await Promise.all([
  signIn('mapper-1'), signIn('mapper-2'), signIn('admin', adminPassword), signIn('dispatcher-1'),
]);
const zoneId = mapper.session.account.zoneIds[0];
assert.ok(zoneId);
const enrolled = async (headers: typeof mapper.headers) => {
  const deviceId = randomUUID();
  assert.equal((await api.POST('/devices', { headers, body: { deviceId, label: 'Registry lifecycle smoke' } })).response.status, 201);
  return { headers, params: { header: { 'X-Device-Id': deviceId } } };
};
const first = await enrolled(mapper.headers);
const second = await enrolled(peer.headers);
const capture = (options: typeof first) => api.GET('/zones/{zoneId}/package', {
  ...options, params: { ...options.params, path: { zoneId } },
});
const zone = (await capture(first)).data;
assert.ok(zone);
const capturedAt = new Date().toISOString();
const pin = Array.from({ length: 100 }, (_, index) => ({
  lon: 77.5902 + Math.floor(index / 10) * 0.00017, lat: 12.9702 + (index % 10) * 0.00019, accuracyM: 4, capturedAt,
})).find(point => zone.structures.every(item => Math.hypot(
  point.lon - item.centroid.coordinates[0], point.lat - item.centroid.coordinates[1],
) > 0.00012));
assert.ok(pin);
const structureId = randomUUID();
const unitId = randomUUID();
const serviceRecordId = randomUUID();
const path = { structureId };
const push = (options: typeof first, operations: components['schemas']['SyncOperation'][]) =>
  api.POST('/sync/push', { ...options, body: { operations } });
const base = (seq: number) => ({ seq, clientOpId: randomUUID(), capturedAt });
const created = await push(first, [
  { ...base(1), type: 'structure.create', payload: { structureId, zoneId, pin, material: 'brick', photoMissing: true } },
  { ...base(2), type: 'unit.upsert', payload: { structureId, unitId, number: 2 } },
  { ...base(3), type: 'service_record.upsert', payload: { serviceRecordId, unitId, type: 'water',
    source: 'Shared tap', supplyHours: 2.5, quality: 'fair' } },
]);
assert.deepEqual(created.data?.results.map(item => item.status), ['applied', 'applied', 'applied'], JSON.stringify(created.data ?? created.error));
const get = () => api.GET('/structures/{structureId}', { headers: mapper.headers, params: { path } });
const initial = (await get()).data;
assert.ok(initial);
const approval = await api.POST('/review/approvals', {
  headers: admin.headers, params: { header: key() }, body: { items: [{ structureId, version: initial.version }] },
});
assert.equal(approval.data?.results[0].status, 'issued', JSON.stringify(approval.data ?? approval.error));
const code = approval.data?.results[0].code;
assert.ok(code);
const card = await api.GET('/units/{unitId}/code-card', { headers: mapper.headers, params: { path: { unitId } } });
assert.equal(card.data?.code, code);
assert.equal(card.data?.unitNumber, 2);
const approved = (await get()).data;
assert.ok(approved);
const change = (seq: number, colour: string) => ({
  ...base(seq), type: 'structure.update' as const, payload: { structureId, baseVersion: approved.version, fields: { colour } },
});
assert.equal((await push(first, [change(4, 'Blue')])).data?.results[0].status, 'applied');
assert.equal((await push(second, [change(1, 'Green')])).data?.results[0].status, 'applied');
assert.equal((await get()).data?.colour, 'Green');
const reviews = () => api.GET('/review/edits', { headers: admin.headers, params: { query: { limit: 200 } } });
const conflict = (await reviews()).data?.data.find(item => item.structureId === structureId && item.kind === 'field_conflict');
assert.ok(conflict);
assert.equal(conflict.proposedValue, 'Blue');
assert.equal(conflict.currentValue, 'Green');
const decision = await api.POST('/review/edits/{editReviewId}/decision', {
  headers: admin.headers, params: { path: { editReviewId: conflict.id }, header: key() }, body: { decision: 'apply' },
});
assert.equal(decision.data?.state, 'resolved', JSON.stringify(decision.error));
assert.equal((await get()).data?.colour, 'Blue');
const history = await api.GET('/structures/{structureId}/history', { headers: admin.headers, params: { path } });
assert.ok(history.data?.data.some(row => row.outcome === 'lost_conflict' && row.value === 'Blue' && row.capturedAt));
assert.equal((await push(first, [{ ...base(5), type: 'service_record.verify',
  payload: { serviceRecordId, stillTrue: true } }])).data?.results[0].status, 'applied');
const services = (headers: typeof mapper.headers) => api.GET('/structures/{structureId}/service-records', { headers, params: { path } });
assert.equal((await services(dispatcher.headers)).response.status, 403);
const measurement = (await services(admin.headers)).data?.find(row => row.id === serviceRecordId);
assert.equal(measurement?.supplyHours, 2.5);
assert.equal(measurement?.verificationMethod, 'still_true_check');
assert.ok((await capture(second)).data?.serviceRecords?.some(row => row.id === serviceRecordId));

const photoId = randomUUID();
const jpeg = fixtureJpeg(Buffer.from('Registry photo ' + photoId));
const sha256 = createHash('sha256').update(jpeg).digest('hex');
const photoPath = { photoId };
assert.equal((await push(first, [{ ...base(6), type: 'photo.attach', payload: {
  ownerType: 'structure', ownerId: structureId,
  photo: { photoId, kind: 'building', sha256, sizeBytes: jpeg.length, capturedAt },
} }])).data?.results[0].status, 'applied');
const upload = await api.PUT('/photos/{photoId}', {
  headers: { ...mapper.headers, 'Content-Type': 'image/jpeg' },
  params: { path: photoPath, header: { 'X-Content-Sha256': sha256 } },
  body: jpeg.toString('base64'), bodySerializer: () => new Blob([Uint8Array.from(jpeg)], { type: 'image/jpeg' }),
});
assert.equal(upload.response.status, 201, JSON.stringify(upload.error));
const flag = { headers: mapper.headers, params: { path: photoPath, header: key() }, body: { reason: 'face' as const } };
assert.equal((await api.POST('/photos/{photoId}/flags', flag)).response.status, 201);
assert.equal((await api.POST('/photos/{photoId}/flags', flag)).response.status, 201);
const removal = { params: { path: photoPath, query: { reason: 'face' as const } } };
assert.equal((await api.DELETE('/photos/{photoId}', { ...removal, headers: mapper.headers })).response.status, 403);
assert.equal((await api.DELETE('/photos/{photoId}', { ...removal, headers: admin.headers })).response.status, 204);
assert.equal((await api.DELETE('/photos/{photoId}', { ...removal, headers: admin.headers })).response.status, 204);
assert.ok(!(await get()).data?.photoIds.includes(photoId));
for (const variant of ['thumbnail', 'original'] as const) {
  const removed = await api.GET('/photos/{photoId}', { headers: admin.headers,
    params: { path: photoPath, query: { variant } } });
  assert.equal(removed.response.status, 410);
}

const start = (await capture(second)).data;
assert.ok(start);
const claim = await api.POST('/units/{unitId}/claim-codes', {
  headers: mapper.headers, params: { path: { unitId }, header: key() },
});
assert.ok(claim.data);
const linked = await api.POST('/residents/claims', {
  params: { header: key() }, body: { claimCode: claim.data.claimCode, deviceId: randomUUID() },
});
assert.ok(linked.data);
const request = { headers: admin.headers, params: { path, header: key() }, body: { reason: 'demolished' as const } };
const retired = await api.POST('/structures/{structureId}/retirement', request);
assert.equal(retired.data?.retiredCode?.code, code, JSON.stringify(retired.error));
assert.ok(retired.data.unboundBindingIds.includes(linked.data.binding.id));
assert.deepEqual((await api.POST('/structures/{structureId}/retirement', request)).data, retired.data);
const lookup = await api.GET('/codes/lookup', { headers: dispatcher.headers, params: { query: { q: code } } });
assert.equal(lookup.data?.status, 'retired');
assert.equal(lookup.data.structure, undefined);
const after = await api.GET('/sync/pull', {
  ...second, params: { ...second.params, query: { cursor: start.cursor } },
});
assert.ok(after.data?.changes.some(row => row.entityId === structureId && row.action === 'archive'));
assert.ok(after.data?.changes.some(row => row.entityType === 'retired_code' && row.entityId === code));
assert.equal((await push(first, [change(7, 'Orange')])).data?.results[0].status, 'sent_for_review');
assert.ok((await reviews()).data?.data.some(row => row.structureId === structureId && row.kind === 'edit_on_retired'));
if (adminPassword) {
  const admin = await api.POST('/auth/login', { body: { username: 'admin', password: adminPassword } });
  assert.ok(admin.data);
  const adminHeaders = { Authorization: 'Bearer ' + admin.data.accessToken };
  const zonePath = { zoneId };
  assert.equal((await api.GET('/zones/{zoneId}', { headers: mapper.headers, params: { path: zonePath } })).data?.id, zoneId);
  const gateBody = { label: 'Temporary access fixture', kind: 'other' as const,
    location: { type: 'Point' as const, coordinates: [pin.lon, pin.lat] } };
  const createdGate = await api.POST('/zones/{zoneId}/access-points', {
    headers: adminHeaders, params: { path: zonePath, header: key() }, body: gateBody,
  });
  assert.ok(createdGate.data, JSON.stringify(createdGate.error));
  const gatePath = { accessPointId: createdGate.data.id };
  const moved = await api.PATCH('/access-points/{accessPointId}', {
    headers: adminHeaders, params: { path: gatePath }, body: { ...gateBody, label: 'Updated access fixture' },
  });
  assert.equal(moved.data?.label, 'Updated access fixture', JSON.stringify(moved.error));
  const gateFound = (await capture(second)).data;
  assert.ok(gateFound?.accessPoints.some(item => item.id === gatePath.accessPointId));
  assert.equal((await api.DELETE('/access-points/{accessPointId}', { headers: adminHeaders, params: { path: gatePath } })).response.status, 204);
  const changesAfterArchive = await api.GET('/sync/pull', {
    ...second, params: { ...second.params, query: { cursor: gateFound!.cursor } },
  });
  assert.ok(changesAfterArchive.data?.changes.some(item => item.entityId === gatePath.accessPointId && item.action === 'archive'));
  const deviceId = second.params.header['X-Device-Id'];
  const counts = { pendingOps: 2, pendingPhotos: 1, pendingConsents: 1, reportedAt: capturedAt };
  const deviceStatus = await api.POST('/sync/status', { ...second, body: counts });
  assert.ok(deviceStatus.data, JSON.stringify(deviceStatus.error));
  const revokeRequest = { headers: adminHeaders, params: { path: { deviceId }, header: key() } };
  const revoked = await api.POST('/devices/{deviceId}/revoke', revokeRequest);
  assert.equal(revoked.data?.device.status, 'revoked', JSON.stringify(revoked.error));
  assert.equal(revoked.data.atRisk.pendingConsents, 1);
  assert.deepEqual((await api.POST('/devices/{deviceId}/revoke', revokeRequest)).data, revoked.data);
  const audit = await api.GET('/audit', { headers: adminHeaders, params: { query: { targetId: deviceId, action: 'device.revoke' } } });
  assert.equal(audit.data?.data.length, 1);
  assert.equal((await capture(second)).response.status, 403);
}

console.log('Verified conflicting mapper edits, history and resolution, private service records, photo removal, retirement replay, unbinding and retired-code sync.');