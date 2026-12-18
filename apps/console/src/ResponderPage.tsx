import { useEffect, useState, type FormEvent } from 'react';
import { createDoorstepClient } from '@doorstep/shared/api';
import { messageForError } from '@doorstep/shared/errors';
import type { components } from '@doorstep/shared/api-types';
import { RouteSteps } from './RouteSteps';
import { browserPosition } from './LocationSharePage';
import { StandaloneShell } from './Shell';

type View = components['schemas']['ResponderView'];
type Body = components['schemas']['ResponderOutcomeInput'];
type Pending = { key: string; body: Body; jpg?: string };
type Fix = components['schemas']['Fix'];

export type PreparedPhoto = {
  jpg: string;
  mime: string;
  declaration: { photoId: string; kind: 'evidence'; sha256: string; sizeBytes: number; capturedAt: string };
};

function bytesToBase64(bytes: Uint8Array) {
  let binary = '';
  const chunk = 0x8000;
  for (let index = 0; index < bytes.length; index += chunk) {
    binary += String.fromCharCode(...bytes.subarray(index, index + chunk));
  }
  return btoa(binary);
}

async function sha256Hex(bytes: Uint8Array) {
  const digest = await crypto.subtle.digest('SHA-256', new Uint8Array(bytes));
  return Array.from(new Uint8Array(digest), value => value.toString(16).padStart(2, '0')).join('');
}

// Phones hand us HEIC and 12 MP files that createImageBitmap refuses; an <img>
// element decodes far more formats, so try it before giving up.
async function decodePhoto(file: File) {
  try {
    const bitmap = await createImageBitmap(file, { imageOrientation: 'from-image' });
    return { source: bitmap as CanvasImageSource, width: bitmap.width, height: bitmap.height,
      release: () => bitmap.close() };
  } catch {
    const url = URL.createObjectURL(file);
    const image = new Image();
    image.decoding = 'async';
    image.src = url;
    try {
      await image.decode();
    } catch (error) {
      URL.revokeObjectURL(url);
      throw error;
    }
    return { source: image as CanvasImageSource, width: image.naturalWidth || image.width,
      height: image.naturalHeight || image.height, release: () => URL.revokeObjectURL(url) };
  }
}

export async function prepareEvidencePhoto(file: File): Promise<PreparedPhoto> {
  const decoded = await decodePhoto(file);
  try {
    const scale = Math.min(1, 1280 / Math.max(decoded.width, decoded.height, 1));
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(decoded.width * scale));
    canvas.height = Math.max(1, Math.round(decoded.height * scale));
    const context = canvas.getContext('2d');
    if (!context) throw new Error('Photo encoder unavailable');
    context.drawImage(decoded.source, 0, 0, canvas.width, canvas.height);
    const url = canvas.toDataURL('image/jpeg', 0.75);
    const jpg = url.slice(url.indexOf(',') + 1);
    const bytes = Uint8Array.from(atob(jpg), character => character.charCodeAt(0));
    return { jpg, mime: 'image/jpeg', declaration: { photoId: crypto.randomUUID(), kind: 'evidence',
      sha256: await sha256Hex(bytes), sizeBytes: bytes.byteLength, capturedAt: new Date().toISOString() } };
  } finally {
    decoded.release();
  }
}

// Last resort: send the camera's own bytes when they are already a format the
// server accepts, rather than failing the whole capture.
export async function prepareEvidenceFromFile(file: File): Promise<PreparedPhoto | undefined> {
  const mime = file.type || '';
  // The upload endpoint only accepts JPEG and re-encodes it, so the raw-bytes
  // fallback is limited to camera JPEGs.
  if (!/^image\/jpe?g$/i.test(mime) || file.size > 8 * 1024 * 1024) return undefined;
  const bytes = new Uint8Array(await file.arrayBuffer());
  return { jpg: bytesToBase64(bytes), mime, declaration: { photoId: crypto.randomUUID(), kind: 'evidence',
    sha256: await sha256Hex(bytes), sizeBytes: bytes.byteLength, capturedAt: new Date().toISOString() } };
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

  return (
    <StandaloneShell tag="Dispatch" activeHref="/responder">
      <main className="public-page">
        <span className="eyebrow">Responder handoff</span>
        <h1>{token.length <= 8 ? 'Job ' + token.toUpperCase() : 'Dispatch job'}</h1>
        {view && <>
          <div className="actions">
            <span className="stamp">{view.code}</span>
            {view.unitNumber && <span className="badge">Unit {view.unitNumber}</span>}
          </div>
          {view.entranceLabel && <p className="muted" style={{ margin: 0 }}>{view.entranceLabel}</p>}
          {view.hasEntrancePhoto && <img className="door-photo" alt="Mapped entrance"
            src={origin + '/api/v1/public/responder/' + encodeURIComponent(token) + '/entrance-photo'} />}
          {view.route ? <RouteSteps route={view.route} /> : <p className="notice">{messageForError(view.routeUnavailableReason ?? undefined)}</p>}
          {pending
            ? <button disabled={busy} onClick={() => void send(pending)}>Retry saved outcome</button>
            : view.outcomeRecorded
              ? <p className="notice ok">Recorded {view.outcomeRecorded === 'reached' ? 'reached' : 'could not find'}.</p>
              : <form onSubmit={event => void record(event)}>
                <label>Add a photo (optional)<input name="photo" type="file" accept="image/*" /></label>
                <div className="actions">
                  <button type="button" className="ghost" disabled={busy} onClick={() => {
                    setBusy(true);
                    void browserPosition().then(point => { setPosition(point); setMessage('Position captured.'); })
                      .catch(() => setMessage('Position unavailable. You can still submit an outcome.'))
                      .finally(() => setBusy(false));
                  }}>{position ? 'Update position' : 'Include current position'}</button>
                  {position && <span className="badge confirmed">Position ready</span>}
                </div>
                <label>Note<textarea name="note" maxLength={1000} /></label>
                <label className="checkbox"><input type="checkbox" name="path_problem" /> Problem with the path</label>
                <div className="outcome-grid">
                  <button disabled={busy || !storageKey} type="submit" value="reached">Reached</button>
                  <button className="ghost" disabled={busy || !storageKey} type="submit" value="couldnt_find">Could not find</button>
                </div>
              </form>}
        </>}
        {message && <p className="notice" role="status">{message}</p>}
      </main>
    </StandaloneShell>
  );
}
