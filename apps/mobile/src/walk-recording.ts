import * as Location from 'expo-location';
import * as TaskManager from 'expo-task-manager';
import { openDatabaseAsync, type SQLiteDatabase } from 'expo-sqlite';
import { randomUUID } from 'expo-crypto';
import type { components } from '@doorstep/shared/api-types';
import { enqueueInTransaction } from './storage/sync-queue.ts';

type Fix = components['schemas']['Fix'];
const taskName = 'doorstep-zone-walk';
export const databaseName = 'doorstep.sqlite';

type Walk = {
  id: string;
  device_id: string;
  zone_id: string;
  started_at: string;
  active: number;
};

TaskManager.defineTask<{ locations: Location.LocationObject[] }>(taskName, async ({ data, error }) => {
  if (error || !data?.locations.length) return;
  const db = await openDatabaseAsync(databaseName);
  try {
    await db.withExclusiveTransactionAsync(async txn => {
      const walk = await txn.getFirstAsync<Walk>('SELECT * FROM walk_sessions WHERE active = 1');
      if (!walk) return;
      for (const location of data.locations) {
        const { latitude, longitude, accuracy } = location.coords;
        if (accuracy === null || !Number.isFinite(accuracy) || accuracy < 0) continue;
        const fix: Fix = {
          lat: latitude, lon: longitude, accuracyM: accuracy, capturedAt: new Date(location.timestamp).toISOString(),
        };
        await txn.runAsync(`
          INSERT OR IGNORE INTO walk_fixes (walk_id, captured_at, body)
          SELECT ?, ?, ? WHERE (SELECT count(*) FROM walk_fixes WHERE walk_id = ?) < 20000
        `, walk.id, fix.capturedAt, JSON.stringify(fix), walk.id);
      }
    });
  } finally {
    await db.closeAsync();
  }
});

export async function currentWalk(db: SQLiteDatabase, deviceId: string, zoneId: string) {
  const walk = await db.getFirstAsync<Walk>('SELECT * FROM walk_sessions WHERE device_id = ? AND zone_id = ?', deviceId, zoneId);
  if (!walk) return undefined;
  const running = !!walk.active && await Location.hasStartedLocationUpdatesAsync(taskName);
  const latest = await db.getFirstAsync<{ body: string }>(
    'SELECT body FROM walk_fixes WHERE walk_id = ? ORDER BY captured_at DESC LIMIT 1', walk.id,
  );
  const fix = latest ? JSON.parse(latest.body) as Fix : undefined;
  return { ...walk, running, weak: !!fix && fix.accuracyM > 20 };
}

export async function startWalk(db: SQLiteDatabase, deviceId: string, zoneId: string) {
  const foreground = await Location.requestForegroundPermissionsAsync();
  if (!foreground.granted) throw new Error('Allow Android location access to record a walk.');
  const background = await Location.requestBackgroundPermissionsAsync();
  if (!background.granted) throw new Error('Allow background location in Android Settings to record with the screen off.');
  const existing = await currentWalk(db, deviceId, zoneId);
  if (existing?.running) return;
  if (await Location.hasStartedLocationUpdatesAsync(taskName)) {
    throw new Error('A walk is already recording for another downloaded zone.');
  }
  const walk = existing?.id ?? randomUUID();
  await db.withExclusiveTransactionAsync(async txn => {
    await txn.runAsync('UPDATE walk_sessions SET active = 0 WHERE active = 1');
    await txn.runAsync(`
      INSERT INTO walk_sessions VALUES (?,?,?,?,1)
      ON CONFLICT(id) DO UPDATE SET active = 1
    `, walk, deviceId, zoneId, new Date().toISOString());
  });
  try {
    await Location.startLocationUpdatesAsync(taskName, {
      accuracy: Location.Accuracy.High, timeInterval: 2500, distanceInterval: 2,
      foregroundService: { notificationTitle: 'Doorstep walk', notificationBody: 'Recording GPS for the campus walking network.' },
    });
  } catch (error) {
    await db.runAsync('UPDATE walk_sessions SET active = 0 WHERE id = ?', walk);
    throw error;
  }
}

export async function finishWalk(db: SQLiteDatabase, deviceId: string, zoneId: string, discard: boolean) {
  const walk = await currentWalk(db, deviceId, zoneId);
  if (!walk) return;
  const complete = walk.running;
  await db.runAsync('UPDATE walk_sessions SET active = 0 WHERE id = ?', walk.id);
  if (walk.running) await Location.stopLocationUpdatesAsync(taskName);

  await db.withExclusiveTransactionAsync(async txn => {
    if (!discard) {
      const rows = await txn.getAllAsync<{ body: string }>(
        'SELECT body FROM walk_fixes WHERE walk_id = ? ORDER BY captured_at', walk.id,
      );
      const fixes: Fix[] = rows.map(row => JSON.parse(row.body));
      if (fixes.length < 2) throw new Error('At least two GPS fixes are needed. Resume the walk or discard it.');
      const gaps = fixes.slice(1).flatMap((fix, index) =>
        Date.parse(fix.capturedAt) - Date.parse(fixes[index].capturedAt) > 15_000
          ? [{ from: fixes[index].capturedAt, to: fix.capturedAt }] : []);
      const endedAt = new Date().toISOString();
      await enqueueInTransaction(txn, deviceId, {
        clientOpId: walk.id, capturedAt: endedAt, type: 'trace.submit',
        payload: { traceId: walk.id, zoneId, purpose: 'walk', complete, startedAt: walk.started_at, endedAt, fixes, gaps },
      });
    }
    await txn.runAsync('DELETE FROM walk_fixes WHERE walk_id = ?', walk.id);
    await txn.runAsync('DELETE FROM walk_sessions WHERE id = ?', walk.id);
  });
}
