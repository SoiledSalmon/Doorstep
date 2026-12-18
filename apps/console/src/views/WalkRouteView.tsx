import { useEffect, useMemo, useRef, useState } from 'react';
import { createDoorstepClient } from '@doorstep/shared/api';
import type { components } from '@doorstep/shared/api-types';
import { enqueue, newIdempotencyKey } from '../lib/outbox';
import { ensureDevice, newWalkPayload } from '../lib/fieldSync';
import { useOutbox } from '../lib/useOutbox';

type Zone = components['schemas']['Zone'];
type Fix = { lat: number; lon: number; accuracyM: number; capturedAt: string };

function metresBetween(a: Fix, b: Fix) {
  const R = 6371000;
  const toRad = (value: number) => value * Math.PI / 180;
  const dLat = toRad(b.lat - a.lat);
  const dLon = toRad(b.lon - a.lon);
  const lat = toRad((a.lat + b.lat) / 2);
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(lat) * Math.cos(lat) * Math.sin(dLon / 2) ** 2;
  return 2 * R * Math.asin(Math.min(1, Math.sqrt(h)));
}

export function WalkRouteView({ origin, token, accountId }: {
  origin: string; token: string; accountId: string;
}) {
  const api = useMemo(() => createDoorstepClient(origin), [origin]);
  const headers = { Authorization: 'Bearer ' + token };

  const [zones, setZones] = useState<Zone[]>([]);
  const [zoneId, setZoneId] = useState('');
  const [recording, setRecording] = useState(false);
  const [fixes, setFixes] = useState<Fix[]>([]);
  const [startedAt, setStartedAt] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [ready, setReady] = useState(false);
  const [message, setMessage] = useState('');
  const [tick, setTick] = useState(0);
  const watchId = useRef<number | null>(null);

  const { waiting, sending, flushNow } = useOutbox(origin, token, accountId);

  useEffect(() => {
    let cancelled = false;
    ensureDevice(origin, token, accountId)
      .then(() => { if (!cancelled) setReady(true); })
      .catch(() => { if (!cancelled) setMessage('Could not prepare this browser for recording.'); });
    return () => { cancelled = true; };
  }, [origin, token, accountId]);

  useEffect(() => {
    const controller = new AbortController();
    api.GET('/zones', { headers, signal: controller.signal }).then(({ data }) => {
      if (controller.signal.aborted || !data?.length) return;
      setZones(data);
      setZoneId(previous => data.some(z => z.id === previous) ? previous : data[0].id);
    }).catch(() => { if (!controller.signal.aborted) setMessage('Could not load areas.'); });
    return () => controller.abort();
  }, [origin, token]);

  useEffect(() => () => { if (watchId.current !== null) navigator.geolocation.clearWatch(watchId.current); }, []);

  // A visible clock reassures the walker that something is actually being recorded.
  useEffect(() => {
    if (!recording) return;
    const timer = window.setInterval(() => setTick(value => value + 1), 1000);
    return () => window.clearInterval(timer);
  }, [recording]);

  function start() {
    if (!('geolocation' in navigator)) { setMessage('This browser cannot read a location.'); return; }
    if (!window.isSecureContext) {
      setMessage('Recording needs a secure page. Open the console over its https:// address.');
      return;
    }
    setMessage('');
    setFixes([]);
    setStartedAt(new Date().toISOString());
    watchId.current = navigator.geolocation.watchPosition(
      position => {
        setFixes(current => [...current, {
          lat: Number(position.coords.latitude.toFixed(6)),
          lon: Number(position.coords.longitude.toFixed(6)),
          accuracyM: Number(position.coords.accuracy.toFixed(1)),
          capturedAt: new Date(position.timestamp).toISOString(),
        }]);
      },
      error => {
        setMessage(error.code === error.PERMISSION_DENIED
          ? 'Location permission was denied. Allow it for this site and try again.'
          : 'Lost the location fix. Step into the open and keep this page open.');
      },
      { enableHighAccuracy: true, maximumAge: 0, timeout: 20000 },
    );
    setRecording(true);
  }

  async function stop(discard = false) {
    if (watchId.current !== null) {
      navigator.geolocation.clearWatch(watchId.current);
      watchId.current = null;
    }
    setRecording(false);
    if (discard) { setFixes([]); setStartedAt(undefined); setMessage('Walk discarded.'); return; }
    if (!zoneId) { setMessage('Choose the area you walked in.'); return; }
    if (fixes.length < 5) {
      setMessage(`Only ${fixes.length} point${fixes.length === 1 ? '' : 's'} recorded. Walk a few more steps so the path is usable.`);
      return;
    }

    setBusy(true);
    try {
      const endedAt = new Date().toISOString();
      const payload = newWalkPayload({ zoneId, startedAt: startedAt ?? endedAt, endedAt, fixes });
      // Written to this phone first, so a dead network cannot lose the walk.
      await enqueue({ kind: 'walk', payload, idempotencyKey: newIdempotencyKey() });
      const result = await flushNow();
      setMessage(result.sent > 0
        ? `Walk saved · ${fixes.length} points · ${Math.round(distance)} m. It can now be turned into routes.`
        : 'Walk saved on this phone. It will send as soon as the signal returns.');
      setFixes([]);
      setStartedAt(undefined);
    } finally {
      setBusy(false);
    }
  }

  const distance = useMemo(() => fixes.reduce((total, fix, index) =>
    index === 0 ? 0 : total + metresBetween(fixes[index - 1], fix), 0), [fixes]);
  const weak = fixes.filter(fix => fix.accuracyM > 25).length;
  const elapsed = startedAt ? Math.round((Date.now() - new Date(startedAt).getTime()) / 1000) : 0;
  void tick;

  return (
    <div className="stack">
      <div className="card tight">
        <div className="row" style={{ justifyContent: 'space-between' }}>
          <div>
            <span className="eyebrow">Field paths</span>
            <h2 style={{ marginTop: '.25rem', marginBottom: '.2rem' }}>Record a walk</h2>
            <p className="muted small" style={{ margin: 0 }}>
              Walk the path you want the map to know. Keep this page open; it records your position
              as you go and saves the path when you stop.
            </p>
          </div>
          <span className={`badge ${waiting > 0 ? 'pending' : ready ? 'confirmed' : 'pending'}`}>
            {waiting > 0 ? `${waiting} waiting to send` : ready ? 'Ready to record' : 'Setting up…'}
          </span>
          {waiting > 0 && (
            <button type="button" className="ghost sm" disabled={sending} onClick={() => void flushNow()}>
              {sending ? 'Sending…' : 'Send now'}
            </button>
          )}
        </div>
      </div>

      <div className="card">
        <div className="row">
          <label style={{ flex: '1 1 14rem' }}>Area
            <select value={zoneId} disabled={recording} onChange={event => setZoneId(event.target.value)}>
              {zones.map(zone => <option key={zone.id} value={zone.id}>{zone.name ?? zone.id.slice(-4)}</option>)}
            </select>
          </label>
        </div>

        <div className="actions" style={{ marginTop: '.9rem' }}>
          {!recording
            ? <button type="button" disabled={busy || !ready} onClick={start}>Start walking</button>
            : <button type="button" className="ghost" onClick={() => void stop(false)} disabled={busy}>
                {busy ? 'Saving…' : 'Stop and save'}
              </button>}
          {(recording || fixes.length > 0) && (
            <button type="button" className="ghost" disabled={busy} onClick={() => void stop(true)}>Discard</button>
          )}
        </div>

        {(recording || fixes.length > 0) && (
          <div className="stat-row" style={{ marginTop: '1rem' }}>
            <div className="stat accent"><div className="n">{fixes.length}</div><div className="k">Points</div></div>
            <div className="stat"><div className="n">{Math.round(distance)} m</div><div className="k">Distance</div></div>
            <div className="stat"><div className="n">{Math.floor(elapsed / 60)}m {elapsed % 60}s</div><div className="k">Time</div></div>
            <div className="stat"><div className="n">{weak}</div><div className="k">Weak fixes</div></div>
          </div>
        )}

        {recording && <p className="notice" style={{ marginTop: '.85rem' }}>
          Recording. Walk the path end to end, then press Stop and save.
        </p>}
        {message && <p className="notice" role="status" style={{ marginTop: '.85rem' }}>{message}</p>}
      </div>

      <div className="card tight">
        <h3>What happens next</h3>
        <ol className="small muted" style={{ margin: 0, paddingLeft: '1.2rem' }}>
          <li>You walk the path with this page open.</li>
          <li>Press <strong>Stop and save</strong>. The walk is stored on the phone and sent when there is signal.</li>
          <li>An administrator builds routes from the walks and publishes them.</li>
          <li>Responders then get directions along the paths you walked.</li>
        </ol>
      </div>
    </div>
  );
}
