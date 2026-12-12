import { sendConsents } from './consent-queue';
import type { SQLiteDatabase } from 'expo-sqlite';
import type { components } from '@doorstep/shared/api-types';
import { createDoorstepClient } from '@doorstep/shared/api';
import { messageForError } from '@doorstep/shared/errors';
import { readPendingOperations, savePushResults } from './storage/sync-queue.ts';
import { uploadQueuedPhotos } from './mapper-photos.ts';
import { applyZoneChanges } from './zone-changes.ts';

type ZonePackage = components['schemas']['ZonePackage'];
type ErrorCode = components['schemas']['ErrorCode'];
type Session = components['schemas']['Session'];
type Client = ReturnType<typeof createDoorstepClient>;

export class MapperRequestError extends Error {
  constructor(readonly code: ErrorCode | undefined) {
    super(messageForError(code));
  }
}

export async function refreshMapper(client: Client, session: Session): Promise<Session> {
  if (Date.parse(session.accessExpiresAt) > Date.now() + 30_000) return session;
  const { data, error } = await client.POST('/auth/refresh', { body: { refreshToken: session.refreshToken } });
  if (!data) throw new MapperRequestError(error?.error?.code);
  return data;
}

export async function readCachedZone(db: SQLiteDatabase, deviceId: string, zoneId?: string) {
  const row = zoneId
    ? await db.getFirstAsync<{ body: string }>('SELECT body FROM zone_cache WHERE device_id = ? AND zone_id = ?', deviceId, zoneId)
    : await db.getFirstAsync<{ body: string }>('SELECT body FROM zone_cache WHERE device_id = ? ORDER BY rowid DESC LIMIT 1', deviceId);
  return row ? JSON.parse(row.body) as ZonePackage : undefined;
}

async function storeZone(db: SQLiteDatabase, deviceId: string, zone: ZonePackage) {
  await db.runAsync(
    'INSERT INTO zone_cache (device_id, zone_id, cursor, body) VALUES (?,?,?,?) ON CONFLICT (device_id,zone_id) DO UPDATE SET cursor=excluded.cursor, body=excluded.body',
    deviceId, zone.zone.id, zone.cursor, JSON.stringify(zone),
  );
}

export async function downloadZone(
  client: Client, db: SQLiteDatabase, token: string, deviceId: string, zoneId: string,
) {
  const result = await client.GET('/zones/{zoneId}/package', {
    headers: { Authorization: 'Bearer ' + token },
    params: { path: { zoneId }, header: { 'X-Device-Id': deviceId } },
  });
  if (!result.data) throw new MapperRequestError(result.error?.error?.code);
  await storeZone(db, deviceId, result.data);
  return result.data;
}

async function reportPending(client: Client, db: SQLiteDatabase, token: string, deviceId: string) {
  const counts = await db.getFirstAsync<{ pendingOps: number; pendingPhotos: number; pendingConsents: number }>(
    `SELECT
      (SELECT count(*) FROM sync_queue WHERE device_id = ? AND result IS NULL) AS pendingOps,
      (SELECT count(*) FROM photo_queue WHERE device_id = ?) AS pendingPhotos,
      (SELECT count(*) FROM consent_queue WHERE device_id = ?) AS pendingConsents`,
    deviceId, deviceId, deviceId,
  );
  if (!counts) throw new Error('Could not count pending work.');
  const result = await client.POST('/sync/status', {
    headers: { Authorization: 'Bearer ' + token },
    params: { header: { 'X-Device-Id': deviceId } },
    body: { ...counts, reportedAt: new Date().toISOString() },
  });
  if (!result.data) throw new MapperRequestError(result.error?.error?.code);
}

export async function syncMapper(
  client: Client, db: SQLiteDatabase, token: string, deviceId: string, zoneId: string,
) {
  let zone = await readCachedZone(db, deviceId, zoneId);
  if (!zone) throw new Error('Download the zone before syncing.');
  const headers = { Authorization: 'Bearer ' + token };
  const header = { 'X-Device-Id': deviceId };
  await reportPending(client, db, token, deviceId);

  let deferred = false;
  let flagged = 0;
  for (;;) {
    const operations = await readPendingOperations(db, deviceId);
    if (!operations.length) break;
    const { data, error } = await client.POST('/sync/push', {
      headers, params: { header }, body: { operations },
    });
    if (!data) throw new MapperRequestError(error?.error?.code);
    if (data.results.length !== operations.length || data.results.some((result, i) =>
      result.clientOpId !== operations[i].clientOpId || result.seq !== operations[i].seq)) {
      throw new Error('Sync response did not match the queued operations. Retry sync.');
    }
    await savePushResults(db, deviceId, data.results);
    flagged += data.results.filter(result => result.status === 'rejected' || result.status === 'sent_for_review').length;
    deferred = data.results.some(result => result.status === 'deferred');
    if (deferred) break;
  }

  for (;;) {
    const { data, error } = await client.GET('/sync/pull', {
      headers, params: { header, query: { cursor: zone.cursor } },
    });
    if (!data) throw new MapperRequestError(error?.error?.code);
    if (data.hasMore && data.nextCursor === zone.cursor) throw new Error('The sync cursor did not advance.');
    zone = applyZoneChanges(zone, data.changes, data.nextCursor);
    await storeZone(db, deviceId, zone);
    if (!data.hasMore) break;
  }

  const pendingConsents = await sendConsents(client, db, token, deviceId);
  await uploadQueuedPhotos(client, db, token, deviceId);
  await reportPending(client, db, token, deviceId);
  const photos = await db.getFirstAsync<{ count: number }>(
    'SELECT count(*) AS count FROM photo_queue WHERE device_id = ?', deviceId,
  );
  return { zone, deferred, flagged, pendingConsents, pendingPhotos: photos?.count ?? 0 };
}
