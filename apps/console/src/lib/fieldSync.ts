/**
 * The bridge between the outbox and the sync API.
 *
 * A queued record holds the intent — what the mapper captured — not the wire
 * operations. Sequence numbers belong to the device and are only valid at send
 * time, so they are assigned here, once, immediately before the push. Sending a
 * record twice therefore replays the same client ids under the same idempotency
 * key, which is what makes a retry safe.
 */
import { flush, type OutboxRecord } from './outbox';
import { send } from './rest';

export type PreparedPhoto = {
  mime: string;
  jpg: string;
  declaration: { photoId: string; sha256: string; sizeBytes: number };
};

export type CapturePayload = {
  zoneId: string;
  pin: { lat: number; lon: number };
  name: string;
  material: string;
  colour: string;
  floors: number;
  units: number;
  photo?: PreparedPhoto;
  // Ids are fixed when the capture is queued, never at send time. A retry must
  // replay the same identities or the registry ends up with two buildings.
  structureId: string;
  entranceId: string;
  unitIds: string[];
  clientOpIds: string[];
};

export type WalkPayload = {
  zoneId: string;
  startedAt: string;
  endedAt: string;
  fixes: { lat: number; lon: number; accuracyM: number; capturedAt: string }[];
  traceId: string;
  clientOpId: string;
};

export type TaskPayload = {
  taskId: string;
  result: 'verified_unchanged' | 'corrected' | 'not_found';
  clientOpId: string;
};

export function newTaskPayload(taskId: string, result: TaskPayload['result']): TaskPayload {
  // Fixed at enqueue time so a retry reports the same completion, not a second one.
  return { taskId, result, clientOpId: crypto.randomUUID() };
}

export function newCapturePayload(input: Omit<CapturePayload, 'structureId' | 'entranceId' | 'unitIds' | 'clientOpIds'>): CapturePayload {
  return {
    ...input,
    structureId: crypto.randomUUID(),
    entranceId: crypto.randomUUID(),
    unitIds: Array.from({ length: input.units }, () => crypto.randomUUID()),
    clientOpIds: Array.from({ length: input.units + 2 }, () => crypto.randomUUID()),
  };
}

export function newWalkPayload(input: Omit<WalkPayload, 'traceId' | 'clientOpId'>): WalkPayload {
  return { ...input, traceId: crypto.randomUUID(), clientOpId: crypto.randomUUID() };
}

const deviceKey = (accountId: string) => `doorstep.device.${accountId}`;
const seqKey = (accountId: string) => `doorstep.seq.${accountId}`;

function read(key: string): string {
  try { return localStorage.getItem(key) ?? ''; } catch { return ''; }
}

function remember(key: string, value: string) {
  try { localStorage.setItem(key, value); } catch { /* private mode */ }
}

export function storedDevice(accountId: string): string {
  return read(deviceKey(accountId));
}

export async function ensureDevice(origin: string, token: string, accountId: string): Promise<string> {
  const existing = storedDevice(accountId);
  if (existing) return existing;
  const created = await send<{ id: string }>(origin, token, 'POST', '/devices',
    { deviceId: crypto.randomUUID(), label: 'Web field device' });
  if (!created.ok || !created.data?.id) throw new Error(created.errorCode ?? 'DEVICE_FAILED');
  remember(deviceKey(accountId), created.data.id);
  return created.data.id;
}

/** Ask the server where this device's sequence is, and trust whichever is further along. */
async function nextSeq(origin: string, token: string, deviceId: string, accountId: string): Promise<number> {
  const status = await send<{ lastAppliedSeq: number }>(origin, token, 'POST', '/sync/status',
    { pendingOps: 0, pendingPhotos: 0, pendingConsents: 0, reportedAt: new Date().toISOString() },
    { 'X-Device-Id': deviceId });
  const stored = Number(read(seqKey(accountId)) || 0) || 0;
  const last = status.ok && typeof status.data?.lastAppliedSeq === 'number' ? status.data.lastAppliedSeq : 0;
  return Math.max(last, stored) + 1;
}

function captureOperations(payload: CapturePayload, seq: number) {
  const { structureId, entranceId, unitIds, clientOpIds, pin } = payload;
  const halfLon = 0.00008;
  const halfLat = 0.00007;
  const capturedAt = new Date().toISOString();
  const operations = [
    {
      clientOpId: clientOpIds[0], seq, opType: 'structure.create', capturedAt,
      payload: {
        id: structureId, zoneId: payload.zoneId,
        footprint: { type: 'Polygon', coordinates: [[
          [pin.lon - halfLon, pin.lat - halfLat], [pin.lon + halfLon, pin.lat - halfLat],
          [pin.lon + halfLon, pin.lat + halfLat], [pin.lon - halfLon, pin.lat + halfLat],
          [pin.lon - halfLon, pin.lat - halfLat],
        ]] },
        centroid: { type: 'Point', coordinates: [pin.lon, pin.lat] },
        material: payload.material, colour: payload.colour, floors: payload.floors,
        landmarkName: payload.name,
      },
    },
    {
      clientOpId: clientOpIds[1], seq: seq + 1, opType: 'entrance.create', capturedAt,
      payload: {
        id: entranceId, structureId, label: 'Main entrance', isPrimary: true,
        location: { type: 'Point', coordinates: [pin.lon, pin.lat - halfLat] },
      },
    },
    ...unitIds.map((unitId, index) => ({
      clientOpId: clientOpIds[index + 2], seq: seq + 2 + index, opType: 'unit.create', capturedAt,
      payload: {
        id: unitId, structureId, number: index + 1,
        label: `Unit ${index + 1}`, entranceId: index === 0 ? entranceId : undefined,
      },
    })),
  ];
  return { structureId, operations };
}

function taskOperations(payload: TaskPayload, seq: number) {
  return [{
    clientOpId: payload.clientOpId, seq, opType: 'task.complete',
    capturedAt: new Date().toISOString(),
    payload: { taskId: payload.taskId, result: payload.result },
  }];
}

function walkOperations(payload: WalkPayload, seq: number) {
  return [{
    clientOpId: payload.clientOpId, seq, opType: 'trace.submit',
    capturedAt: new Date().toISOString(),
    payload: {
      traceId: payload.traceId, zoneId: payload.zoneId, purpose: 'walk',
      startedAt: payload.startedAt, endedAt: payload.endedAt, complete: true, fixes: payload.fixes,
    },
  }];
}

async function uploadPhoto(origin: string, token: string, deviceId: string, structureId: string,
                           photo: PreparedPhoto): Promise<boolean> {
  const attach = await send<{ id: string }>(origin, token, 'POST', '/photos/attach', {
    id: photo.declaration.photoId, structureId, sha256: photo.declaration.sha256,
    sizeBytes: photo.declaration.sizeBytes, contentType: photo.mime,
  }, { 'X-Device-Id': deviceId });
  if (!attach.ok || !attach.data?.id) return false;

  const bytes = Uint8Array.from(atob(photo.jpg), character => character.charCodeAt(0));
  const body = new FormData();
  body.append('file', new Blob([bytes], { type: photo.mime }), 'capture.' + (photo.mime.split('/')[1] || 'jpg'));
  const response = await fetch(origin.replace(/\/+$/, '') + `/api/v1/photos/${attach.data.id}/upload`, {
    method: 'PUT',
    headers: {
      Authorization: 'Bearer ' + token,
      'X-Device-Id': deviceId,
      'Idempotency-Key': crypto.randomUUID(),
    },
    body,
  });
  return response.ok;
}

export function makeTransport(origin: string, token: string, accountId: string) {
  return async (record: OutboxRecord): Promise<{ ok: boolean; retryable?: boolean; error?: string }> => {
    try {
      const deviceId = await ensureDevice(origin, token, accountId);
      const seq = await nextSeq(origin, token, deviceId, accountId);
      const payload = record.payload as CapturePayload & WalkPayload & TaskPayload;
      const built = record.kind === 'capture'
        ? captureOperations(payload, seq)
        : record.kind === 'walk'
          ? { structureId: '', operations: walkOperations(payload, seq) }
          : { structureId: '', operations: taskOperations(payload, seq) };

      const response = await send<{ results: { status: string; error?: { code?: string } }[] }>(
        origin, token, 'POST', '/sync/push', { operations: built.operations },
        { 'X-Device-Id': deviceId, 'Idempotency-Key': record.idempotencyKey },
      );
      if (!response.ok) {
        // A 5xx or a dead socket is worth retrying; a 4xx will fail the same way again.
        return { ok: false, retryable: response.status >= 500, error: response.errorCode ?? `HTTP ${response.status}` };
      }
      const results = response.data?.results ?? [];
      const rejected = results.find(row => row.status !== 'applied' && row.status !== 'duplicate');
      if (rejected) return { ok: false, retryable: false, error: rejected.error?.code ?? rejected.status };

      remember(seqKey(accountId), String(seq + built.operations.length - 1));

      // The photo waits until its record is accepted, so it can never point at a missing building.
      if (record.kind === 'capture' && payload.photo) {
        await uploadPhoto(origin, token, deviceId, built.structureId, payload.photo);
      }
      return { ok: true };
    } catch (error) {
      return { ok: false, retryable: true, error: error instanceof Error ? error.message : 'network' };
    }
  };
}

export function flushField(origin: string, token: string, accountId: string) {
  return flush(makeTransport(origin, token, accountId));
}
