export type OutboxRecord = {
  id: string;
  kind: 'capture' | 'walk' | 'task';
  payload: unknown;
  idempotencyKey: string;
  attempts: number;
  nextAttemptAt: number;
  state: 'pending' | 'sending' | 'failed';
  queuedAt: number;
  lastError?: string;
};

type TransportResult = {
  ok: boolean;
  retryable?: boolean;
  error?: string;
};
type Transport = (record: OutboxRecord) => Promise<TransportResult>;
type FlushResult = { sent: number; failed: number };

const STORE = 'doorstep-outbox';
// Delays after failures 1–4, capped at five minutes. Failure 5 needs manual action.
const BACKOFF_MS = [5_000, 15_000, 60_000, 300_000];

let database: Promise<IDBDatabase | null> | undefined;

function openDatabase(): Promise<IDBDatabase | null> {
  return database ??= new Promise<IDBDatabase | null>((resolve) => {
    let blocked = false;
    const request = indexedDB.open('doorstep', 1);
    request.onupgradeneeded = () => {
      const store = request.result.createObjectStore(STORE, { keyPath: 'id' });
      store.createIndex('queuedAt', 'queuedAt');
    };
    request.onblocked = () => {
      blocked = true;
      resolve(null);
    };
    request.onerror = () => resolve(null);
    request.onsuccess = () => {
      const db = request.result;
      if (blocked) return db.close();
      db.onversionchange = () => db.close();
      resolve(db);
    };
  }).catch(() => null); // Accessing indexedDB itself can throw in private mode.
}

async function transact<T>(
  mode: 'readonly' | 'readwrite',
  operation: (store: IDBObjectStore) => IDBRequest<T>,
): Promise<T | undefined> {
  const db = await openDatabase();
  if (!db) return;
  return new Promise<T | undefined>((resolve, reject) => {
    let tx: IDBTransaction;
    try {
      tx = db.transaction(STORE, mode, { durability: 'strict' });
    } catch {
      return resolve(undefined);
    }
    const request = operation(tx.objectStore(STORE));
    // Request success can precede a rollback. Only a committed enqueue is ready to send.
    tx.oncomplete = () => resolve(request.result);
    tx.onabort = () => {
      if (tx.error?.name === 'SecurityError') resolve(undefined);
      else reject(tx.error);
    };
  });
}

export function newIdempotencyKey(): string {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

export async function enqueue(
  record: Pick<OutboxRecord, 'kind' | 'payload' | 'idempotencyKey'>,
): Promise<string> {
  const id = newIdempotencyKey();
  const entry: OutboxRecord = {
    ...record, id, attempts: 0, nextAttemptAt: 0, state: 'pending', queuedAt: Date.now(),
  };
  await transact('readwrite', store => store.add(entry));
  return id;
}

// IndexedDB orders equal index keys by primary key, so both reads use (queuedAt, id).
export async function list(): Promise<OutboxRecord[]> {
  return await transact('readonly', store => store.index('queuedAt').getAll()) ?? [];
}

export async function pendingCount(): Promise<number> {
  return (await list()).filter(record => record.state !== 'failed').length;
}

export async function discard(id: string): Promise<void> {
  await transact('readwrite', store => store.delete(id));
}

export async function clear(): Promise<void> {
  await transact('readwrite', store => store.clear());
}

// Read and update atomically so a late transport failure cannot undo discard or clear.
async function update(id: IDBValidKey, change: (record: OutboxRecord) => boolean) {
  let changed = false;
  const entry = await transact<OutboxRecord | undefined>('readwrite', store => {
    const request = store.get(id);
    request.onsuccess = () => {
      const record: OutboxRecord | undefined = request.result;
      if (record && change(record)) {
        store.put(record);
        changed = true;
      }
    };
    return request;
  });
  return changed ? entry : undefined;
}

async function sendQueued(transport: Transport): Promise<FlushResult> {
  const ids = await transact('readonly', store => store.index('queuedAt').getAllKeys());
  let sent = 0;
  let failed = 0;
  for (const id of ids ?? []) {
    const record = await update(id, entry => {
      // A previous run may have crashed while sending. Reuse its idempotency key.
      if (entry.state === 'failed' || entry.nextAttemptAt > Date.now()) return false;
      entry.state = 'sending';
      return true;
    });
    if (!record) continue;

    let result: TransportResult;
    try {
      result = await transport(record);
    } catch (error) {
      result = { ok: false, error: error instanceof Error ? error.message : String(error) };
    }
    if (result.ok) {
      await transact('readwrite', store => store.delete(id));
      sent++;
      continue;
    }

    await update(id, entry => {
      entry.attempts++;
      entry.lastError = result.error ?? 'Transport failed';
      entry.nextAttemptAt = Date.now() + BACKOFF_MS[Math.min(entry.attempts, BACKOFF_MS.length) - 1];
      entry.state = entry.attempts >= 5 ? 'failed' : 'pending';
      return true;
    });
    failed++;
    break;
  }
  return { sent, failed };
}

async function runFlush(transport: Transport): Promise<FlushResult> {
  if (!await openDatabase()) return { sent: 0, failed: 0 };
  // Web Locks also serialize sends across tabs where supported.
  const run = () => sendQueued(transport);
  const locks = globalThis.navigator?.locks;
  return locks ? await locks.request(STORE, run) : run();
}

let inFlight: Promise<FlushResult> | undefined;

export function flush(transport: Transport): Promise<FlushResult> {
  // Share the whole run and its counts so concurrent callers never send a record twice.
  if (inFlight) return inFlight;
  inFlight = runFlush(transport).finally(() => {
    inFlight = undefined;
  });
  return inFlight;
}
