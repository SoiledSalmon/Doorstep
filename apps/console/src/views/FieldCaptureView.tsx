import { useEffect, useMemo, useState } from 'react';
import { createDoorstepClient } from '@doorstep/shared/api';
import type { components } from '@doorstep/shared/api-types';
import { MapCanvas } from './MapCanvas';
import { prepareEvidencePhoto, prepareEvidenceFromFile, type PreparedPhoto } from '../ResponderPage';
import { enqueue, newIdempotencyKey } from '../lib/outbox';
import { ensureDevice, newCapturePayload, newTaskPayload, type TaskPayload } from '../lib/fieldSync';
import { useOutbox } from '../lib/useOutbox';

type Zone = components['schemas']['Zone'];
type Structure = components['schemas']['Structure'];
type Task = components['schemas']['VerificationTask'];

const REASON: Partial<Record<Task['reason'], string>> = {
  dispatch_failure: 'Responder could not find the door',
  grievance: 'A resident reported a problem here',
  graph_problem: 'The walking path is wrong here',
  unroutable_entrance: 'This door cannot be reached on foot',
  reached_elsewhere: 'Responder arrived at a different place',
  photo_missing: 'This building has no photo',
  stale: 'Not checked in a while',
  imagery_change: 'Imagery shows a change here',
};

const MATERIALS = ['brick', 'concrete', 'tin_sheet', 'wood', 'mixed', 'mud'];
const COLOURS = ['red', 'blue', 'green', 'white', 'grey', 'cream', 'orange', 'brown'];

export function FieldCaptureView({ origin, token, accountId, onChanged }: {
  origin: string; token: string; accountId: string; onChanged: () => void;
}) {
  const api = useMemo(() => createDoorstepClient(origin), [origin]);
  const headers = { Authorization: 'Bearer ' + token };

  const [deviceId, setDeviceId] = useState<string>('');
  const [zones, setZones] = useState<Zone[]>([]);
  const [zoneId, setZoneId] = useState('');
  const [structures, setStructures] = useState<Structure[]>([]);
  const [taskList, setTaskList] = useState<Task[]>([]);
  const [pin, setPin] = useState<{ lon: number; lat: number }>();
  const [form, setForm] = useState({ landmarkName: '', material: 'brick', floors: '1', colour: 'red', units: '1' });
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [reload, setReload] = useState(0);
  const [prepared, setPrepared] = useState<PreparedPhoto>();
  const [photoBusy, setPhotoBusy] = useState(false);
  const [locating, setLocating] = useState(false);
  const [accuracy, setAccuracy] = useState<number>();
  const [manual, setManual] = useState({ lat: '', lon: '' });

  const { waiting, sending, flushNow } = useOutbox(origin, token, accountId, () => {
    setReload(value => value + 1);
    onChanged();
  });

  // Enrol a device once per account so the browser can act as a field device.
  useEffect(() => {
    let cancelled = false;
    ensureDevice(origin, token, accountId)
      .then(id => { if (!cancelled) setDeviceId(id); })
      .catch(() => { if (!cancelled) setMessage('Could not enrol this browser as a field device.'); });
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
    const { signal } = controller;
    api.GET('/structures', { headers, signal, params: { query: {
      zoneId, status: 'confirmed,pending_review,candidate' as never, limit: 200 } } })
      .then(({ data }) => { if (!signal.aborted && data) setStructures(data.data); })
      .catch(() => { if (!signal.aborted) setMessage('Could not load buildings.'); });
    api.GET('/tasks', { headers, signal, params: { query: { status: 'open,assigned' as never, limit: 50 } } })
      .then(({ data }) => { if (!signal.aborted) setTaskList(data?.data ?? []); })
      .catch(() => { if (!signal.aborted) setTaskList([]); });
    return () => controller.abort();
  }, [origin, token, zoneId, reload]);

  async function answerTask(task: Task, result: TaskPayload['result']) {
    setBusy(true);
    try {
      await enqueue({ kind: 'task', payload: newTaskPayload(task.id, result), idempotencyKey: newIdempotencyKey() });
      const outcome = await flushNow();
      if (outcome.sent > 0) {
        setTaskList(current => current.filter(item => item.id !== task.id));
        setMessage('Recorded. The dispatch desk will see it.');
      } else {
        setMessage('Saved on this phone. It will send as soon as the signal returns.');
      }
    } finally {
      setBusy(false);
    }
  }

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

  async function submit() {
    if (!pin) { setMessage('Tap the map to place the building first.'); return; }
    if (!form.landmarkName.trim()) { setMessage('Give the building a name.'); return; }

    const payload = newCapturePayload({
      zoneId,
      pin,
      name: form.landmarkName.trim(),
      material: form.material,
      colour: form.colour,
      floors: Math.max(0, Math.min(200, Number(form.floors) || 0)),
      units: Math.max(1, Math.min(20, Number(form.units) || 1)),
      photo: prepared,
    });

    setBusy(true);
    setMessage('');
    try {
      // The capture reaches this phone's storage before anything touches the network.
      await enqueue({ kind: 'capture', payload, idempotencyKey: newIdempotencyKey() });
      const result = await flushNow();
      const sent = result.sent > 0;
      setMessage(sent
        ? `Captured ${payload.name} — it is waiting for approval.`
        : 'Saved on this phone. It will send as soon as the signal returns.');
      setPin(undefined);
      setPrepared(undefined);
      setForm(current => ({ ...current, landmarkName: '' }));
      if (sent) { setReload(value => value + 1); onChanged(); }
    } finally {
      setBusy(false);
    }
  }

  const pending = structures.filter(s => s.status === 'pending_review' || s.status === 'candidate');
  const areaTasks = taskList.filter(task => task.zoneId === zoneId);

  return (
    <div className="stack">
      <div className="card">
        <div className="card-head">
          <h3>Mapping requests</h3>
          <span className="badge accent">{areaTasks.length}</span>
        </div>
        {areaTasks.length === 0
          ? <p className="muted small">No mapping requests for this area.</p>
          : <ul className="list">
              {areaTasks.map(task => {
                const structure = structures.find(s => s.id === task.target.id);
                return (
                  <li key={task.id}>
                    <div className="title">{REASON[task.reason] ?? task.reason.replaceAll('_', ' ')}</div>
                    <div className="meta">
                      {structure ? structure.landmarkName || structure.code : task.target.type.replaceAll('_', ' ')}
                    </div>
                    <div className="actions">
                      <button type="button" className="ghost sm" disabled={busy}
                        onClick={() => void answerTask(task, 'verified_unchanged')}>It's fine as mapped</button>
                      <button type="button" className="ghost sm" disabled={busy}
                        onClick={() => void answerTask(task, 'corrected')}>I corrected it</button>
                      <button type="button" className="ghost sm" disabled={busy}
                        onClick={() => void answerTask(task, 'not_found')}>Not there any more</button>
                    </div>
                  </li>
                );
              })}
            </ul>}
      </div>

      <div className="card tight">
        <div className="row" style={{ justifyContent: 'space-between' }}>
          <div>
            <h2 style={{ marginBottom: '.2rem' }}>Field capture</h2>
            <p className="muted small" style={{ margin: 0 }}>
              Tap the map to place a building, describe it, and send it to the registry.
              It arrives as <strong>awaiting approval</strong> for the dispatcher.
            </p>
          </div>
          <span className={`badge ${waiting > 0 ? 'pending' : 'confirmed'}`}>
            {waiting > 0 ? `${waiting} waiting to send` : deviceId ? 'Ready to capture' : 'Setting up…'}
          </span>
          {waiting > 0 && (
            <button type="button" className="ghost sm" disabled={sending} onClick={() => void flushNow()}>
              {sending ? 'Sending…' : 'Send now'}
            </button>
          )}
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
