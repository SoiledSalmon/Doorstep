import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { createDoorstepClient } from '../packages/shared/src/api.ts';
import type { components } from '../packages/shared/src/api-types.ts';

const api = createDoorstepClient(process.env.DOORSTEP_SMOKE_ORIGIN ?? 'http://127.0.0.1:18000');
const login = async (username: string, password = 'changeme') => {
  const { data } = await api.POST('/auth/login', { body: { username, password } });
  assert.ok(data);
  return { Authorization: 'Bearer ' + data.accessToken };
};
const adminPassword = process.env.DOORSTEP_SMOKE_ADMIN_PASSWORD;
assert.ok(adminPassword, 'Set DOORSTEP_SMOKE_ADMIN_PASSWORD for this smoke.');
const [mapper, dispatcher, admin] = await Promise.all([
  login('mapper-1'), login('dispatcher-1'), login('admin', adminPassword),
]);
const zoneId = (await api.GET('/zones', { headers: mapper })).data?.[0]?.id;
assert.ok(zoneId);
const staffDevice = randomUUID();
await api.POST('/devices', { headers: mapper, body: { deviceId: staffDevice, label: 'Claim smoke' } });
const { data: zone } = await api.GET('/zones/{zoneId}/package', {
  headers: mapper, params: { path: { zoneId }, header: { 'X-Device-Id': staffDevice } },
});
const unitId = zone?.structures.find(structure => structure.code && structure.status === 'confirmed'
  && structure.units.some(unit => unit.status === 'active'))?.units.find(unit => unit.status === 'active')?.id;
assert.ok(unitId);
const intent = () => ({ 'Idempotency-Key': randomUUID() });
const issueParams = { path: { unitId }, header: intent() };
const claim = await api.POST('/units/{unitId}/claim-codes', { headers: mapper, params: issueParams });
assert.equal(claim.response.status, 201, JSON.stringify(claim.error));
assert.ok(claim.data);
const repeat = await api.POST('/units/{unitId}/claim-codes', { headers: mapper, params: issueParams });
assert.equal(repeat.data?.claimCode, claim.data.claimCode);
const { claimCode } = claim.data;
const redeem = {
  params: { header: intent() }, body: { claimCode, deviceId: randomUUID(), deviceLabel: 'Synthetic resident' },
};
const claimed = await api.POST('/residents/claims', redeem);
assert.equal(claimed.response.status, 201, JSON.stringify(claimed.error));
assert.ok(claimed.data);
assert.equal(claimed.data.binding.unitId, unitId);
assert.equal((await api.POST('/residents/claims', redeem)).data?.deviceToken, claimed.data.deviceToken);
assert.equal((await api.POST('/residents/claims', {
  params: { header: intent() }, body: { claimCode, deviceId: randomUUID() },
})).response.status, 409);
const resident = { Authorization: 'Bearer ' + claimed.data.deviceToken };
const bindingId = claimed.data.binding.id;
assert.equal((await api.GET('/residents/me', { headers: resident })).data?.bindings[0].id, bindingId);
assert.equal((await api.GET('/zones', { headers: resident })).response.status, 401);
const peerCode = (await api.POST('/units/{unitId}/claim-codes', {
  headers: mapper, params: { path: { unitId }, header: intent() },
})).data?.claimCode;
assert.ok(peerCode);
const peer = (await api.POST('/residents/claims', {
  params: { header: intent() }, body: { claimCode: peerCode, deviceId: randomUUID(), deviceLabel: 'Synthetic peer' },
})).data;
assert.ok(peer);
const peerHeaders = { Authorization: 'Bearer ' + peer.deviceToken };
const peers = await api.GET('/residents/me/bindings/{bindingId}/peers', {
  headers: resident, params: { path: { bindingId } },
});
assert.deepEqual(peers.data?.find(item => item.bindingId === peer.binding.id), {
  bindingId: peer.binding.id, deviceLabel: 'Synthetic peer', createdAt: peer.binding.createdAt,
});
assert.equal((await api.DELETE('/residents/me/bindings/{bindingId}/peers/{peerBindingId}', {
  headers: resident, params: { path: { bindingId, peerBindingId: peer.binding.id } },
})).response.status, 204);
assert.equal((await api.GET('/residents/me', { headers: peerHeaders })).data?.bindings[0].status, 'revoked');


const events = (headers: typeof dispatcher, after: number) => api.GET('/events', { headers, params: { query: { after } } });
const cursor = (await events(dispatcher, 0)).data?.latestCursor;
assert.ok(cursor !== undefined);
const pressedAt = new Date().toISOString();
const data = { bindingId, pressedAt };
const first = { headers: resident, params: { header: intent() }, body: data };
const second = { headers: resident, params: { header: intent() }, body: data };
const pair = await Promise.all([api.POST('/sos', first), api.POST('/sos', second)]);
assert.deepEqual(pair.map(value => value.response.status).sort(), [200, 201], JSON.stringify(pair.map(value => value.error)));
const incidentId = pair[0].data?.incidentId;
assert.ok(incidentId);
assert.equal(pair[1].data?.incidentId, incidentId);
const replay = await api.POST('/sos', first);
assert.deepEqual(replay.data, pair[0].data);
assert.equal(replay.response.status, pair[0].response.status);
assert.equal((await api.POST('/sos', { ...first, body: { ...data, pressedAt: new Date(Date.now() + 500).toISOString() } })).response.status, 422);
const feed = (await events(dispatcher, cursor)).data?.events.filter(event => event.data.incidentId === incidentId);
assert.equal(feed?.length, 1);
assert.deepEqual(feed[0].data, { incidentId, status: 'new' });
assert.equal((await api.GET('/events', { headers: mapper, params: { query: { after: cursor } } })).response.status, 403);
const inbox = await api.GET('/incidents', {
  headers: dispatcher, params: { query: { status: ['new'], unacknowledged: true, limit: 1 } },
});
assert.equal(inbox.data?.data[0]?.id, incidentId, JSON.stringify(inbox.error));
assert.equal(inbox.data.data[0].code, claimed.data.binding.code);
assert.equal(inbox.data.data[0].unitNumber, claimed.data.binding.unitNumber);
assert.deepEqual(inbox.data.data[0].flags, ['position_unavailable']);
if (inbox.data.nextCursor) {
  const older = await api.GET('/incidents', {
    headers: dispatcher, params: { query: { cursor: inbox.data.nextCursor, limit: 1 } },
  });
  assert.ok(older.data?.data[0]?.id);
  assert.notEqual(older.data.data[0].id, incidentId);
}


const ticket = (await api.POST('/live/tickets', { headers: dispatcher })).data?.ticket;
assert.ok(ticket);
const liveUrl = new URL('/api/v1/live', process.env.DOORSTEP_SMOKE_ORIGIN ?? 'http://127.0.0.1:18080');
liveUrl.protocol = liveUrl.protocol === 'https:' ? 'wss:' : 'ws:';
liveUrl.searchParams.set('ticket', ticket);
liveUrl.searchParams.set('cursor', String(cursor));
const ws = new WebSocket(liveUrl);
try {
  await new Promise<void>((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error('Missing live event replay')), 5000);
    ws.addEventListener('message', ({ data }) => {
      const message: components['schemas']['LiveServerMessage'] = JSON.parse(data);
      if (message.type === 'event' && message.event.cursor === feed[0].cursor) {
        clearTimeout(timeout);
        resolve();
      }
    });
    ws.addEventListener('error', () => {
      clearTimeout(timeout);
      reject(new Error('Dispatcher WebSocket failed'));
    }, { once: true });
  });
} finally {
  ws.close();
}
const fixtureName = 'DoorstepSyntheticConsent-' + randomUUID();
const capture = {
  headers: mapper, params: { header: { ...intent(), 'X-Device-Id': staffDevice } },
  body: { unitId, method: 'in_person_verbal' as const, scopes: ['name'] as const,
    capturedAt: new Date().toISOString(), persona: { name: fixtureName } },
};
const consent = await api.POST('/consents', { ...capture, body: { ...capture.body, scopes: [...capture.body.scopes] } });
assert.equal(consent.response.status, 201, JSON.stringify(consent.error));
const metadata = await api.GET('/units/{unitId}/consents', { headers: mapper, params: { path: { unitId } } });
const scope = metadata.data?.find(item => consent.data?.consentIds.includes(item.consentId));
assert.ok(scope);
assert.ok(!JSON.stringify(metadata.data).includes(fixtureName));
const occupant = () => api.GET('/incidents/{incidentId}/occupant-context', {
  headers: dispatcher, params: { path: { incidentId } },
});
const disclosed = await occupant();
assert.match(disclosed.response.headers.get('Cache-Control') ?? '', /no-store/);
assert.ok(disclosed.data?.occupants.some(item => item.name === fixtureName));
const consentList = await api.GET('/residents/me/consents', { headers: resident });
assert.equal(consentList.response.status, 200, JSON.stringify(consentList.error));
assert.ok(consentList.data?.some(item => item.personaRef === scope.personaRef && item.scope === 'name'));
assert.ok(!JSON.stringify(consentList.data).includes(fixtureName));
const withdrawal = { headers: resident, params: { header: intent() },
  body: { personaRef: scope.personaRef, deleteIdentity: true } };
const withdrawn = await api.POST('/residents/me/consents/withdrawals', withdrawal);
assert.ok(withdrawn.data?.identityDeleted, JSON.stringify(withdrawn.error));
assert.deepEqual((await api.POST('/residents/me/consents/withdrawals', withdrawal)).data, withdrawn.data);
assert.ok(!(await occupant()).data?.occupants.some(item => item.name === fixtureName));

assert.equal((await api.DELETE('/residents/me/bindings/{bindingId}', {
  headers: resident, params: { path: { bindingId } },
})).response.status, 204);
assert.equal((await api.POST('/sos', second)).response.status, 401);
console.log('Claimed a seeded unit and simulated two concurrent SOS requests. One incident replayed to the dispatcher, withdrawal removed fixture identity from disclosure, and unbind blocked further requests.');
