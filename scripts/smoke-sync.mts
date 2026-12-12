import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { mkdtempSync, rmSync, rmdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { createDoorstepClient } from '../packages/shared/src/api.ts';
import type { components } from '../packages/shared/src/api-types.ts';
import { queueSchema } from '../apps/mobile/src/storage/schema.ts';

type Operation = components['schemas']['SyncOperation'];
const api = createDoorstepClient('http://127.0.0.1:18000');
const login = await api.POST('/auth/login', {
  body: { username: 'mapper-1', password: 'changeme' },
});
assert.equal(login.response.status, 200, JSON.stringify(login.error));
assert.ok(login.data);
const headers = { Authorization: 'Bearer ' + login.data.accessToken };
const device = randomUUID();
const deviceHeader = { 'X-Device-Id': device };
const registration = { body: { deviceId: device, label: 'Generated client sync smoke' }, headers };
const registered = await api.POST('/devices', registration);
assert.equal(registered.response.status, 201, JSON.stringify(registered.error));
assert.equal(registered.data?.status, 'active');
assert.ok(registered.data?.registeredAt);
assert.equal((await api.POST('/devices', registration)).response.status, 200);

const zones = await api.GET('/zones', { headers });
assert.ok(zones.data?.[0]?.createdAt);
const zoneId = zones.data[0].id;
const { data: zone } = await api.GET('/zones/{zoneId}/package', {
  headers, params: { path: { zoneId }, header: deviceHeader },
});
assert.ok(zone);
assert.ok(zone.structures.some(building => building.entrances.length && building.units.length));
assert.ok(zone.generatedAt && Array.isArray(zone.tasks));

const observerLogin = await api.POST('/auth/login', {
  body: { username: 'mapper-2', password: 'changeme' },
});
assert.ok(observerLogin.data);
assert.ok(observerLogin.data.account.zoneIds.includes(zoneId));
const observerHeaders = { Authorization: 'Bearer ' + observerLogin.data.accessToken };
const observer = randomUUID();
assert.equal((await api.POST('/devices', {
  body: { deviceId: observer, label: 'Zone propagation observer' }, headers: observerHeaders,
})).response.status, 201);

const capturedAt = new Date().toISOString();
const structureId = randomUUID();
const entranceId = randomUUID();
const photoId = randomUUID();
const unitId = randomUUID();
const pin = { lon: 77.591, lat: 12.971, accuracyM: 5, capturedAt };
const marker = Buffer.from('Disposable fixture ' + randomUUID());
const comment = Buffer.from([255, 254, 0, marker.length + 2]);
const image = Buffer.from(
  '/9j/4AAQSkZJRgABAQEAYABgAAD/2wBDAAMCAgMCAgMDAwMEAwMEBQgFBQQEBQoHBwYIDAoMDAsKCwsNDhIQDQ4RDgsLEBYQERMUFRUVDA8XGBYUGBIUFRT/2wBDAQMEBAUEBQkFBQkUDQsNFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBT/wAARCAAQAeADASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD8qqKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooA//Z',
  'base64',
);
const jpeg = Buffer.concat([image.subarray(0, 2), comment, marker, image.subarray(2)]);
const hash = createHash('sha256').update(jpeg).digest('hex');
const operations: Operation[] = [
  { clientOpId: randomUUID(), seq: 1, capturedAt, type: 'structure.create',
    payload: { structureId, zoneId, pin, material: 'concrete', photoMissing: false } },
  { clientOpId: randomUUID(), seq: 2, capturedAt, type: 'entrance.upsert',
    payload: { entranceId, structureId, label: 'Main entrance', location: pin, isPrimary: true, photoMissing: false } },
  { clientOpId: randomUUID(), seq: 3, capturedAt, type: 'unit.upsert',
    payload: { unitId, structureId, number: 1, entranceId, label: 'Room 1' } },
  { clientOpId: randomUUID(), seq: 4, capturedAt, type: 'photo.attach',
    payload: { ownerType: 'entrance', ownerId: entranceId,
      photo: { photoId, sha256: hash, sizeBytes: jpeg.length, capturedAt, kind: 'entrance' } } },
];

const directory = mkdtempSync(join(tmpdir(), 'doorstep-sync-'));
const queue = join(directory, 'queue.sqlite');
let queued: Operation[];
try {
  const offline = new DatabaseSync(queue);
  try {
    offline.exec(queueSchema);
    const enqueue = offline.prepare('INSERT INTO sync_queue (device_id,seq,client_op_id,body) VALUES (?,?,?,?)');
    for (const op of operations) enqueue.run(device, op.seq, op.clientOpId, JSON.stringify(op));
  } finally {
    offline.close();
  }
  const reopened = new DatabaseSync(queue);
  try {
    const rows = reopened.prepare('SELECT body FROM sync_queue WHERE device_id = ? ORDER BY seq').all(device);
    queued = rows.map(row => JSON.parse(String(row.body)));
  } finally {
    reopened.close();
  }
} finally {
  rmSync(queue, { force: true });
  rmdirSync(directory);
}

const params = { header: deviceHeader };
const counts = { pendingOps: 4, pendingPhotos: 1, pendingConsents: 0, reportedAt: capturedAt };
assert.equal((await api.POST('/sync/status', { headers, params, body: counts })).data?.lastAppliedSeq, 0);
const push = await api.POST('/sync/push', { headers, params, body: { operations: queued } });
assert.equal(push.response.status, 200, JSON.stringify(push.error));
assert.deepEqual(push.data?.results.map(result => result.status), ['applied', 'applied', 'applied', 'applied'], JSON.stringify(push.data));
assert.equal(push.data?.nextExpectedSeq, 5);
const retry = await api.POST('/sync/push', { headers, params, body: { operations: queued } });
assert.deepEqual(retry.data?.results.map(result => result.status), ['duplicate', 'duplicate', 'duplicate', 'duplicate']);
assert.equal(retry.data?.nextExpectedSeq, 5);

const first = await api.GET('/sync/pull', { headers, params: { ...params, query: { cursor: zone.cursor, limit: 2 } } });
assert.equal(first.response.status, 200, JSON.stringify(first.error));
assert.ok(first.data?.hasMore);
const second = await api.GET('/sync/pull', {
  headers, params: { ...params, query: { cursor: first.data.nextCursor, limit: 2 } },
});
assert.ok(second.data && !second.data.hasMore);
const changes = [...first.data.changes, ...second.data.changes];
assert.deepEqual(changes.map(change => [change.entityType, change.entityId, change.action]),
  [['structure', structureId, 'upsert'], ['entrance', entranceId, 'upsert'], ['unit', unitId, 'upsert'], ['photo', photoId, 'upsert']]);
assert.equal(changes[1].data && 'photoId' in changes[1].data && changes[1].data.photoId, photoId);
assert.equal((await api.GET('/sync/pull', {
  headers, params: { ...params, query: { cursor: second.data.nextCursor } },
})).data?.changes.length, 0);

const observed = await api.GET('/sync/pull', {
  headers: observerHeaders,
  params: { header: { 'X-Device-Id': observer }, query: { cursor: zone.cursor } },
});
assert.deepEqual(observed.data?.changes.map(change => change.entityId), changes.map(change => change.entityId));
assert.equal((await api.GET('/sync/pull', {
  headers: observerHeaders,
  params: { header: deviceHeader, query: { cursor: zone.cursor } },
})).response.status, 403);

const adminPassword = process.env.DOORSTEP_SMOKE_ADMIN_PASSWORD;
if (adminPassword) {
  const admin = await api.POST('/auth/login', { body: { username: 'admin', password: adminPassword } });
  assert.ok(admin.data, 'Disposable admin login failed');
  const adminHeaders = { Authorization: 'Bearer ' + admin.data.accessToken };
  const username = 'scope-' + randomUUID().slice(0, 12);
  const password = randomUUID();
  const created = await api.POST('/accounts', {
    headers: adminHeaders,
    params: { header: { 'Idempotency-Key': randomUUID() } },
    body: { username, role: 'mapper', initialPassword: password },
  });
  assert.equal(created.response.status, 201, JSON.stringify(created.error));
  assert.ok(created.data);
  const accountPath = { path: { accountId: created.data.id } };
  try {
    const unassigned = await api.POST('/auth/login', { body: { username, password } });
    assert.ok(unassigned.data);
    const restrictedHeaders = { Authorization: 'Bearer ' + unassigned.data.accessToken };
    const restrictedDevice = randomUUID();
    const restrictedParams = { header: { 'X-Device-Id': restrictedDevice } };
    const packageRequest = { headers: restrictedHeaders, params: { ...restrictedParams, path: { zoneId } } };
    assert.equal((await api.POST('/devices', {
      headers: restrictedHeaders, body: { deviceId: restrictedDevice, label: 'Unassigned scope test' },
    })).response.status, 201);
    assert.deepEqual((await api.GET('/zones', { headers: restrictedHeaders })).data, []);
    assert.equal((await api.GET('/zones/{zoneId}/package', packageRequest)).response.status, 403);
    assert.deepEqual((await api.GET('/sync/pull', {
      headers: restrictedHeaders, params: { ...restrictedParams, query: { cursor: zone.cursor } },
    })).data?.changes, []);
    const assigned = await api.PATCH('/accounts/{accountId}', {
      headers: adminHeaders, params: accountPath, body: { zoneIds: [zoneId] },
    });
    assert.deepEqual(assigned.data?.zoneIds, [zoneId]);
    assert.equal((await api.GET('/zones/{zoneId}/package', packageRequest)).response.status, 200);
    console.log('Verified mapper zone access before and after an administrator assigns the zone.');
  } finally {
    assert.equal((await api.PATCH('/accounts/{accountId}', {
      headers: adminHeaders, params: accountPath, body: { status: 'disabled' },
    })).response.status, 200);
  }
}

const upload = () => api.PUT('/photos/{photoId}', {
  headers: { ...headers, 'Content-Type': 'image/jpeg' },
  params: { path: { photoId }, header: { 'X-Content-Sha256': hash } },
  body: jpeg.toString('base64'),
  bodySerializer: content => Buffer.from(content, 'base64'),
});
assert.equal((await upload()).response.status, 201);
assert.equal((await upload()).response.status, 200);
const original = await api.GET('/photos/{photoId}', {
  headers, params: { path: { photoId }, query: { variant: 'original' } }, parseAs: 'arrayBuffer',
});
const thumbnail = await api.GET('/photos/{photoId}', {
  headers, params: { path: { photoId }, query: { variant: 'thumbnail' } }, parseAs: 'arrayBuffer',
});
assert.ok(original.data && thumbnail.data);
assert.equal(Buffer.from(original.data).includes(marker), false);
assert.notDeepEqual(Buffer.from(thumbnail.data), Buffer.from(original.data));

const final = await api.POST('/sync/status', { headers, params, body: { ...counts, pendingOps: 0, pendingPhotos: 0 } });
assert.equal(final.data?.lastAppliedSeq, 4);
console.log('Applied and replayed 4 operations, pulled 2 pages across both mappers, and uploaded a photo with a sanitized original and separate thumbnail.');
console.log(JSON.stringify({ device, structureId, entranceId, unitId, photoId }));
