import type { SQLiteDatabase } from 'expo-sqlite';
import { queueSchema } from './schema';

export async function initializeDatabase(db: SQLiteDatabase) {
  await db.execAsync('PRAGMA journal_mode = WAL;');
  await db.execAsync(queueSchema);
}

export async function countPending(db: SQLiteDatabase): Promise<number> {
  const counts = await db.getFirstAsync<{ total: number }>(`
    SELECT (SELECT count(*) FROM sync_queue WHERE result IS NULL)
         + (SELECT count(*) FROM photo_queue)
         + (SELECT count(*) FROM consent_queue) AS total
  `);
  return counts?.total ?? 0;
}
