import type { SQLiteDatabase } from 'expo-sqlite';
import type { components } from '@doorstep/shared/api-types';

type Operation = components['schemas']['SyncOperation'];
type OperationResult = components['schemas']['SyncOpResult'];
type QueuedOperation = Omit<Operation, 'seq'>;

export async function enqueueOperation(db: SQLiteDatabase, deviceId: string, op: QueuedOperation): Promise<void> {
  await db.withExclusiveTransactionAsync(txn => enqueueInTransaction(txn, deviceId, op));
}

export async function enqueueInTransaction(txn: SQLiteDatabase, deviceId: string, op: QueuedOperation): Promise<void> {
    const queued = await txn.getFirstAsync(
      'SELECT seq FROM sync_queue WHERE device_id = ? AND client_op_id = ?', deviceId, op.clientOpId,
    );
    if (queued) return;
    const counter = await txn.getFirstAsync<{ last_seq: number }>(`
      INSERT INTO sync_sequence (device_id, last_seq) VALUES (?, 1)
      ON CONFLICT (device_id) DO UPDATE SET last_seq = last_seq + 1
      RETURNING last_seq
    `, deviceId);
    if (!counter) throw new Error('Unable to allocate a sync sequence.');
    await txn.runAsync(
      'INSERT INTO sync_queue (device_id, seq, client_op_id, body) VALUES (?, ?, ?, ?)',
      deviceId, counter.last_seq, op.clientOpId, JSON.stringify(op),
    );
}

export async function readPendingOperations(db: SQLiteDatabase, deviceId: string): Promise<Operation[]> {
  const rows = await db.getAllAsync<{ seq: number; body: string }>(
    'SELECT seq, body FROM sync_queue WHERE device_id = ? AND result IS NULL ORDER BY seq LIMIT 200', deviceId,
  );
  return rows.map(row => ({ ...JSON.parse(row.body), seq: row.seq }));
}

export async function savePushResults(db: SQLiteDatabase, deviceId: string, results: readonly OperationResult[]): Promise<void> {
  await db.withExclusiveTransactionAsync(async txn => {
    for (const result of results) {
      if (result.status === 'deferred') continue;
      if (result.status === 'rejected' || result.status === 'sent_for_review') {
        await txn.runAsync(
          'UPDATE sync_queue SET result = ? WHERE device_id = ? AND seq = ? AND client_op_id = ?',
          JSON.stringify(result), deviceId, result.seq, result.clientOpId,
        );
      } else {
        await txn.runAsync(
          'DELETE FROM sync_queue WHERE device_id = ? AND seq = ? AND client_op_id = ? AND result IS NULL',
          deviceId, result.seq, result.clientOpId,
        );
      }
    }
  });
}
