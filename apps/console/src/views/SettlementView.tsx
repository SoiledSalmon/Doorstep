import { useEffect, useMemo, useState } from 'react';
import { createDoorstepClient } from '@doorstep/shared/api';
import { messageForError } from '@doorstep/shared/errors';
import type { components } from '@doorstep/shared/api-types';
import { MapCanvas, type MapFilter } from './MapCanvas';
import { send } from '../lib/rest';

type Zone = components['schemas']['Zone'];
type Structure = components['schemas']['Structure'];
type StructureDetail = components['schemas']['StructureDetail'];
type AccessPoint = components['schemas']['AccessPoint'];
type EdgeFeature = components['schemas']['GraphEdgeCollection']['features'][number];
const CAMPUS_NAME = 'RVCE campus';

const FILTERS: { id: MapFilter; label: string }[] = [
  { id: 'all', label: 'All buildings' },
  { id: 'confirmed', label: 'On the map' },
  { id: 'pending_review', label: 'Awaiting approval' },
  { id: 'candidate', label: 'Suggestions' },
];

const STATUS_LABEL: Record<string, string> = {
  confirmed: 'On the map',
  pending_review: 'Awaiting approval',
  candidate: 'Suggestion',
  retired: 'Retired',
};

export function SettlementView({ origin, token, onChanged, onOpenStructure }: {
  origin: string; token: string; onChanged: () => void; onOpenStructure: (id: string) => void;
}) {
  const api = useMemo(() => createDoorstepClient(origin), [origin]);
  const headers = { Authorization: 'Bearer ' + token };

  const [zones, setZones] = useState<Zone[]>([]);
  const [zoneId, setZoneId] = useState('');
  const [structures, setStructures] = useState<Structure[]>([]);
  const [accessPoints, setAccessPoints] = useState<AccessPoint[]>([]);
  const [edges, setEdges] = useState<EdgeFeature[]>([]);
  const [filter, setFilter] = useState<MapFilter>('all');
  const [selected, setSelected] = useState<Structure>();
  const [detail, setDetail] = useState<StructureDetail>();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [reload, setReload] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    api.GET('/zones', { headers, signal }).then(async ({ data }) => {
      if (signal.aborted || !data?.length) return;
      const campus = data.find(zone => zone.name === CAMPUS_NAME);
      const published = campus ? [] : await Promise.all(data.map(zone =>
        api.GET('/graph/status', { headers, signal, params: { query: { zoneId: zone.id } } })
          .then(result => result.data?.published ? zone.id : null)
          .catch(() => null)));
      if (signal.aborted) return;
      const preferred = campus?.id ?? published.find(Boolean) ?? data[0].id;
      setZones(data);
      setZoneId(previous => data.some(z => z.id === previous) ? previous : preferred);
    }).catch(() => { if (!signal.aborted) setMessage('Could not load zones.'); });
    return () => controller.abort();
  }, [origin, token]);

  useEffect(() => {
    if (!zoneId) return;
    const controller = new AbortController();
    const signal = controller.signal;

    api.GET('/structures', {
      headers, signal,
      params: { query: { zoneId, status: 'confirmed,pending_review,candidate,retired' as never, limit: 200 } },
    }).then(({ data }) => { if (!signal.aborted && data) setStructures(data.data); })
      .catch(() => { if (!signal.aborted) setMessage('Could not load buildings.'); });

    api.GET('/zones/{zoneId}/access-points', { headers, signal, params: { path: { zoneId } } })
      .then(({ data }) => { if (!signal.aborted && data) setAccessPoints(data.filter(a => a.status === 'active')); })
      .catch(() => { /* gates are optional for the map */ });

    api.GET('/graph/status', { headers, signal, params: { query: { zoneId } } })
      .then(async ({ data }) => {
        if (signal.aborted || !data?.published) { setEdges([]); return; }
        const result = await api.GET('/graph/versions/{versionId}/edges', {
          headers, signal, params: { path: { versionId: data.published.id } },
        });
        if (!signal.aborted && result.data) setEdges(result.data.features);
      })
      .catch(() => { if (!signal.aborted) setEdges([]); });

    return () => controller.abort();
  }, [origin, token, zoneId, reload]);

  useEffect(() => {
    if (!selected) { setDetail(undefined); return; }
    const controller = new AbortController();
    api.GET('/structures/{structureId}', { headers, signal: controller.signal, params: { path: { structureId: selected.id } } })
      .then(({ data }) => { if (!controller.signal.aborted && data) setDetail(data); })
      .catch(() => { /* panel degrades to the summary we already have */ });
    return () => controller.abort();
  }, [origin, token, selected?.id]);

  // On a phone the detail panel sits below the map, so bring it into view.
  useEffect(() => {
    if (!selected) return;
    if (window.innerWidth > 1024) return;
    document.getElementById('structure-panel')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }, [selected?.id]);

  async function run(work: () => Promise<void>) {
    setBusy(true); setMessage('');
    try { await work(); setReload(v => v + 1); onChanged(); }
    catch { setMessage('The server could not confirm that change. Try again.'); }
    finally { setBusy(false); }
  }

  function approve(structure: Structure) {
    void run(async () => {
      const { data, error } = await api.POST('/review/approvals', {
        headers, params: { header: { 'Idempotency-Key': crypto.randomUUID() } },
        body: { items: [{ structureId: structure.id, version: structure.version }] },
      });
      const result = (data?.results?.[0] ?? undefined) as
        { status?: string; code?: string; error?: { error?: { code?: string } } } | undefined;
      if (result?.status === 'issued') setMessage(`Added to the map · ${result.code}`);
      else if (result?.error?.error?.code) setMessage(messageForError(result.error.error.code));
      else setMessage('That building could not be approved. It may need a duplicate decision first.');
      setSelected(undefined);
    });
  }

  function decline(structure: Structure) {
    if (!window.confirm(`Decline ${label(structure)}? It leaves the map and the approval queue.`)) return;
    void run(async () => {
      const result = await send(origin, token, 'POST', `/structures/${structure.id}/decline`,
        { note: 'Declined in the operations console.' });
      if (result.ok) { setMessage(`${label(structure)} declined.`); setSelected(undefined); }
      else setMessage(result.errorCode ? messageForError(result.errorCode) : 'That capture could not be declined.');
    });
  }

  function retire(structure: Structure) {
    if (!window.confirm(`Remove ${label(structure)} from the map? Past routes keep a reference to it.`)) return;
    void run(async () => {
      const { data, error } = await api.POST('/structures/{structureId}/retirement', {
        headers, params: { path: { structureId: structure.id }, header: { 'Idempotency-Key': crypto.randomUUID() } },
        body: { reason: 'demolished', note: 'Removed from the operations console.' },
      });
      if (data) { setMessage(`${label(structure)} retired.`); setSelected(undefined); }
      else setMessage(messageForError(error?.error?.code));
    });
  }

  const counts = useMemo(() => ({
    total: structures.filter(s => s.status !== 'retired').length,
    confirmed: structures.filter(s => s.status === 'confirmed').length,
    pending: structures.filter(s => s.status === 'pending_review' || s.status === 'candidate').length,
  }), [structures]);

  const unitsShown = detail?.units.length ?? 0;

  return (
    <div className="stack">
      <div className="stat-row">
        <div className="stat"><div className="n">{counts.confirmed}</div><div className="k">On the map</div></div>
        <div className="stat accent"><div className="n">{counts.pending}</div><div className="k">Awaiting approval</div></div>
        <div className="stat"><div className="n">{counts.total}</div><div className="k">Buildings mapped</div></div>
        <div className="stat"><div className="n">{accessPoints.length}</div><div className="k">Gates &amp; entrances</div></div>
      </div>

      <div className="row" style={{ justifyContent: 'space-between' }}>
        <div className="actions">
          {zones.map(zone => (
            <button key={zone.id} className="sm" aria-pressed={zone.id === zoneId}
              onClick={() => { setZoneId(zone.id); setSelected(undefined); }}>
              {zone.name}
            </button>
          ))}
        </div>
        {message && <span className="small" style={{ color: 'var(--sand)' }} role="status">{message}</span>}
      </div>

      <div className="map-shell">
        <div className="map-frame">
          <div className="map-toolbar">
            {FILTERS.map(f => (
              <button key={f.id} className="chip" aria-pressed={filter === f.id}
                onClick={() => setFilter(f.id)}>{f.label}</button>
            ))}
          </div>
          <MapCanvas zones={zones.filter(z => z.id === zoneId)} structures={structures}
            accessPoints={accessPoints} edges={edges} selectedId={selected?.id}
            onSelect={setSelected} filter={filter} />
          <div className="map-legend">
            {zones.some(zone => zone.id === zoneId && zone.name === CAMPUS_NAME) && (
              <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">
                © OpenStreetMap contributors
              </a>
            )}
            <span className="legend-item"><span className="swatch" style={{ background: 'rgba(111,191,139,.55)', borderColor: '#6fbf8b' }} />On the map</span>
            <span className="legend-item"><span className="swatch" style={{ background: 'rgba(230,180,80,.55)', borderColor: '#e6b450' }} />Awaiting approval</span>
            <span className="legend-item"><span className="swatch" style={{ background: 'rgba(237,191,155,.45)', borderColor: '#edbf9b' }} />Suggestion</span>
            <span className="legend-item"><span className="swatch" style={{ background: '#fd7b41', borderColor: '#14171a' }} />Gate</span>
          </div>
        </div>

        <aside className="panel" id="structure-panel">
          {selected ? (
            <div className="card">
              <div className="card-head">
                <div>
                  <span className="eyebrow">Building</span>
                  <h3 style={{ marginTop: '.25rem', marginBottom: 0 }}>{label(selected)}</h3>
                </div>
                <span className={`badge ${selected.status === 'confirmed' ? 'confirmed' : selected.status === 'pending_review' ? 'pending' : 'candidate'}`}>
                  {STATUS_LABEL[selected.status]}
                </span>
              </div>
              {selected.code && <div className="stamp" style={{ marginBottom: '.85rem' }}>{selected.code}</div>}
              <dl className="kv">
                <dt>Code</dt><dd className="mono">{selected.code ?? '— not issued'}</dd>
                <dt>Material</dt><dd>{(selected.material ?? 'unknown').replaceAll('_', ' ')}</dd>
                <dt>Floors</dt><dd>{selected.floors ?? '—'}</dd>
                <dt>Colour</dt><dd>{selected.colour ?? '—'}</dd>
                <dt>Units</dt><dd>{unitsShown || (detail ? 0 : '…')}</dd>
                <dt>Last checked</dt><dd>{selected.lastVerified ? new Date(selected.lastVerified).toLocaleDateString() : 'never'}</dd>
              </dl>

              {detail?.units.length ? (
                <>
                  <h4 style={{ marginTop: '1rem' }}>Units</h4>
                  <ul className="list">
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
                  </ul>
                </>
              ) : null}

              <div className="actions" style={{ marginTop: '1rem' }}>
                {(selected.status === 'pending_review' || selected.status === 'candidate') && (
                  <>
                    <button disabled={busy} onClick={() => approve(selected)}>Approve &amp; add to map</button>
                    <button className="danger" disabled={busy} onClick={() => decline(selected)}>Decline</button>
                  </>
                )}
                {selected.status === 'confirmed' && (
                  <button className="danger" disabled={busy} onClick={() => retire(selected)}>Retire building</button>
                )}
                <button className="ghost" disabled={busy} onClick={() => onOpenStructure(selected.id)}>Open full details →</button>
              </div>
            </div>
          ) : (
            <div className="card">
              <h3>Pick a building</h3>
              <p className="muted small">
                Tap any shape on the map to see its units. Amber buildings are waiting for your approval;
                green ones are already live for residents and responders.
              </p>
            </div>
          )}

          <div className="card tight">
            <h4>Awaiting approval</h4>
            {structures.filter(s => s.status === 'pending_review' || s.status === 'candidate').length === 0
              ? <p className="muted small">Nothing waiting. The registry is up to date.</p>
              : <ul className="list">
                {structures.filter(s => s.status === 'pending_review' || s.status === 'candidate').slice(0, 8).map(s => (
                  <li key={s.id}>
                    <button className="ghost sm" style={{ width: '100%', justifyContent: 'space-between' }}
                      onClick={() => setSelected(s)}>
                      <span>{label(s)}</span>
                      <span className="badge pending">{s.status === 'candidate' ? 'Suggestion' : 'Pending'}</span>
                    </button>
                  </li>
                ))}
              </ul>}
          </div>
        </aside>
      </div>
    </div>
  );
}

function label(structure: Structure): string {
  return structure.landmarkName || structure.code || `Building ${structure.id.slice(-4).toUpperCase()}`;
}
