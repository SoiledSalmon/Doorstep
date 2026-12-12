import { useEffect, useState, type FormEvent } from 'react';
import { createDoorstepClient } from '@doorstep/shared/api';
import { messageForError } from '@doorstep/shared/errors';
import type { components } from '@doorstep/shared/api-types';
import { RouteSteps } from './RouteSteps';
import { browserPosition } from './LocationSharePage';

type View = components['schemas']['ResponderView'];
type Body = components['schemas']['ResponderOutcomeInput'];
type Pending = { key: string; body: Body; jpg?: string };
type Fix = components['schemas']['Fix'];

export async function prepareEvidencePhoto(file: File) {
  const image = await createImageBitmap(file);
  const canvas = document.createElement('canvas');
  const scale = Math.min(1, 1280 / Math.max(image.width, image.height));
  canvas.width = Math.max(1, Math.round(image.width * scale));
  canvas.height = Math.max(1, Math.round(image.height * scale));
  const context = canvas.getContext('2d');
  if (!context) { image.close(); throw new Error('Photo encoder unavailable'); }
  context.drawImage(image, 0, 0, canvas.width, canvas.height);
  image.close();
  const url = canvas.toDataURL('image/jpeg', 0.75);
  const jpg = url.slice(url.indexOf(',') + 1);
  const bytes = Uint8Array.from(atob(jpg), char => char.charCodeAt(0));
  const digest = await crypto.subtle.digest('SHA-256', bytes);
  const sha256 = Array.from(new Uint8Array(digest), value => value.toString(16).padStart(2, '0')).join('');
  return { jpg, declaration: { photoId: crypto.randomUUID(), kind: 'evidence' as const,
    sha256, sizeBytes: bytes.byteLength, capturedAt: new Date().toISOString() } };
}

export function ResponderPage({ origin, token }: { origin: string; token: string }) {
  const api = createDoorstepClient(origin);
  const path = { token };
  const [view, setView] = useState<View>();
  const [message, setMessage] = useState('Opening dispatch…');
  const [storageKey, setStorageKey] = useState('');
  const [pending, setPending] = useState<Pending>();
  const [busy, setBusy] = useState(false);
  const [position, setPosition] = useState<Fix>();

  useEffect(() => {
    const controller = new AbortController();
    const load = async () => {
      try {
        const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(token));
        const key = 'doorstep.outcome.' + Array.from(new Uint8Array(digest), value => value.toString(16).padStart(2, '0')).join('');
        const { data, error, response } = await api.GET('/public/responder/{token}', { params: { path }, signal: controller.signal });
        if (controller.signal.aborted) return;
        if (!data) {
          if ([404, 410].includes(response.status)) localStorage.removeItem(key);
          setMessage(messageForError(error?.error?.code));
          return;
        }
        const queued = localStorage.getItem(key);
        setStorageKey(key);
        if (queued) setPending(JSON.parse(queued));
        setView(data);
        setMessage('');
      } catch {
        if (!controller.signal.aborted) setMessage('Could not open the dispatch. Check your connection.');
      }
    };
    void load();
    const timer = window.setInterval(async () => {
      try {
        const { response, error } = await api.GET('/public/responder/{token}', { params: { path }, signal: controller.signal });
        if (!controller.signal.aborted && [404, 410].includes(response.status)) {
          setView(undefined);
          setMessage(messageForError(error?.error?.code));
        }
      } catch { /* Keep the already opened route available while disconnected. */ }
    }, 30000);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [origin, token]);

  useEffect(() => {
    if (!view?.expiresAt) return;
    const expires = Date.parse(view.expiresAt);
    if (!Number.isFinite(expires)) return;
    function checkExpiry() {
      if (Date.now() < expires) return;
      setView(undefined);
      setMessage(messageForError('LINK_EXPIRED'));
    }
    checkExpiry();
    const timeout = window.setTimeout(checkExpiry, Math.max(0, expires - Date.now()));
    window.addEventListener('focus', checkExpiry);
    document.addEventListener('visibilitychange', checkExpiry);
    return () => {
      window.clearTimeout(timeout);
      window.removeEventListener('focus', checkExpiry);
      document.removeEventListener('visibilitychange', checkExpiry);
    };
  }, [view?.expiresAt]);

  async function send(intent: Pending) {
    setBusy(true);
    try {
      const { data, error, response } = await api.POST('/public/responder/{token}/outcome', {
        params: { path, header: { 'Idempotency-Key': intent.key } }, body: intent.body,
      });
      const declaration = intent.body.photos?.[0];
      if (data && intent.jpg && declaration) {
        const upload = await api.PUT('/public/responder/{token}/photos/{photoId}', {
          headers: { 'Content-Type': 'image/jpeg' },
          params: { path: { token, photoId: declaration.photoId }, header: { 'X-Content-Sha256': declaration.sha256 } },
          body: intent.jpg, bodySerializer: encoded => Uint8Array.from(atob(encoded), char => char.charCodeAt(0)),
        });
        if (!upload.response.ok && upload.response.status !== 410) {
          setMessage('Outcome received. The evidence photo is still queued.');
          return;
        }
        if (upload.response.status === 410) {
          localStorage.removeItem(storageKey);
          setPending(undefined);
          setView(undefined);
          setMessage(messageForError(upload.error?.error?.code));
          return;
        }
      }
      if (data || [404, 410].includes(response.status)) {
        localStorage.removeItem(storageKey);
        setPending(undefined);
      }
      if ([404, 410].includes(response.status)) setView(undefined);
      else if (data) setView(current => current ? { ...current, outcomeRecorded: intent.body.outcome } : current);
      setMessage(data ? 'Outcome received.' : messageForError(error?.error?.code));
    } catch {
      setMessage('Outcome saved on this device. Reconnect and retry.');
    } finally {
      setBusy(false);
    }
  }

  async function record(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    const submitter = (event.nativeEvent as SubmitEvent).submitter as HTMLButtonElement | null;
    if (submitter?.value !== 'reached' && submitter?.value !== 'couldnt_find') return;
    const intent: Pending = { key: crypto.randomUUID(), body: {
      outcome: submitter.value, pressedAt: new Date().toISOString(), position,
      note: String(values.get('note') ?? '').trim() || undefined,
      tags: values.get('path_problem') === 'on' ? ['path_problem'] : undefined,
    } };
    const file = values.get('photo');
    if (file instanceof File && file.size) {
      setBusy(true);
      try {
        const photo = await prepareEvidencePhoto(file);
        intent.body.photos = [photo.declaration];
        intent.jpg = photo.jpg;
      } catch {
        setMessage('Could not prepare that photo. Choose another image or submit without a photo.');
        setBusy(false);
        return;
      }
    }
    try {
      localStorage.setItem(storageKey, JSON.stringify(intent));
    } catch {
      setMessage('This browser could not save the outcome. Keep the page open and retry.');
    }
    setPending(intent);
    await send(intent);
  }

  return <main>
    <h1>Doorstep dispatch</h1>
    {view && <>
      <h2>{view.code}{view.unitNumber ? ' · Unit ' + view.unitNumber : ''}</h2>
      {view.entranceLabel && <p>{view.entranceLabel}</p>}
      {view.hasEntrancePhoto && <img className="entrance-photo" alt="Mapped entrance"
        src={origin + '/api/v1/public/responder/' + encodeURIComponent(token) + '/entrance-photo'} />}
      {view.route ? <RouteSteps route={view.route} /> : <p>{messageForError(view.routeUnavailableReason ?? undefined)}</p>}
      {view.destination && <p>Destination {view.destination.coordinates[1].toFixed(5)}, {view.destination.coordinates[0].toFixed(5)}</p>}
      {pending
        ? <button disabled={busy} onClick={() => void send(pending)}>Retry saved outcome</button>
        : view.outcomeRecorded
          ? <p>Recorded {view.outcomeRecorded === 'reached' ? 'reached' : 'could not find'}.</p>
          : <form onSubmit={event => void record(event)}>
            <label>Evidence photo<input name="photo" type="file" accept="image/*" /></label>
            <button type="button" disabled={busy} onClick={() => {
              setBusy(true);
              void browserPosition().then(point => { setPosition(point); setMessage('Position captured.'); })
                .catch(() => setMessage('Position unavailable. You can still submit an outcome.'))
                .finally(() => setBusy(false));
            }}>{position ? 'Update position' : 'Include current position'}</button>
            <label>Note<textarea name="note" maxLength={1000} /></label>
            <label className="checkbox"><input type="checkbox" name="path_problem" /> Problem with the path</label>
            <div className="actions">
              <button disabled={busy || !storageKey} type="submit" value="reached">Reached</button>
              <button disabled={busy || !storageKey} type="submit" value="couldnt_find">Could not find</button>
            </div>
          </form>}
    </>}
    {message && <p role="status">{message}</p>}
  </main>;
}
