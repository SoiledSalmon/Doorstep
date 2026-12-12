import type { SQLiteDatabase } from 'expo-sqlite';
import { File, Directory, Paths } from 'expo-file-system';
import { CryptoDigestAlgorithm, digest, randomUUID } from 'expo-crypto';
import { ImageManipulator, SaveFormat } from 'expo-image-manipulator';
import { createDoorstepClient } from '@doorstep/shared/api';
import { enqueueInTransaction } from './storage/sync-queue.ts';

type Client = ReturnType<typeof createDoorstepClient>;

export async function queueBuildingPhoto(db: SQLiteDatabase, deviceId: string, structureId: string, uri: string) {
  const photoId = randomUUID();
  const directory = new Directory(Paths.document, 'doorstep-photos');
  directory.create({ idempotent: true, intermediates: true });
  const image = new File(directory, photoId + '.jpg');
  const thumb = new File(directory, photoId + '-thumb.jpg');
  const original = new File(uri);
  let queued = false;
  try {
    const loaded = ImageManipulator.manipulate(uri);
    loaded.resize({ width: 1600 });
    const rendered = await loaded.renderAsync();
    const resized = await rendered.saveAsync({ compress: 0.8, format: SaveFormat.JPEG });
    const tempImage = new File(resized.uri);
    tempImage.move(image);
    const thumbnail = ImageManipulator.manipulate(image.uri);
    thumbnail.resize({ width: 320 });
    const renderedThumb = await thumbnail.renderAsync();
    const preview = await renderedThumb.saveAsync({ compress: 0.75, format: SaveFormat.JPEG });
    new File(preview.uri).move(thumb);
    const bytes = await image.bytes();
    if (!bytes.length || bytes.length > 5 * 1024 * 1024) throw new Error('The resized photo is too large.');
    const hash = new Uint8Array(await digest(CryptoDigestAlgorithm.SHA256, bytes));
    const sha256 = Array.from(hash, item => item.toString(16).padStart(2, '0')).join('');
    const capturedAt = new Date().toISOString();
    await db.withExclusiveTransactionAsync(async txn => {
      await enqueueInTransaction(txn, deviceId, {
        clientOpId: randomUUID(), type: 'photo.attach', capturedAt,
        payload: { ownerType: 'structure', ownerId: structureId,
          photo: { photoId, sha256, sizeBytes: bytes.length, capturedAt, kind: 'building' } },
      });
      await txn.runAsync('INSERT INTO photo_queue VALUES (?,?,?,?)', deviceId, photoId, image.uri, sha256);
    });
    queued = true;
  } finally {
    if (original.exists) original.delete();
    if (!queued) {
      if (image.exists) image.delete();
      if (thumb.exists) thumb.delete();
    }
  }
}

export async function uploadQueuedPhotos(client: Client, db: SQLiteDatabase, token: string, deviceId: string) {
  const photos = await db.getAllAsync<{ photo_id: string; uri: string; sha256: string; attempts: number }>(`
    SELECT p.photo_id, p.uri, p.sha256, coalesce(f.attempts, 0) AS attempts
    FROM photo_queue p
    LEFT JOIN photo_upload_failures f ON f.device_id = p.device_id AND f.photo_id = p.photo_id
    WHERE p.device_id = ? AND (f.retry_after IS NULL OR f.retry_after <= ?)
      AND NOT EXISTS (
        SELECT 1 FROM sync_queue s WHERE s.device_id = p.device_id
          AND json_extract(s.body, '$.payload.photo.photoId') = p.photo_id
      )
    ORDER BY p.rowid
  `, deviceId, Date.now());

  let uploaded = 0;
  for (const photo of photos) {
    const file = new File(photo.uri);
    try {
      const bytes = await file.bytes();
      const response = await client.PUT('/photos/{photoId}', {
        headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'image/jpeg' },
        params: { header: { 'X-Content-Sha256': photo.sha256 }, path: { photoId: photo.photo_id } },
        body: photo.sha256,
        bodySerializer: () => bytes,
      });
      if (!response.response.ok) throw new Error('Photo upload was declined.');
    } catch {
      const retryAfter = Date.now() + Math.min(30_000 * 2 ** Math.min(photo.attempts, 5), 900_000);
      await db.runAsync(`
        INSERT INTO photo_upload_failures VALUES (?,?,?,?)
        ON CONFLICT(device_id,photo_id) DO UPDATE SET attempts=excluded.attempts,retry_after=excluded.retry_after
      `, deviceId, photo.photo_id, photo.attempts + 1, retryAfter);
      continue;
    }
    await db.withExclusiveTransactionAsync(async txn => {
      await txn.runAsync('DELETE FROM photo_upload_failures WHERE device_id = ? AND photo_id = ?', deviceId, photo.photo_id);
      await txn.runAsync('DELETE FROM photo_queue WHERE device_id = ? AND photo_id = ?', deviceId, photo.photo_id);
    });
    uploaded++;
    // Deleting cached files is best effort once the server has the image.
    try {
      if (file.exists) file.delete();
      const thumb = new File(Paths.document, 'doorstep-photos', photo.photo_id + '-thumb.jpg');
      if (thumb.exists) thumb.delete();
    } catch {}
  }
  return uploaded;
}
