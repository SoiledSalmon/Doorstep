import { useEffect, useState, type FormEvent } from 'react';
import { createDoorstepClient } from '@doorstep/shared/api';
import { messageForError } from '@doorstep/shared/errors';
import type { components } from '@doorstep/shared/api-types';

type Schema = components['schemas'];
type EditorProps = { origin: string; token: string; zones: Schema['Zone'][]; reload: () => Promise<void> };

export function ZoneAdmin({ origin, token, zones, reload }: EditorProps) {
  const api = createDoorstepClient(origin);
  const headers = { Authorization: 'Bearer ' + token };
  const [zoneId, setZoneId] = useState('');
  const [points, setPoints] = useState<Schema['AccessPoint'][]>([]);
  const [revision, refreshPoints] = useState(0);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState('');
  const zone = zones.find(item => item.id === zoneId);
  const intent = () => ({ 'Idempotency-Key': crypto.randomUUID() });

  useEffect(() => {
    if (!zoneId) return;
    const controller = new AbortController();
    api.GET('/zones/{zoneId}/access-points', {
      headers, signal: controller.signal, params: { path: { zoneId } },
    }).then(({ data }) => {
      if (controller.signal.aborted) return;
      if (data) setPoints(data);
      else setStatus('Could not load the access points.');
    }).catch(() => {
      if (!controller.signal.aborted) setStatus('Could not load the access points.');
    });
    return () => controller.abort();
  }, [origin, token, zoneId, revision]);

  async function run(task: () => Promise<void>) {
    setBusy(true);
    setStatus('');
    try { await task(); }
    catch { setStatus('The server could not confirm the change. Reload before retrying.'); }
    finally { setBusy(false); }
  }

  function saveZone(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    let boundary: Schema['Polygon'];
    try {
      boundary = JSON.parse(String(values.get('boundary')));
      if (boundary?.type !== 'Polygon' || !Array.isArray(boundary.coordinates)) throw new Error();
    } catch { setStatus('Enter a GeoJSON Polygon geometry with longitude and latitude coordinates.'); return; }
    const name = String(values.get('name')).trim();
    void run(async () => {
      const result = zone ? await api.PATCH('/zones/{zoneId}', { headers, params: { path: { zoneId } }, body: { name, boundary } })
        : await api.POST('/zones', { headers, params: { header: intent() },
          body: { name, boundary, codePrefix: String(values.get('prefix')).trim().toUpperCase() } });
      if (!result.data) { setStatus(messageForError(result.error?.error?.code)); return; }
      await reload();
      setZoneId(result.data.id);
      setStatus('Zone saved.');
    });
  }

  function savePoint(event: FormEvent<HTMLFormElement>, point?: Schema['AccessPoint']) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = new FormData(form);
    const body: Schema['AccessPointInput'] = {
      label: String(values.get('label')).trim(),
      kind: values.get('kind') as Schema['AccessPointInput']['kind'],
      location: { type: 'Point', coordinates: [Number(values.get('longitude')), Number(values.get('latitude'))] },
    };
    void run(async () => {
      const result = point
        ? await api.PATCH('/access-points/{accessPointId}', { headers, params: { path: { accessPointId: point.id } }, body })
        : await api.POST('/zones/{zoneId}/access-points', { headers, params: { path: { zoneId }, header: intent() }, body });
      if (!result.data) { setStatus(messageForError(result.error?.error?.code)); return; }
      if (!point) form.reset();
      refreshPoints(value => value + 1);
      setStatus('Access point saved.');
    });
  }

  async function archive(accessPointId: string) {
    const { response } = await api.DELETE('/access-points/{accessPointId}', { headers, params: { path: { accessPointId } } });
    if (response.status !== 204) { setStatus('Could not archive the access point.'); return; }
    refreshPoints(value => value + 1);
    setStatus('Access point archived.');
  }

  function pointFields(point?: Schema['AccessPoint']) {
    return <form key={point ? JSON.stringify(point) : zoneId} onSubmit={event => savePoint(event, point)}>
      <label>Label<input name="label" required maxLength={60} defaultValue={point?.label} /></label>
      <label>Type<select name="kind" defaultValue={point?.kind ?? 'gate'}>
        <option value="gate">Gate</option><option value="drop_off">Drop-off</option><option value="other">Other</option>
      </select></label>
      <label>Longitude<input name="longitude" type="number" step="any" min="-180" max="180" required
        defaultValue={point?.location.coordinates[0]} /></label>
      <label>Latitude<input name="latitude" type="number" step="any" min="-90" max="90" required
        defaultValue={point?.location.coordinates[1]} /></label>
      <button disabled={busy}>{point ? 'Save access point' : 'Add access point'}</button>
      {point && <button type="button" disabled={busy} onClick={() => {
        if (window.confirm('Archive this access point for future routes?')) void run(() => archive(point.id));
      }}>Archive</button>}
    </form>;
  }

  return <details>
    <summary>Zones and access points</summary>
    <label>Zone<select value={zoneId} disabled={busy} onChange={event => {
      setZoneId(event.target.value);
      setPoints([]);
    }}>
      <option value="">New zone</option>
      {zones.map(item => <option key={item.id} value={item.id}>{item.name} · {item.codePrefix}</option>)}
    </select></label>
    <form key={zone ? JSON.stringify(zone) : 'new'} onSubmit={saveZone}>
      <label>Zone name<input name="name" required maxLength={80} defaultValue={zone?.name} /></label>
      {!zone && <label>Code prefix<input name="prefix" required minLength={2} maxLength={2}
        pattern="[0-9A-HJKMNP-TV-Za-hjkmnp-tv-z]{2}" /></label>}
      <label>Boundary (GeoJSON Polygon)<textarea name="boundary" required rows={4}
        defaultValue={zone ? JSON.stringify(zone.boundary) : ''} /></label>
      <button disabled={busy}>{zone ? 'Save zone' : 'Create zone'}</button>
    </form>
    {zone && <>
      <h3>Access points</h3>
      {points.filter(point => point.status === 'active').map(point => <details key={point.id}>
        <summary>{point.label}</summary>{pointFields(point)}
      </details>)}
      <details><summary>Add access point</summary>{pointFields()}</details>
    </>}
    {status && <p role="status">{status}</p>}
  </details>;
}