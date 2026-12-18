import { useEffect, useState } from 'react';
import { createDoorstepClient } from '@doorstep/shared/api';
import { messageForError } from '@doorstep/shared/errors';
import type { components } from '@doorstep/shared/api-types';
import { StandaloneShell } from './Shell';

type Fix = components['schemas']['Fix'];
type Pending = { key: string; position?: Fix; landmarkText?: string };

export function browserPosition(): Promise<Fix> {
  return new Promise((resolve, reject) => {
    if (!navigator.geolocation) return reject(new Error('Location not available'));
    navigator.geolocation.getCurrentPosition(({ coords, timestamp }) => resolve({
      lon: coords.longitude, lat: coords.latitude, accuracyM: coords.accuracy,
      capturedAt: new Date(timestamp).toISOString(),
    }), reject, { enableHighAccuracy: true, timeout: 10000 });
  });
}

export function LocationSharePage({ origin, token }: { origin: string; token: string }) {
  const api = createDoorstepClient(origin);
  const path = { token };
  const [active, setActive] = useState(false);
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);
  const [landmark, setLandmark] = useState('');
  const [message, setMessage] = useState('Checking the location link…');
  const [pending, setPending] = useState<Pending>();

  useEffect(() => {
    const controller = new AbortController();
    api.GET('/public/location-shares/{token}', { params: { path }, signal: controller.signal })
      .then(({ data, error }) => {
        if (controller.signal.aborted) return;
        setActive(Boolean(data));
        setMessage(data ? '' : messageForError(error?.error?.code));
      }).catch(() => {
        if (!controller.signal.aborted) setMessage('Could not open this link. Check your connection.');
      });
    return () => controller.abort();
  }, [origin, token]);

  async function send(value: Pending) {
    setPending(value);
    setBusy(true);
    try {
      const { data, error, response } = await api.POST('/public/location-shares/{token}', {
        params: { path, header: { 'Idempotency-Key': value.key } },
        body: { position: value.position, landmarkText: value.landmarkText },
      });
      if (data) {
        setSent(true);
        setPending(undefined);
        setMessage('');
      } else {
        if ([404, 410].includes(response.status)) setActive(false);
        setMessage(messageForError(error?.error?.code));
      }
    } catch {
      setMessage('Location was not confirmed. Check your connection and retry.');
    } finally {
      setBusy(false);
    }
  }

  async function useLocation() {
    setBusy(true);
    setMessage('');
    try {
      await send({ key: crypto.randomUUID(), position: await browserPosition() });
    } catch {
      setMessage('Location permission is unavailable. Send a nearby landmark instead.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <StandaloneShell tag="Location share">
      <main className="public-page">
        <span className="eyebrow">One-time caller link</span>
        <h1>Share location</h1>
        {sent ? <p className="notice ok" role="status">Location sent.</p> : active && <>
          <div className="actions">
            <button disabled={busy || Boolean(pending)} onClick={() => void useLocation()}>Send my location</button>
          </div>
          <form onSubmit={event => {
            event.preventDefault();
            void send({ key: crypto.randomUUID(), landmarkText: landmark.trim() });
          }}>
            <label>Nearby landmark<textarea maxLength={300} value={landmark} onChange={event => setLandmark(event.target.value)} /></label>
            <div className="actions">
              <button className="ghost" disabled={busy || !landmark.trim() || Boolean(pending)}>Send landmark</button>
            </div>
          </form>
          {pending && <div className="actions"><button disabled={busy} onClick={() => void send(pending)}>Retry location</button></div>}
        </>}
        {message && <p className="notice" role="status">{message}</p>}
      </main>
    </StandaloneShell>
  );
}
