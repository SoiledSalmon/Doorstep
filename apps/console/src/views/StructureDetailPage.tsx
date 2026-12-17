import { useEffect, useMemo, useState } from 'react';
import { createDoorstepClient } from '@doorstep/shared/api';
import { messageForError } from '@doorstep/shared/errors';
import type { components } from '@doorstep/shared/api-types';
import { send } from '../lib/rest';

type StructureDetail = components['schemas']['StructureDetail'];
type Task = components['schemas']['VerificationTask'];

const STATUS_LABEL: Record<string, string> = {
  confirmed: 'On the map',
  pending_review: 'Awaiting approval',
  candidate: 'Suggestion',
  retired: 'Retired',
};

const MATERIALS = ['brick', 'concrete', 'tin_sheet', 'wood', 'mixed', 'mud'];

type Form = {
  landmarkName: string;
  material: string;
  floors: string;
  colour: string;
  lon: string;
  lat: string;
};

export function StructureDetailPage({ origin, token, structureId, onBack, onChanged }: {
  origin: string; token: string; structureId: string;
  onBack: () => void; onChanged: () => void;
}) {
  const api = useMemo(() => createDoorstepClient(origin), [origin]);
  const headers = { Authorization: 'Bearer ' + token };

  const [detail, setDetail] = useState<StructureDetail>();
  const [tasks, setTasks] = useState<Task[]>([]);
  const [form, setForm] = useState<Form>();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [reload, setReload] = useState(0);
  const [photos, setPhotos] = useState<string[]>([]);

  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    api.GET('/structures/{structureId}', { headers, signal, params: { path: { structureId } } })
      .then(({ data }) => {
        if (signal.aborted || !data) return;
        setDetail(data);
        setForm({
          landmarkName: data.landmarkName ?? '',
          material: data.material ?? '',
          floors: String(data.floors ?? ''),
          colour: data.colour ?? '',
          lon: String(data.centroid.coordinates[0]),
          lat: String(data.centroid.coordinates[1]),
        });
      })
      .catch(() => { if (!signal.aborted) setMessage('Could not load this building.'); });

    api.GET('/tasks', { headers, signal, params: { query: { status: 'open,assigned' as never, limit: 200 } } })
      .then(({ data }) => {
        if (signal.aborted || !data) return;
        setTasks(data.data.filter(task => task.target.id === structureId));
      })
      .catch(() => { /* tasks are contextual, not essential */ });

    return () => controller.abort();
  }, [origin, token, structureId, reload]);

  // Photos are behind auth, so fetch them as blobs and hand the browser object URLs.
  const photoKey = detail?.photoIds?.join(',') ?? '';
  useEffect(() => {
    if (!detail?.photoIds?.length) { setPhotos([]); return; }
    let cancelled = false;
    const urls: string[] = [];
    Promise.all(detail.photoIds.map(async id => {
      try {
        const response = await fetch(
          origin.replace(/\/+$/, '') + `/api/v1/photos/${id}?variant=thumbnail`,
          { headers: { Authorization: 'Bearer ' + token } },
        );
        if (!response.ok) return null;
        const blob = await response.blob();
        const url = URL.createObjectURL(blob);
        urls.push(url);
        return url;
      } catch {
        return null;
      }
    })).then(list => {
      if (!cancelled) setPhotos(list.filter((url): url is string => Boolean(url)));
    });
    return () => {
      cancelled = true;
      urls.forEach(url => URL.revokeObjectURL(url));
    };
  }, [origin, token, photoKey]);

  const dirty = useMemo(() => {
    if (!detail || !form) return false;
    return form.landmarkName !== (detail.landmarkName ?? '')
      || form.material !== (detail.material ?? '')
      || form.floors !== String(detail.floors ?? '')
      || form.colour !== (detail.colour ?? '')
      || form.lon !== String(detail.centroid.coordinates[0])
      || form.lat !== String(detail.centroid.coordinates[1]);
  }, [detail, form]);

  function set<K extends keyof Form>(key: K, value: string) {
    setForm(current => current ? { ...current, [key]: value } : current);
  }

  async function save() {
    if (!detail || !form) return;
    const body: Record<string, unknown> = {};
    if (form.landmarkName !== (detail.landmarkName ?? '')) body.landmarkName = form.landmarkName.trim() || null;
    if (form.material !== (detail.material ?? '')) body.material = form.material;
    if (form.floors !== String(detail.floors ?? '')) body.floors = Number(form.floors);
    if (form.colour !== (detail.colour ?? '')) body.colour = form.colour;
    const lon = Number(form.lon);
    const lat = Number(form.lat);
    if (!Number.isFinite(lon) || !Number.isFinite(lat)) {
      setMessage('Latitude and longitude must be numbers.');
      return;
    }
    if (form.lon !== String(detail.centroid.coordinates[0]) || form.lat !== String(detail.centroid.coordinates[1])) {
      body.centroid = { type: 'Point', coordinates: [lon, lat] };
    }
    if (!Object.keys(body).length) { setMessage('Nothing to save.'); return; }

    setBusy(true);
    setMessage('');
    try {
      const result = await send(origin, token, 'PATCH', `/structures/${structureId}`, body);
      if (result.ok) {
        setMessage('Saved. The registry now shows the corrected details.');
        setReload(value => value + 1);
        onChanged();
      } else {
        setMessage(result.errorCode ? messageForError(result.errorCode) : 'That change was refused.');
      }
    } catch {
      setMessage('The server could not be reached.');
    } finally {
      setBusy(false);
    }
  }

  async function decide(action: 'approve' | 'decline' | 'retire') {
    if (!detail) return;
    if (action === 'decline' && !window.confirm('Decline this capture? It leaves the map and the approval queue.')) return;
    if (action === 'retire' && !window.confirm('Retire this building? Past routes keep a reference to it.')) return;
    setBusy(true);
    setMessage('');
    try {
      const result = action === 'approve'
        ? await send(origin, token, 'POST', '/review/approvals',
            { items: [{ structureId: detail.id, version: detail.version }] })
        : action === 'decline'
          ? await send(origin, token, 'POST', `/structures/${detail.id}/decline`, { note: 'Declined in operations console.' })
          : await send(origin, token, 'POST', `/structures/${detail.id}/retirement`,
              { reason: 'demolished', note: 'Retired in operations console.' });

      if (result.ok) {
        const approved = result.data as { results?: { status?: string; code?: string }[] } | null;
        if (action === 'approve') setMessage(`Added to the map${approved?.results?.[0]?.code ? ` · ${approved.results[0].code}` : ''}.`);
        else setMessage(action === 'decline' ? 'Capture declined.' : 'Building retired.');
        setReload(value => value + 1);
        onChanged();
      } else {
        setMessage(result.errorCode ? messageForError(result.errorCode) : 'That action was refused.');
      }
    } catch {
      setMessage('The server could not be reached.');
    } finally {
      setBusy(false);
    }
  }

  if (!detail || !form) {
    return <div className="stack">
      <button className="ghost sm" onClick={onBack}>← Back</button>
      <p className="muted">{message || 'Loading building…'}</p>
    </div>;
  }

  const status = detail.status;

  return (
    <div className="stack">
      <div className="row" style={{ justifyContent: 'space-between' }}>
        <button className="ghost sm" onClick={onBack}>← Back</button>
        <span className={`badge ${status === 'confirmed' ? 'confirmed' : status === 'pending_review' ? 'pending' : status === 'candidate' ? 'candidate' : 'retired'}`}>
          {STATUS_LABEL[status]}
        </span>
      </div>

      <div className="card">
        <div className="card-head">
          <div>
            <h2 style={{ marginBottom: '.2rem' }}>{detail.landmarkName || detail.code || 'Unnamed building'}</h2>
            <p className="muted small" style={{ margin: 0 }}>
              <span className="mono">{detail.code ?? 'no code yet'}</span>
              {' · '}version {detail.version}
              {' · '}{detail.lastVerified ? `last checked ${new Date(detail.lastVerified).toLocaleDateString()}` : 'never checked'}
            </p>
          </div>
        </div>

        <div className="actions">
          {status === 'pending_review' || status === 'candidate' ? <>
            <button disabled={busy} onClick={() => void decide('approve')}>Approve &amp; add to map</button>
            <button className="danger" disabled={busy} onClick={() => void decide('decline')}>Decline capture</button>
          </> : null}
          {status === 'confirmed' && <button className="danger" disabled={busy} onClick={() => void decide('retire')}>Retire building</button>}
        </div>

        {message && <p className="notice" role="status" style={{ marginTop: '.9rem' }}>{message}</p>}
      </div>

      <div className="split">
        <div className="card">
          <h3>Correct the details</h3>
          <p className="muted small">
            Use this when a response team could not find the door, or the mapper recorded the wrong spot.
            Coordinates are the building centre.
          </p>
          <form onSubmit={event => { event.preventDefault(); void save(); }}>
            <label>Name
              <input value={form.landmarkName} maxLength={120}
                onChange={event => set('landmarkName', event.target.value)} placeholder="e.g. Row house block" />
            </label>
            <div className="row">
              <label style={{ flex: '1 1 10rem' }}>Material
                <input list="materials" value={form.material}
                  onChange={event => set('material', event.target.value)} />
                <datalist id="materials">
                  {MATERIALS.map(m => <option key={m} value={m} />)}
                </datalist>
              </label>
              <label style={{ flex: '0 1 7rem' }}>Floors
                <input type="number" min={0} max={200} value={form.floors}
                  onChange={event => set('floors', event.target.value)} />
              </label>
              <label style={{ flex: '1 1 8rem' }}>Colour
                <input value={form.colour} maxLength={40}
                  onChange={event => set('colour', event.target.value)} />
              </label>
            </div>
            <div className="row">
              <label style={{ flex: '1 1 10rem' }}>Longitude
                <input type="number" step="0.000001" value={form.lon}
                  onChange={event => set('lon', event.target.value)} />
              </label>
              <label style={{ flex: '1 1 10rem' }}>Latitude
                <input type="number" step="0.000001" value={form.lat}
                  onChange={event => set('lat', event.target.value)} />
              </label>
            </div>
            <div className="actions">
              <button disabled={busy || !dirty}>{busy ? 'Saving…' : 'Save changes'}</button>
              {dirty && <span className="small muted">Unsaved changes</span>}
            </div>
          </form>
        </div>

        <div className="stack">
          {photos.length > 0 && (
            <div className="card">
              <h3>Photos</h3>
              <div className="stack" style={{ gap: '.6rem' }}>
                {photos.map(url => (
                  <img key={url} className="door-photo" src={url} alt="Captured view of the building" />
                ))}
              </div>
            </div>
          )}

          <div className="card">
            <h3>Doors</h3>
            {detail.entrances.length === 0
              ? <p className="muted small">No entrances recorded.</p>
              : <ul className="list">
                  {detail.entrances.map(entrance => (
                    <li key={entrance.id}>
                      <div className="unit-row">
                        <div>
                          <div className="title">{entrance.label}{entrance.isPrimary ? ' · main door' : ''}</div>
                          <div className="meta mono">
                            {entrance.location.coordinates[1].toFixed(5)}, {entrance.location.coordinates[0].toFixed(5)}
                          </div>
                        </div>
                        <span className={`badge ${entrance.routable ? 'confirmed' : 'pending'}`}>
                          {entrance.routable ? 'reachable' : 'no path'}
                        </span>
                      </div>
                    </li>
                  ))}
                </ul>}
          </div>

          <div className="card">
            <h3>Units</h3>
            {detail.units.length === 0
              ? <p className="muted small">No units recorded.</p>
              : <ul className="list">
                  {detail.units.map(unit => (
                    <li key={unit.id}>
                      <div className="unit-row">
                        <div>
                          <div className="title">Unit {unit.number}{unit.label ? ` · ${unit.label}` : ''}</div>
                          <div className="meta">{unit.status}</div>
                        </div>
                      </div>
                    </li>
                  ))}
                </ul>}
          </div>
        </div>
      </div>

      <div className="card">
        <h3>Why this is flagged</h3>
        {tasks.length === 0
          ? <p className="muted small">No open remapping task for this building.</p>
          : <ul className="list">
              {tasks.map(task => (
                <li key={task.id}>
                  <div className="task-row">
                    <div>
                      <div className="title">{task.reason.replaceAll('_', ' ')}</div>
                      <div className="meta">
                        {task.evidence.length} piece{task.evidence.length === 1 ? '' : 's'} of evidence · {task.status}
                      </div>
                    </div>
                    <span className={`prio p${task.priority}`}>P{task.priority}</span>
                  </div>
                </li>
              ))}
            </ul>}
      </div>
    </div>
  );
}
