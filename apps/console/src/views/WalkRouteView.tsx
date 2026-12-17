import { useEffect, useMemo, useRef, useState } from 'react';
import { createDoorstepClient } from '@doorstep/shared/api';
import type { components } from '@doorstep/shared/api-types';
import { send } from '../lib/rest';

type Zone = components['schemas']['Zone'];
type OpResult = { status: string; code?: string; message?: string };

type Fix = { lat: number; lon: number; accuracyM: number; capturedAt: string };

const stored = (key: string) => { try { return localStorage.getItem(key); } catch { return null; } };
const store = (key: string, value: string) => {
  try { localStorage.setItem(key, value); } catch { /* private mode */ }
};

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
  const deviceKey = `doorstep.device.${accountId}`;
  const seqKey = `doorstep.seq.${accountId}`;

  const [deviceId, setDeviceId] = useState(() => stored(deviceKey) ?? '');
  const [nextSeq, setNextSeq] = useState(() => Number(stored(seqKey) ?? 0) + 1);
  const [zones, setZones] = useState<Zone[]>([]);
  const [zoneId, setZoneId] = useState('');
  const [recording, setRecording] = useState(false);
  const [fixes, setFixes] = useState<Fix[]>([]);
  const [startedAt, setStartedAt] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [lastTrace, setLastTrace] = useState('');
  const watchId = useRef<number | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      let id = stored(deviceKey);
      if (!id) {
        const created = await send<{ id: string }>(origin, token, 'POST', '/devices',
          { deviceId: crypto.randomUUID(), label: 'Web route walk' });
        if (created.ok && created.data?.id) { id = created.data.id; store(deviceKey, id); }
      }
      if (cancelled || !id) return;
      setDeviceId(id);
      const status = await send<{ lastAppliedSeq: number }>(origin, token, 'POST', '/sync/status',
        { pendingOps: 0, pendingPhotos: 0, pendingConsents: 0, reportedAt: new Date().toISOString() },
        { 'X-Device-Id': id });
      if (!cancelled && status.ok && typeof status.data?.lastAppliedSeq === 'number') {
        setNextSeq(status.data.lastAppliedSeq + 1);
        store(seqKey, String(status.data.lastAppliedSeq));
      }
    })().catch(() => { if (!cancelled) setMessage('Could not enrol this browser as a field device.'); });
    return () => { cancelled = true; };
  }, [origin, token, accountId]);

  useEffect(() => {
    const controller = new AbortController();
    api.GET('/zones', { headers, signal: controller.signal }).then(({ data }) => {
      if (controller.signal.aborted || !data?.length) return;
      setZones(data);
      setZoneId(previous => data.some(z => z.id === previous) ? previous : data[0].id);
    }).catch(() => { if (!controller.signal.aborted) setMessage('Could not load zones.'); });
    return () => controller.abort();
  }, [origin, token]);

  useEffect(() => () => { if (watchId.current !== null) navigator.geolocation.clearWatch(watchId.current); }, []);

  function start() {
    if (!('geolocation' in navigator)) { setMessage('This browser cannot read a location.'); return; }
    if (!window.isSecureContext) {
      setMessage('Walking needs a secure page (https://). Open the console over the Tailscale HTTPS address.');
      return;
    }
    setMessage('');
    setLastTrace('');
    setFixes([]);
    const started = new Date().toISOString();
    setStartedAt(started);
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
          : 'Lost the location fix. Walk into the open and keep the page open.');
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
    if (!deviceId) { setMessage('This browser is not enrolled yet. Reload and try again.'); return; }
    if (!zoneId) { setMessage('Pick the zone you walked in.'); return; }
    if (fixes.length < 5) {
      setMessage(`Only ${fixes.length} point${fixes.length === 1 ? '' : 's'} recorded. Walk at least a few steps so the path is usable.`);
      return;
    }

    setBusy(true);
    try {
      const endedAt = new Date().toISOString();
      const traceId = crypto.randomUUID();
      const operations = [{
        clientOpId: crypto.randomUUID(), seq: nextSeq, opType: 'trace.submit', capturedAt: endedAt,
        payload: {
          traceId, zoneId, purpose: 'walk', startedAt: startedAt ?? endedAt, endedAt, complete: true,
          fixes,
        },
      }];
      const response = await send<{ results: OpResult[] }>(origin, token, 'POST', '/sync/push',
        { operations }, { 'X-Device-Id': deviceId });
      if (!response.ok) {
        setMessage(response.errorCode === 'ZONE_NOT_ASSIGNED'
          ? 'This account is not assigned to that zone.'
          : 'The walk was refused. Try again.');
        return;
      }
      const rows = response.data?.results ?? [];
      const applied = rows.some(row => row.status === 'applied' || row.status === 'duplicate');
      if (!applied) { setMessage('The walk was not accepted. Check the zone and try again.'); return; }
      setNextSeq(nextSeq + 1);
      store(seqKey, String(nextSeq));
      setLastTrace(traceId);
      setMessage(`Walk saved · ${fixes.length} points · ${Math.round(distance)} m. An admin can now build routes from it.`);
      setFixes([]);
      setStartedAt(undefined);
    } catch {
      setMessage('The server could not be reached. Your walk is still on screen — try saving again.');
    } finally {
      setBusy(false);
    }
  }

  const distance = useMemo(() => fixes.reduce((total, fix, index) =>
    index === 0 ? 0 : total + metresBetween(fixes[index - 1], fix), 0), [fixes]);
  const weak = fixes.filter(fix => fix.accuracyM > 25).length;
  const elapsed = startedAt ? Math.round((Date.now() - new Date(startedAt).getTime()) / 1000) : 0;

  return (
    <div className="stack">
      <div className="card tight">
        <div className="row" style={{ justifyContent: 'space-between' }}>
          <div>
            <h2 style={{ marginBottom: '.2rem' }}>Walk a route</h2>
            <p className="muted small" style={{ margin: 0 }}>
              Walk the path you want on the map. Every few steps are recorded, then sent as a trace
              that admin turns into walking routes.
            </p>
          </div>
          <span className={`badge ${deviceId ? 'confirmed' : 'pending'}`}>
            {deviceId ? 'device enrolled' : 'enrolling…'}
          </span>
        </div>
      </div>

      <div className="card">
        <div className="row">
          <label style={{ flex: '1 1 14rem' }}>Zone
            <select value={zoneId} disabled={recording} onChange={event => setZoneId(event.target.value)}>
              {zones.map(zone => <option key={zone.id} value={zone.id}>{zone.name ?? zone.codePrefix ?? zone.id.slice(-4)}</option>)}
            </select>
          </label>
        </div>

        <div className="actions" style={{ marginTop: '.9rem' }}>
          {!recording
            ? <button type="button" disabled={busy || !deviceId} onClick={start}>Start walking</button>
            : <button type="button" className="ghost" onClick={() => void stop(false)} disabled={busy}>
                {busy ? 'Saving…' : 'Stop and save'}
              </button>}
          {(recording || fixes.length > 0) && (
            <button type="button" className="ghost" disabled={busy} onClick={() => void stop(true)}>Discard</button>
          )}
        </div>

        {(recording || fixes.length > 0) && (
          <div className="outcome-grid" style={{ marginTop: '.9rem' }}>
            <div><span className="small muted">Points</span><strong>{fixes.length}</strong></div>
            <div><span className="small muted">Distance</span><strong>{Math.round(distance)} m</strong></div>
            <div><span className="small muted">Time</span><strong>{Math.floor(elapsed / 60)}m {elapsed % 60}s</strong></div>
            <div><span className="small muted">Weak fixes</span><strong>{weak}</strong></div>
          </div>
        )}

        {recording && <p className="small muted" style={{ marginTop: '.7rem' }}>
          Recording… keep the page open and walk the route end to end.
        </p>}
        {message && <p className="small" role="status" style={{ marginTop: '.7rem' }}>{message}</p>}
        {lastTrace && <p className="small muted mono" style={{ marginTop: '.4rem' }}>trace {lastTrace.slice(0, 8)}</p>}
      </div>

      <div className="card tight">
        <h3>How routes get built</h3>
        <ol className="small muted" style={{ margin: 0, paddingLeft: '1.2rem' }}>
          <li>Walk the path with this page open — it records your GPS points.</li>
          <li>Press <strong>Stop and save</strong> to send the trace.</li>
          <li>An admin opens <strong>Routes</strong>, builds a version from the traces, and publishes it.</li>
          <li>Responder directions then follow the paths you walked.</li>
        </ol>
      </div>
    </div>
  );
}
