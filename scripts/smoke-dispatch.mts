import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { setTimeout as delay } from 'node:timers/promises';
import { createDoorstepClient } from '../packages/shared/src/api.ts';

const origin = process.env.DOORSTEP_SMOKE_ORIGIN ?? 'http://127.0.0.1:18080';
const api = createDoorstepClient(origin);
const intent = () => ({ 'Idempotency-Key': randomUUID() });
const signIn = async (username: string) => {
  const { data } = await api.POST('/auth/login', { body: { username, password: 'changeme' } });
  assert.ok(data);
  return { Authorization: 'Bearer ' + data.accessToken };
};
const [dispatcher, secondDispatcher, reviewer, mapper] = await Promise.all([
  signIn('dispatcher-1'), signIn('dispatcher-2'), signIn('reviewer-1'), signIn('mapper-1'),
]);
const zoneId = (await api.GET('/zones', { headers: mapper })).data?.[0].id;
assert.ok(zoneId);
const deviceId = randomUUID();
await api.POST('/devices', { headers: mapper, body: { deviceId, label: 'Dispatch integration test' } });
const { data: zone } = await api.GET('/zones/{zoneId}/package', {
  headers: mapper, params: { path: { zoneId }, header: { 'X-Device-Id': deviceId } },
});
const gate = zone?.accessPoints.find(item => item.label === 'Main gate');
const building = zone?.structures.find(item => item.code && item.entrances.some(entrance => entrance.label === 'Side door'));
const entrance = building?.entrances.find(item => item.label === 'Side door');
const unit = building?.units.find(item => item.entranceId === entrance?.id);
assert.ok(gate && building?.code && entrance && unit);

const t = Date.now();
const capturedAt = new Date(t).toISOString();
const fixes = Array.from({ length: 30 }, (_, i) => ({
  lon: gate.location.coordinates[0] + (entrance.location.coordinates[0] - gate.location.coordinates[0]) * (i / 29),
  lat: gate.location.coordinates[1] + (entrance.location.coordinates[1] - gate.location.coordinates[1]) * (i / 29),
  accuracyM: 4, capturedAt: new Date(t + 3000 * i).toISOString(),
}));
const trace = await api.POST('/sync/push', {
  headers: mapper, params: { header: { 'X-Device-Id': deviceId } },
  body: { operations: [{ type: 'trace.submit', seq: 1, clientOpId: randomUUID(), capturedAt,
    payload: { traceId: randomUUID(), zoneId, purpose: 'walk', complete: true, fixes,
      startedAt: capturedAt, endedAt: fixes.at(-1)!.capturedAt, startAccessPointId: gate.id, endEntranceId: entrance.id } }] },
});
assert.equal(trace.data?.results[0].status, 'applied', JSON.stringify(trace.error ?? trace.data));

const build = await api.POST('/graph/versions', {
  headers: reviewer, params: { header: intent() }, body: { zoneId, mode: 'build' },
});
assert.ok(build.data, JSON.stringify(build.error));
const versionPath = { versionId: build.data.id };
let status = '';
for (let attempt = 0; attempt < 30; attempt++) {
  const { data } = await api.GET('/graph/versions/{versionId}', { headers: reviewer, params: { path: versionPath } });
  status = data?.status ?? '';
  if (status !== 'building') break;
  await delay(400);
}
assert.equal(status, 'draft');
assert.equal((await api.POST('/graph/versions/{versionId}/publish', {
  headers: reviewer, params: { path: versionPath, header: intent() }, body: { confirmNewlyUnroutable: [] },
})).data?.status, 'published');

const create = { headers: dispatcher, params: { header: intent() }, body: { source: 'manual' as const } };
const created = await api.POST('/incidents', create);
assert.equal(created.response.status, 201, JSON.stringify(created.error));
assert.ok(created.data);
const path = { incidentId: created.data.id };
assert.equal((await api.POST('/incidents', create)).data?.id, path.incidentId);
const lock = await api.POST('/incidents/{incidentId}/lock', {
  headers: secondDispatcher, params: { path, header: intent() }, body: {},
});
assert.equal(lock.error?.error.code, 'INCIDENT_LOCKED');
const byCode = await api.GET('/codes/lookup', {
  headers: dispatcher, params: { query: { q: building.code + '/' + unit.number } },
});
assert.equal(byCode.data?.unit?.id, unit.id, JSON.stringify(byCode.error));
const shareParams = { path, header: intent() };
const share = await api.POST('/incidents/{incidentId}/location-shares', { headers: dispatcher, params: shareParams });
assert.equal(share.response.status, 201, JSON.stringify(share.error));
assert.ok(share.data?.url);
const sharePath = { token: new URL(share.data.url).pathname.split('/').at(-1)! };
const checkShare = () => api.GET('/public/location-shares/{token}', { params: { path: sharePath } });
assert.deepEqual(Object.keys((await checkShare()).data!).sort(), ['expiresAt', 'status']);
const landmark = { params: { path: sharePath, header: intent() }, body: { landmarkText: 'Synthetic landmark' } };
assert.equal((await api.POST('/public/location-shares/{token}', landmark)).data?.resubmission, false);
assert.equal((await api.POST('/public/location-shares/{token}', landmark)).data?.resubmission, false);
const caller = { lon: entrance.location.coordinates[0], lat: entrance.location.coordinates[1], capturedAt, accuracyM: 4 };
assert.equal((await api.POST('/public/location-shares/{token}', {
  params: { path: sharePath, header: intent() }, body: { position: caller },
})).data?.resubmission, true);
const around = await api.GET('/structures', {
  headers: dispatcher, params: { query: { nearLat: caller.lat, nearLon: caller.lon, radiusM: 100, status: ['confirmed'] } },
});
assert.ok(around.data?.data.some(item => item.id === building.id), JSON.stringify(around.error));

const located = await api.POST('/incidents/{incidentId}/location', {
  headers: dispatcher, params: { path, header: intent() },
  body: { method: 'location_share', structureId: building.id, unitId: unit.id, entranceId: entrance.id, locationShareId: share.data.id },
});
assert.equal(located.data?.location?.entranceId, entrance.id, JSON.stringify(located.error));
const routing = await api.POST('/routes', {
  headers: dispatcher, params: { header: intent() },
  body: { incidentId: path.incidentId, originAccessPointId: gate.id, target: { unitId: unit.id } },
});
assert.equal(routing.data?.graphVersionId, versionPath.versionId, JSON.stringify(routing.error));
assert.equal(routing.data?.target.entranceId, entrance.id);
assert.ok(routing.data.distanceM > 80);

const assignment = { headers: dispatcher, params: { path, header: intent() }, body: { responderLabel: 'Fixture team' } };
const rejected = await api.POST('/incidents/{incidentId}/assignments', { ...assignment, headers: secondDispatcher });
assert.equal(rejected.error?.error.code, 'INCIDENT_LOCKED');
const assigned = await api.POST('/incidents/{incidentId}/assignments', assignment);
assert.equal(assigned.response.status, 201, JSON.stringify(assigned.error));
assert.ok(assigned.data?.url);
assert.equal((await api.POST('/incidents/{incidentId}/assignments', assignment)).data?.url, assigned.data.url);
const publicPath = (url: string) => ({ token: new URL(url).pathname.split('/').at(-1)! });
const original = publicPath(assigned.data.url);
const responder = (link: typeof original) => api.GET('/public/responder/{token}', { params: { path: link } });
const scoped = await responder(original);
assert.ok(scoped.data, JSON.stringify(scoped.error));
assert.equal(scoped.data.code, building.code);
assert.equal(scoped.data.route?.id, routing.data.id);
assert.equal(scoped.data.entranceLabel, entrance.label);
assert.equal(scoped.response.headers.get('cache-control'), 'no-store');
for (const field of ['assignments', 'timeline', 'incidentId', 'note', 'occupants']) assert.equal(field in scoped.data, false);

const replaced = await api.POST('/incidents/{incidentId}/assignments', {
  headers: dispatcher, params: { path, header: intent() },
  body: { responderLabel: 'Fixture replacement', replacesAssignmentId: assigned.data.id },
});
assert.ok(replaced.data?.url);
assert.equal((await responder(original)).error?.error.code, 'LINK_REVOKED');
const link = publicPath(replaced.data.url);
const pressedAt = new Date(Date.now() - 120_000).toISOString();
const photoId = randomUUID();
const marker = Buffer.from('Disposable responder ' + randomUUID());
const comment = Buffer.from([255, 254, 0, marker.length + 2]);
const image = Buffer.from(
  '/9j/4AAQSkZJRgABAQEAYABgAAD/2wBDAAMCAgMCAgMDAwMEAwMEBQgFBQQEBQoHBwYIDAoMDAsKCwsNDhIQDQ4RDgsLEBYQERMUFRUVDA8XGBYUGBIUFRT/2wBDAQMEBAUEBQkFBQkUDQsNFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBT/wAARCAAQAeADASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD8qqKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooA//Z',
  'base64',
);
const jpeg = Buffer.concat([image.subarray(0, 2), comment, marker, image.subarray(2)]);
const digest = createHash('sha256').update(jpeg).digest('hex');
const photo = { photoId, capturedAt, kind: 'evidence' as const, sizeBytes: jpeg.byteLength, sha256: digest };
const outcome = { params: { path: link, header: intent() }, body: { outcome: 'couldnt_find' as const, pressedAt,
  note: 'Disposable fixture', tags: ['path_problem' as const], photos: [photo] } };
const deviceHeader = { 'X-Device-Id': deviceId };
const queueCursor = (await api.GET('/zones/{zoneId}/package', {
  headers: mapper, params: { path: { zoneId }, header: deviceHeader },
})).data?.cursor;
assert.ok(queueCursor);
const submit = await api.POST('/public/responder/{token}/outcome', outcome);
assert.equal(submit.response.status, 201, JSON.stringify(submit.error));
assert.deepEqual((await api.POST('/public/responder/{token}/outcome', outcome)).data, submit.data);
const upload = (access: typeof link, id = photoId) => api.PUT('/public/responder/{token}/photos/{photoId}', {
  headers: { 'Content-Type': 'image/jpeg' },
  params: { path: { ...access, photoId: id }, header: { 'X-Content-Sha256': digest } },
  body: jpeg.toString('base64'), bodySerializer: content => Buffer.from(content, 'base64'),
});
assert.equal((await upload(link, randomUUID())).response.status, 409);
assert.equal((await upload(original)).response.status, 410);
assert.equal((await upload(link)).response.status, 201);
assert.equal((await upload(link)).response.status, 200);
const reviewed = await api.GET('/incidents/{incidentId}', { headers: dispatcher, params: { path } });
assert.equal(reviewed.data?.status, 'failed');
assert.equal(Date.parse(reviewed.data.assignments[0].outcomePressedAt!), Date.parse(pressedAt));
assert.equal(reviewed.data.locationShares[0].positions?.length, 2);
assert.equal(reviewed.data.timeline.filter(item => item.kind === 'outcome_reported').length, 1);
const pull = (cursor: string) => api.GET('/sync/pull', {
  headers: mapper, params: { header: deviceHeader, query: { cursor } },
});
const feedback = await pull(queueCursor);
assert.ok(feedback.data, JSON.stringify(feedback.error));
const tasks = feedback.data.changes.flatMap(item => item.entityType === 'task' && item.data && 'priority' in item.data ? [item.data] : []);
const followup = tasks.find(task => task.priority === 1 && task.reason === 'dispatch_failure');
assert.ok(followup && followup.evidence.some(item => item.refId === path.incidentId && item.weight === 1));
assert.ok(tasks.some(task => task.reason === 'graph_problem'));
const completion = { type: 'task.complete' as const, seq: 2, clientOpId: randomUUID(),
  capturedAt: new Date().toISOString(), payload: { taskId: followup.id, result: 'verified_unchanged' as const } };
const pushTask = () => api.POST('/sync/push', { headers: mapper, params: { header: deviceHeader }, body: { operations: [completion] } });
assert.equal((await pushTask()).data?.results[0].status, 'applied');
assert.equal((await pushTask()).data?.results[0].status, 'duplicate');
const updated = await pull(feedback.data.nextCursor);
assert.ok(updated.data, JSON.stringify(updated.error));
assert.ok(updated.data.changes.some(change => change.entityId === followup.id && change.data
  && 'result' in change.data && change.data.result === 'verified_unchanged'));
assert.ok(updated.data.changes.some(change => change.entityId === building.id && change.data
  && 'verificationMethod' in change.data && change.data.verificationMethod === 'mapper_visit'));
const close = await api.POST('/incidents/{incidentId}/closure', { headers: dispatcher, params: { path, header: intent() } });
assert.equal(close.data?.status, 'closed', JSON.stringify(close.error));
const ended = await responder(link);
assert.equal(ended.response.status, 410);
assert.equal(ended.error?.error.code, 'DISPATCH_ENDED');
assert.equal(ended.data, undefined);
assert.equal((await checkShare()).response.status, 410);
assert.equal((await upload(link)).response.status, 410);
assert.equal((await api.POST('/public/responder/{token}/outcome', outcome)).response.status, 410);
console.log('Dispatched a synthetic side-door route, blocked a second dispatcher, revoked and reissued the link, replayed a queued outcome, and confirmed closure hides the dispatch.');
console.log(JSON.stringify({ incidentId: path.incidentId, structureId: building.id }));
