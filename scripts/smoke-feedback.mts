import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { createDoorstepClient } from '../packages/shared/src/api.ts';
import { fixtureJpeg } from './smoke-fixture-jpeg.mts';

const api = createDoorstepClient(process.env.DOORSTEP_SMOKE_ORIGIN ?? 'http://127.0.0.1:18080');
const intent = () => ({ 'Idempotency-Key': randomUUID() });
const signin = async (username: string, password = 'changeme') => {
  const { data } = await api.POST('/auth/login', { body: { username, password } });
  assert.ok(data);
  return { Authorization: 'Bearer ' + data.accessToken };
};
const adminPassword = process.env.DOORSTEP_SMOKE_ADMIN_PASSWORD;
assert.ok(adminPassword, 'Set DOORSTEP_SMOKE_ADMIN_PASSWORD for this smoke.');
const [mapper, peer, admin] = await Promise.all([
  signin('mapper-1'), signin('mapper-2'), signin('admin', adminPassword),
]);
const zoneId = (await api.GET('/zones', { headers: mapper })).data?.[0]?.id;
assert.ok(zoneId);
const deviceId = randomUUID();
const deviceHeader = { 'X-Device-Id': deviceId };
assert.equal((await api.POST('/devices', { headers: mapper, body: { deviceId, label: 'Feedback smoke' } })).response.status, 201);
const zone = (await api.GET('/zones/{zoneId}/package', {
  headers: mapper, params: { path: { zoneId }, header: deviceHeader },
})).data;
const building = zone?.structures.find(item => item.status === 'confirmed' && item.code);
assert.ok(zone && building?.code);
const retired = zone.retiredCodes?.[0];
assert.ok(retired);
assert.equal((await api.POST('/public/reports', { params: { header: intent() },
  body: { code: 'bad', category: 'wrong_location' } })).error?.error.code, 'CODE_FORMAT_INVALID');
const retiredResult = await api.POST('/public/reports', { params: { header: intent() },
  body: { code: retired.code, category: 'wrong_location' } });
assert.equal(retiredResult.error?.error.code, 'STRUCTURE_RETIRED');
assert.equal(retiredResult.error?.error.details?.replacementCode, retired.replacementCode);

const capturedAt = new Date().toISOString();
const jpg = fixtureJpeg(Buffer.from('Public report ' + randomUUID()));
const photo = { photoId: randomUUID(), kind: 'evidence' as const, capturedAt, sizeBytes: jpg.byteLength,
  sha256: createHash('sha256').update(jpg).digest('hex') };
const submission = { params: { header: intent() }, body: {
  code: building.code, category: 'wrong_location' as const, position: { lon: 0, lat: 0, accuracyM: 3, capturedAt }, photo,
} };
const first = await api.POST('/public/reports', submission);
assert.equal(first.response.status, 201, JSON.stringify(first.error));
assert.ok(first.data?.photoUploadToken);
assert.deepEqual((await api.POST('/public/reports', submission)).data, first.data);
const grievanceId = first.data.reportId;
const getReport = (id: string) => api.GET('/grievances/{grievanceId}', {
  headers: admin, params: { path: { grievanceId: id } },
});
const initial = (await getReport(grievanceId)).data;
assert.ok(initial?.locationMismatch && initial.photoPending);
assert.equal(initial.weight, 0);
const upload = (secret: string) => api.PUT('/public/reports/{reportId}/photo', {
  headers: { 'Content-Type': 'image/jpeg' }, body: jpg.toString('base64'),
  bodySerializer: encoded => Buffer.from(encoded, 'base64'),
  params: { path: { reportId: grievanceId }, header: { 'X-Upload-Token': secret, 'X-Content-Sha256': photo.sha256 } },
});
assert.equal((await upload('invalid')).response.status, 403);
assert.equal((await upload(first.data.photoUploadToken)).response.status, 201);
assert.equal((await upload(first.data.photoUploadToken)).response.status, 200);
assert.equal((await getReport(grievanceId)).data?.photoPending, false);

const mapperReport = randomUUID();
const body = { target: { structureId: building.id }, category: 'structure_changed' as const, text: 'Synthetic field report' };
const push = await api.POST('/sync/push', {
  headers: mapper, params: { header: deviceHeader }, body: { operations: [{ seq: 1, clientOpId: randomUUID(),
    capturedAt, type: 'grievance.create', payload: { grievanceId: mapperReport, input: body } }] },
});
assert.equal(push.data?.results[0]?.status, 'applied', JSON.stringify(push.data ?? push.error));
const other = await api.POST('/grievances', { headers: peer, params: { header: intent() }, body });
assert.equal(other.response.status, 201, JSON.stringify(other.error));
assert.equal((await getReport(mapperReport)).data?.status, 'corroborating');
assert.ok(other.data && other.data.corroboratedBy?.includes(mapperReport));
const decision = { headers: admin, params: { path: { grievanceId: mapperReport }, header: intent() },
  body: { decision: 'confirmed' as const } };
const decided = await api.POST('/grievances/{grievanceId}/decision', decision);
assert.ok(decided.data?.taskId, JSON.stringify(decided.error));
assert.equal((await api.POST('/grievances/{grievanceId}/decision', decision)).data?.taskId, decided.data.taskId);
const task = await api.GET('/tasks/{taskId}', { headers: mapper, params: { path: { taskId: decided.data.taskId } } });
assert.equal(task.data?.reason, 'grievance');
assert.equal(task.data?.priority, 2);
assert.equal(task.data?.evidence[0]?.refId, mapperReport);
console.log('Checked invalid and retired codes, report location mismatch, independent evidence upload, mapper corroboration, and one P2 verification task.');
