import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { setTimeout as sleep } from 'node:timers/promises';
import { createDoorstepClient } from '../packages/shared/src/api.ts';
import type { components } from '../packages/shared/src/api-types.ts';

const api = createDoorstepClient(process.env.DOORSTEP_SMOKE_ORIGIN ?? 'http://127.0.0.1:18000');
const mapper = await api.POST('/auth/login', { body: { username: 'mapper-1', password: 'changeme' } });
const reviewer = await api.POST('/auth/login', { body: { username: 'reviewer-1', password: 'changeme' } });
assert.ok(mapper.data && reviewer.data);
const mapperHeaders = { Authorization: 'Bearer ' + mapper.data.accessToken };
const reviewerHeaders = { Authorization: 'Bearer ' + reviewer.data.accessToken };
const intent = () => ({ 'Idempotency-Key': randomUUID() });
const device = randomUUID();
const zoneId = mapper.data.account.zoneIds[0];
const structureId = randomUUID();
const entranceId = randomUUID();
const traceId = randomUUID();
assert.equal((await api.POST('/devices', {
  headers: mapperHeaders, body: { deviceId: device, label: 'Zone walk smoke' },
})).response.status, 201);
const params = { header: { 'X-Device-Id': device } };
const { data: zone } = await api.GET('/zones/{zoneId}/package', {
  headers: mapperHeaders, params: { ...params, path: { zoneId } },
});
const gate = zone?.accessPoints.find(point => point.label === 'Main gate');
assert.ok(zone && gate);
const [lon, lat] = gate.location.coordinates;
const start = Date.now();
const fixes = Array.from({ length: 8 }, (_, i) => ({
  lon, lat: lat + i * 0.000045, accuracyM: i === 7 ? 45 : 4,
  capturedAt: new Date(start + i * 3000).toISOString(),
}));
const pin = fixes[6];
const capturedAt = fixes[0].capturedAt;
const operations: components['schemas']['SyncOperation'][] = [
  { seq: 1, clientOpId: randomUUID(), type: 'structure.create', capturedAt,
    payload: { structureId, zoneId, pin, material: 'brick', photoMissing: true } },
  { seq: 2, clientOpId: randomUUID(), type: 'entrance.upsert', capturedAt,
    payload: { entranceId, structureId, label: 'Walk endpoint', isPrimary: true, location: pin, photoMissing: true } },
  { seq: 3, clientOpId: randomUUID(), type: 'trace.submit', capturedAt,
    payload: { traceId, zoneId, purpose: 'walk', complete: true, startedAt: capturedAt, fixes,
      startAccessPointId: gate.id, endEntranceId: entranceId, endedAt: fixes[7].capturedAt } },
];
const push = await api.POST('/sync/push', { headers: mapperHeaders, params, body: { operations } });
assert.deepEqual(push.data?.results.map(result => result.status), ['applied', 'applied', 'applied'], JSON.stringify(push.error || push.data));
const create = await api.POST('/graph/versions', {
  headers: reviewerHeaders, params: { header: intent() }, body: { zoneId, mode: 'build' },
});
assert.equal(create.response.status, 202, JSON.stringify(create.error));
assert.equal(create.data?.status, 'building');
assert.ok(create.data);
const versionId = create.data.id;
const graphParams = { path: { versionId } };
let draft: components['schemas']['GraphVersion'] | undefined;
for (let attempt = 0; attempt < 24; attempt++) {
  draft = (await api.GET('/graph/versions/{versionId}', { headers: reviewerHeaders, params: graphParams })).data;
  if (draft?.status !== 'building') break;
  await sleep(500);
}
assert.equal(draft?.status, 'draft', JSON.stringify(draft));
assert.ok(draft!.fixesFilteredLowAccuracy! >= 1);
const captured = await api.GET('/traces/{traceId}', { headers: reviewerHeaders, params: { path: { traceId } } });
assert.equal(captured.data?.fixCount, fixes.length);
assert.equal(captured.data?.lowAccuracyFixCount, 1);
const unused = await api.GET('/traces', { headers: reviewerHeaders, params: { query: { zoneId, sinceVersionId: versionId } } });
assert.ok(unused.data && !unused.data.data.some(item => item.id === traceId));
const graphEdges = await api.GET('/graph/versions/{versionId}/edges', { headers: reviewerHeaders, params: graphParams });
assert.ok(graphEdges.data?.features.length);
const publish = await api.POST('/graph/versions/{versionId}/publish', {
  headers: reviewerHeaders, params: { ...graphParams, header: intent() }, body: { confirmNewlyUnroutable: [] },
});
assert.equal(publish.data?.status, 'published', JSON.stringify(publish.error));
const route = await api.POST('/routes', {
  headers: reviewerHeaders, params: { header: intent() },
  body: { target: { entranceId }, originAccessPointId: gate.id },
});
assert.equal(route.data?.graphVersionId, versionId, JSON.stringify(route.error));
assert.equal(route.data?.target.entranceId, entranceId);
assert.ok(route.data && route.data.distanceM > 10 && route.data.distanceM < 40);
assert.deepEqual(route.data.target.endPoint.coordinates, [pin.lon, pin.lat]);
const snappedEnd = route.data.geometry.coordinates.at(-1)!;
const degreesToMetres = 111_000;
assert.ok(Math.hypot((snappedEnd[0] - pin.lon) * Math.cos(pin.lat * Math.PI / 180),
  snappedEnd[1] - pin.lat) * degreesToMetres <= 3);
const copy = await api.POST('/graph/versions', {
  headers: reviewerHeaders, params: { header: intent() }, body: { zoneId, mode: 'copy', baseVersionId: versionId },
});
assert.equal(copy.data?.status, 'draft');
assert.ok(copy.data?.id);
const copiedPath = { versionId: copy.data.id };
const removed = await api.POST('/graph/versions/{versionId}/edge-removals', {
  headers: reviewerHeaders, params: { path: copiedPath, header: intent() },
  body: { edgeIds: graphEdges.data.features.map(feature => feature.id), reason: 'Disposable publish guard test' },
});
assert.equal(removed.data?.metrics?.edgeCount, 0);
const refused = await api.POST('/graph/versions/{versionId}/publish', {
  headers: reviewerHeaders, params: { path: copiedPath, header: intent() }, body: { confirmNewlyUnroutable: [] },
});
assert.equal(refused.error?.error.code, 'PUBLISH_NEEDS_CONFIRMATION');
assert.ok(JSON.stringify(refused.error?.error.details).includes(entranceId));
console.log('Queued a synthetic walk, published a supported graph, routed to the captured entrance, and verified the unroutable publish guard.');
