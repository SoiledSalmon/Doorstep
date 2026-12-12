import * as SecureStore from 'expo-secure-store';
import type { SQLiteDatabase } from 'expo-sqlite';
import type { components } from '@doorstep/shared/api-types';
import type { createDoorstepClient } from '@doorstep/shared/api';

type Capture = components['schemas']['ConsentCaptureRequest'];
const secureKey = (intent: string) => 'doorstep.consent.' + intent;

export async function storeConsent(db: SQLiteDatabase, deviceId: string, intent: string, body: Capture) {
  await db.runAsync('INSERT INTO consent_queue (device_id, intent_id, body) VALUES (?, ?, ?)', deviceId, intent, 'secure');
  try {
    await SecureStore.setItemAsync(secureKey(intent), JSON.stringify(body));
  } catch (error) {
    await SecureStore.deleteItemAsync(secureKey(intent));
    await db.runAsync('DELETE FROM consent_queue WHERE device_id = ? AND intent_id = ?', deviceId, intent);
    throw error;
  }
}

export async function sendConsents(api: ReturnType<typeof createDoorstepClient>, db: SQLiteDatabase, token: string, deviceId: string) {
  const rows = await db.getAllAsync<{ intent_id: string; body: string }>(
    'SELECT intent_id, body FROM consent_queue WHERE device_id = ? ORDER BY rowid', deviceId,
  );
  for (const row of rows) {
    const key = secureKey(row.intent_id);
    // Existing installations may carry an item captured before encrypted storage was added.
    const stored = row.body === 'secure' ? await SecureStore.getItemAsync(key) : row.body;
    if (stored) {
      try {
        const { data } = await api.POST('/consents', {
          headers: { Authorization: 'Bearer ' + token },
          params: { header: { 'Idempotency-Key': row.intent_id, 'X-Device-Id': deviceId } },
          body: JSON.parse(stored) as Capture,
        });
        if (!data?.consentIds.length) continue;
      } catch {
        continue;
      }
    }
    await SecureStore.deleteItemAsync(key);
    await db.runAsync('DELETE FROM consent_queue WHERE device_id = ? AND intent_id = ?', deviceId, row.intent_id);
  }
  return (await db.getFirstAsync<{ total: number }>(
    'SELECT count(*) AS total FROM consent_queue WHERE device_id = ?', deviceId,
  ))?.total ?? 0;
}
