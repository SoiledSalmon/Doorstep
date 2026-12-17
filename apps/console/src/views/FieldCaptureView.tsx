import { useEffect, useMemo, useState } from 'react';
import { createDoorstepClient } from '@doorstep/shared/api';
import type { components } from '@doorstep/shared/api-types';
import { MapCanvas } from './MapCanvas';
import { send } from '../lib/rest';
import { prepareEvidencePhoto, prepareEvidenceFromFile, type PreparedPhoto } from '../ResponderPage';

type Zone = components['schemas']['Zone'];
type Structure = components['schemas']['Structure'];

const MATERIALS = ['brick', 'concrete', 'tin_sheet', 'wood', 'mixed', 'mud'];
const COLOURS = ['red', 'blue', 'green', 'white', 'grey', 'cream', 'orange', 'brown'];

type OpResult = { clientOpId: string; seq: number; status: string; error?: { code?: string } };

function stored(key: string): string | null {
  try { return localStorage.getItem(key); } catch { return null; }
}
function store(key: string, value: string) {
  try { localStorage.setItem(key, value); } catch { /* private mode: sequence resets, server defers */ }
}

export function FieldCaptureView({ origin, token, accountId, onChanged }: {
  origin: string; token: string; accountId: string; onChanged: () => void;
}) {
  const api = useMemo(() => createDoorstepClient(origin), [origin]);
  const headers = { Authorization: 'Bearer ' + token };
  const deviceKey = `doorstep.device.${accountId}`;
  const seqKey = `doorstep.seq.${accountId}`;

  const [deviceId, setDeviceId] = useState<string>(() => stored(deviceKey) ?? '');
  const [nextSeq, setNextSeq] = useState<number>(() => Number(stored(seqKey) ?? 0) + 1);
  const [zones, setZones] = useState<Zone[]>([]);
  const [zoneId, setZoneId] = useState('');
  const [structures, setStructures] = useState<Structure[]>([]);
  const [pin, setPin] = useState<{ lon: number; lat: number }>();
  const [form, setForm] = useState({ landmarkName: '', material: 'brick', floors: '1', colour: 'red', units: '1' });
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [results, setResults] = useState<OpResult[]>([]);
  const [reload, setReload] = useState(0);
  const [prepared, setPrepared] = useState<PreparedPhoto>();
  const [photoBusy, setPhotoBusy] = useState(false);
  const [locating, setLocating] = useState(false);
  const [accuracy, setAccuracy] = useState<number>();
  const [manual, setManual] = useState({ lat: '', lon: '' });

  // Enrol a device once per account, then read the server's last applied sequence.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      let id = stored(deviceKey);
      if (!id) {
        const created = await send<{ id: string }>(origin, token, 'POST', '/devices',
          { deviceId: crypto.randomUUID(), label: 'Web field capture' });
        if (created.ok && created.data?.id) { id = created.data.id; store(deviceKey, id); }
      }
      if (cancelled || !id) return;
      setDeviceId(id);
      const status = await send<{ lastAppliedSeq: number }>(origin, token, 'POST', '/sync/status',
        { pendingOps: 0, pendingPhotos: 0, pendingConsents: 0, reportedAt: new Date().toISOString() },
        { 'X-Device-Id': id });
      if (cancelled) return;
      if (status.ok && typeof status.data?.lastAppliedSeq === 'number') {
        const next = status.data.lastAppliedSeq + 1;
        setNextSeq(next);
        store(seqKey, String(next - 1));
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

  useEffect(() => {
    if (!zoneId) return;
    const controller = new AbortController();
    api.GET('/structures', { headers, signal: controller.signal, params: { query: {
      zoneId, status: 'confirmed,pending_review,candidate' as never, limit: 200 } } })
      .then(({ data }) => { if (!controller.signal.aborted && data) setStructures(data.data); })
      .catch(() => { if (!controller.signal.aborted) setMessage('Could not load buildings.'); });
    return () => controller.abort();
  }, [origin, token, zoneId, reload]);

  function set<K extends keyof typeof form>(key: K, value: string) {
    setForm(current => ({ ...current, [key]: value }));
  }

  function fix(highAccuracy: boolean, timeout: number) {
    return new Promise<GeolocationPosition>((resolve, reject) => {
      navigator.geolocation.getCurrentPosition(resolve, reject,
        { enableHighAccuracy: highAccuracy, timeout, maximumAge: 60000 });
    });
  }

  function placePoint(lat: number, lon: number, metres?: number) {
    setPin({ lat: Number(lat.toFixed(6)), lon: Number(lon.toFixed(6)) });
    setAccuracy(metres);
    setManual({ lat: lat.toFixed(6), lon: lon.toFixed(6) });
  }

  async function useMyLocation() {
    if (!('geolocation' in navigator)) {
      setMessage('This browser cannot read a location. Type coordinates below, or tap the map.');
      return;
    }
    if (!window.isSecureContext) {
      setMessage('Location needs a secure page (https://). Type coordinates below, or tap the map.');
      return;
    }
    setLocating(true);
    setMessage('');
    try {
      let position: GeolocationPosition;
      try {
        position = await fix(true, 12000);
      } catch {
        // Wi-Fi positioning often fails with high accuracy requested; try a coarse fix.
        position = await fix(false, 20000);
      }
      placePoint(position.coords.latitude, position.coords.longitude, Math.round(position.coords.accuracy));
    } catch (error) {
      const code = (error as GeolocationPositionError | undefined)?.code;
      setMessage(code === 1
        ? 'Location permission was denied. Allow it for this site, type coordinates below, or tap the map.'
        : 'No location fix from this device. Type coordinates below, or tap the map.');
    } finally {
      setLocating(false);
    }
  }

  function applyManual() {
    const lat = Number(manual.lat);
    const lon = Number(manual.lon);
    if (!manual.lat.trim() || !manual.lon.trim() || !Number.isFinite(lat) || !Number.isFinite(lon)
        || Math.abs(lat) > 90 || Math.abs(lon) > 180) {
      setMessage('Enter a latitude between -90 and 90 and a longitude between -180 and 180.');
      return;
    }
    placePoint(lat, lon);
    setMessage('');
  }

  async function takePhoto(file: File | undefined) {
    if (!file) { setPrepared(undefined); return; }
    setPhotoBusy(true);
    setMessage('');
    try {
      setPrepared(await prepareEvidencePhoto(file));
    } catch {
      // Fall back to the camera's own bytes before giving up on the photo.
      const fallback = await prepareEvidenceFromFile(file);
      setPrepared(fallback);
      setMessage(fallback ? '' : 'Could not read that photo. Try the camera button, or send the capture without one.');
    } finally {
      setPhotoBusy(false);
    }
  }

  async function uploadPhoto(structureId: string): Promise<boolean> {
    if (!prepared || !deviceId) return true;
    const attach = await send<{ id: string }>(origin, token, 'POST', '/photos/attach', {
      id: prepared.declaration.photoId,
      structureId,
      sha256: prepared.declaration.sha256,
      sizeBytes: prepared.declaration.sizeBytes,
      contentType: prepared.mime,
    }, { 'X-Device-Id': deviceId });
    if (!attach.ok || !attach.data?.id) return false;

    const bytes = Uint8Array.from(atob(prepared.jpg), character => character.charCodeAt(0));
    const body = new FormData();
    body.append('file', new Blob([bytes], { type: prepared.mime }), 'capture.' + (prepared.mime.split('/')[1] || 'jpg'));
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

  async function submit() {
    if (!pin) { setMessage('Tap the map to place the building first.'); return; }
    if (!deviceId) { setMessage('This browser is not enrolled yet. Reload and try again.'); return; }
    if (!form.landmarkName.trim()) { setMessage('Give the building a name.'); return; }

    const units = Math.max(1, Math.min(20, Number(form.units) || 1));
    const floors = Math.max(0, Math.min(200, Number(form.floors) || 0));
    const structureId = crypto.randomUUID();
    const entranceId = crypto.randomUUID();
    const halfLon = 0.00008;
    const halfLat = 0.00007;
    const capturedAt = new Date().toISOString();

    const operations = [
      {
        clientOpId: crypto.randomUUID(), seq: nextSeq, opType: 'structure.create', capturedAt,
        payload: {
          id: structureId, zoneId,
          footprint: { type: 'Polygon', coordinates: [[
            [pin.lon - halfLon, pin.lat - halfLat], [pin.lon + halfLon, pin.lat - halfLat],
            [pin.lon + halfLon, pin.lat + halfLat], [pin.lon - halfLon, pin.lat + halfLat],
            [pin.lon - halfLon, pin.lat - halfLat],
          ]] },
          centroid: { type: 'Point', coordinates: [pin.lon, pin.lat] },
          material: form.material, colour: form.colour, floors,
          landmarkName: form.landmarkName.trim(),
        },
      },
      {
        clientOpId: crypto.randomUUID(), seq: nextSeq + 1, opType: 'entrance.create', capturedAt,
        payload: {
          id: entranceId, structureId, label: 'Main entrance', isPrimary: true,
          location: { type: 'Point', coordinates: [pin.lon, pin.lat - halfLat] },
        },
      },
      ...Array.from({ length: units }, (_, index) => ({
        clientOpId: crypto.randomUUID(), seq: nextSeq + 2 + index, opType: 'unit.create', capturedAt,
        payload: {
          id: crypto.randomUUID(), structureId, number: index + 1,
          label: `Unit ${index + 1}`, entranceId: index === 0 ? entranceId : undefined,
        },
      })),
    ];

    setBusy(true); setMessage(''); setResults([]);
    try {
      const response = await send<{ results: OpResult[] }>(origin, token, 'POST', '/sync/push',
        { operations }, { 'X-Device-Id': deviceId });
      if (!response.ok) {
        setMessage(response.errorCode === 'ZONE_NOT_ASSIGNED'
          ? 'This account is not assigned to that zone.'
          : 'The capture was refused. Check the details and try again.');
        return;
      }
      const rows = response.data?.results ?? [];
      setResults(rows);
      const applied = rows.filter(row => row.status === 'applied' || row.status === 'duplicate').length;
      const deferred = rows.some(row => row.status === 'deferred');
      setNextSeq(nextSeq + operations.length);
      store(seqKey, String(nextSeq + operations.length - 1));

      if (deferred) {
        setMessage('Some operations were deferred. Reload to resynchronise the sequence.');
      } else if (applied === operations.length) {
        const photoOk = await uploadPhoto(structureId);
        setMessage(photoOk
          ? `Captured ${form.landmarkName.trim()} — it is waiting for approval.`
          : `Captured ${form.landmarkName.trim()}, but the photo did not upload. It is still waiting for approval.`);
        setPin(undefined);
        setPrepared(undefined);
        setForm(current => ({ ...current, landmarkName: '' }));
        setReload(value => value + 1);
        onChanged();
      } else {
        setMessage('Part of the capture was rejected. See the operation results below.');
      }
    } catch {
      setMessage('The server could not be reached.');
    } finally {
      setBusy(false);
    }
  }

  const pending = structures.filter(s => s.status === 'pending_review' || s.status === 'candidate');

  return (
    <div className="stack">
      <div className="card tight">
        <div className="row" style={{ justifyContent: 'space-between' }}>
          <div>
            <h2 style={{ marginBottom: '.2rem' }}>Field capture</h2>
            <p className="muted small" style={{ margin: 0 }}>
              Tap the map to place a building, describe it, and send it to the registry.
              It arrives as <strong>awaiting approval</strong> for the dispatcher.
            </p>
          </div>
          <span className={`badge ${deviceId ? 'confirmed' : 'pending'}`}>
            {deviceId ? 'Ready to capture' : 'Setting up…'}
          </span>
        </div>
      </div>

      <div className="map-shell">
        <div className="map-frame">
          <MapCanvas zones={zones.filter(z => z.id === zoneId)} structures={structures}
            accessPoints={[]} edges={[]} selectedId={undefined}
            onSelect={() => { /* selecting is a no-op while capturing */ }}
            filter="all" onPick={(lon, lat) => placePoint(lat, lon)} pin={pin} />
        </div>

        <aside className="panel">
          <div className="card">
            <h3>New building</h3>
            <p className="small muted">
              {pin
                ? <>Placed at <span className="mono">{pin.lat.toFixed(5)}, {pin.lon.toFixed(5)}</span>{accuracy ? ` · ±${accuracy} m` : ''}</>
                : 'Tap the map, use your location, or type coordinates.'}
            </p>
            <div className="actions" style={{ marginBottom: '.9rem' }}>
              <button type="button" className="ghost" disabled={locating} onClick={useMyLocation}>
                {locating ? 'Finding you…' : 'Use my location'}
              </button>
            </div>
            <details className="disclosure">
              <summary className="small muted">Type coordinates instead</summary>
              <div className="row" style={{ marginTop: '.6rem' }}>
                <label style={{ flex: '1 1 6.5rem' }}>Latitude
                  <input inputMode="decimal" value={manual.lat} placeholder="12.97460"
                    onChange={event => setManual(current => ({ ...current, lat: event.target.value }))} />
                </label>
                <label style={{ flex: '1 1 6.5rem' }}>Longitude
                  <input inputMode="decimal" value={manual.lon} placeholder="77.58790"
                    onChange={event => setManual(current => ({ ...current, lon: event.target.value }))} />
                </label>
                <button type="button" className="ghost" disabled={!manual.lat || !manual.lon} onClick={applyManual}>
                  Place point
                </button>
              </div>
            </details>
            <form onSubmit={event => { event.preventDefault(); void submit(); }}>
              <label>Name
                <input value={form.landmarkName} maxLength={120} required
                  onChange={event => set('landmarkName', event.target.value)}
                  placeholder="e.g. Corner shop" />
              </label>
              <div className="row">
                <label style={{ flex: '1 1 9rem' }}>Material
                  <select value={form.material} onChange={event => set('material', event.target.value)}>
                    {MATERIALS.map(m => <option key={m} value={m}>{m.replaceAll('_', ' ')}</option>)}
                  </select>
                </label>
                <label style={{ flex: '0 1 6rem' }}>Floors
                  <input type="number" min={0} max={200} value={form.floors}
                    onChange={event => set('floors', event.target.value)} />
                </label>
              </div>
              <div className="row">
                <label style={{ flex: '1 1 9rem' }}>Colour
                  <select value={form.colour} onChange={event => set('colour', event.target.value)}>
                    {COLOURS.map(c => <option key={c} value={c}>{c}</option>)}
                  </select>
                </label>
                <label style={{ flex: '0 1 6rem' }}>Units
                  <input type="number" min={1} max={20} value={form.units}
                    onChange={event => set('units', event.target.value)} />
                </label>
              </div>
              <label>Photo of the door
                <input type="file" accept="image/*" capture="environment"
                  onChange={event => void takePhoto(event.target.files?.[0])} />
              </label>
              {photoBusy && <p className="small muted">Preparing photo…</p>}
              {prepared && (
                <div className="stack" style={{ gap: '.4rem' }}>
                  <img className="door-photo" alt="Captured door"
                    src={'data:' + prepared.mime + ';base64,' + prepared.jpg} />
                  <button type="button" className="ghost sm" onClick={() => setPrepared(undefined)}>
                    Remove photo
                  </button>
                </div>
              )}
              <div className="actions">
                <button disabled={busy || !pin}>{busy ? 'Sending…' : 'Send capture'}</button>
                {pin && <button type="button" className="ghost" disabled={busy}
                  onClick={() => setPin(undefined)}>Clear point</button>}
              </div>
            </form>
            {message && <p className="notice" role="status" style={{ marginTop: '.8rem' }}>{message}</p>}
            {results.some(row => row.status !== 'applied' && row.status !== 'duplicate') && (
              <ul className="list" style={{ marginTop: '.8rem' }}>
                {results.filter(row => row.status !== 'applied' && row.status !== 'duplicate').map(row => (
                  <li key={row.clientOpId}>
                    <div className="unit-row">
                      <span className="small">Could not save</span>
                      <span className="badge retired">{row.error?.code ?? row.status}</span>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="card tight">
            <h4>Waiting for approval</h4>
            {pending.length === 0
              ? <p className="muted small">Nothing pending in this area.</p>
              : <ul className="list">
                  {pending.slice(0, 8).map(s => (
                    <li key={s.id}>
                      <div className="unit-row">
                        <span>{s.landmarkName || s.code || 'Unnamed'}</span>
                        <span className="badge pending">{s.status === 'candidate' ? 'suggestion' : 'pending'}</span>
                      </div>
                    </li>
                  ))}
                </ul>}
          </div>

          <div className="card tight">
            <h4>Area</h4>
            <div className="actions">
              {zones.map(zone => (
                <button key={zone.id} className="sm" aria-pressed={zone.id === zoneId}
                  onClick={() => { setZoneId(zone.id); setPin(undefined); }}>{zone.name}</button>
              ))}
            </div>
          </div>
        </aside>
      </div>
    </div>
  );
}
