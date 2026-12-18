import { useEffect, useState } from 'react';
import { createDoorstepClient } from '@doorstep/shared/api';
import { messageForError } from '@doorstep/shared/errors';
import type { components } from '@doorstep/shared/api-types';

type Zone = components['schemas']['Zone'];
type Version = components['schemas']['GraphVersion'];
type GraphStatus = components['schemas']['GraphStatus'];
type Edge = components['schemas']['GraphEdgeCollection']['features'][number];
type Snap = components['schemas']['Snap'];

export function GraphReview({ origin, token, revision }: { origin: string; token: string; revision: number }) {
  const [zones, setZones] = useState<Zone[]>([]);
  const [zoneId, setZoneId] = useState('');
  const [versions, setVersions] = useState<Version[]>([]);
  const [versionId, setVersionId] = useState('');
  const [status, setStatus] = useState<GraphStatus>();
  const [edges, setEdges] = useState<Edge[]>([]);
  const [snaps, setSnaps] = useState<Snap[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [reason, setReason] = useState('');
  const [confirmation, setConfirmation] = useState<string[]>([]);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const api = createDoorstepClient(origin);
  const headers = { Authorization: 'Bearer ' + token };
  const version = versions.find(item => item.id === versionId);

  useEffect(() => {
    const controller = new AbortController();
    api.GET('/zones', { headers, signal: controller.signal }).then(({ data, response }) => {
      if (controller.signal.aborted) return;
      if (!response.ok || !data) throw new Error();
      setZones(data);
      setZoneId(previous => data.some(zone => zone.id === previous) ? previous : (data[0]?.id ?? ''));
    }).catch(() => {
      if (!controller.signal.aborted) setMessage('Could not load zones.');
    });
    return () => controller.abort();
  }, [origin, token]);

  useEffect(() => {
    if (!zoneId) return;
    const controller = new AbortController();
    const options = { headers, signal: controller.signal, params: { query: { zoneId } } };
    Promise.all([api.GET('/graph/status', options), api.GET('/graph/versions', options)]).then(([current, history]) => {
      if (controller.signal.aborted) return;
      if (!current.data || !history.data) throw new Error();
      const items = history.data.data;
      setStatus(current.data);
      setVersions(items);
      setVersionId(previous => items.some(item => item.id === previous) ? previous : (items[0]?.id ?? ''));
    }).catch(() => {
      if (!controller.signal.aborted) setMessage('Could not load graph versions.');
    });
    return () => controller.abort();
  }, [origin, token, zoneId, revision, refresh]);

  useEffect(() => {
    if (!status?.buildInProgress) return;
    const timer = window.setTimeout(() => setRefresh(value => value + 1), 2000);
    return () => window.clearTimeout(timer);
  }, [status]);

  useEffect(() => {
    if (!versionId || !version || version.status === 'building') return;
    const controller = new AbortController();
    const options = { headers, signal: controller.signal, params: { path: { versionId } } };
    Promise.all([
      api.GET('/graph/versions/{versionId}/edges', options),
      api.GET('/graph/versions/{versionId}/snaps', options),
    ]).then(([geometry, distances]) => {
      if (controller.signal.aborted) return;
      if (!geometry.data || !distances.data) throw new Error();
      setEdges(geometry.data.features);
      setSnaps(distances.data);
    }).catch(() => {
      if (!controller.signal.aborted) setMessage('Could not load edges and snap distances.');
    });
    return () => controller.abort();
  }, [origin, token, versionId, version?.status, refresh]);

  function clearInspection() {
    setEdges([]);
    setSnaps([]);
    setSelected([]);
    setReason('');
    setConfirmation([]);
  }

  async function action(work: () => Promise<Version | undefined>) {
    setBusy(true);
    setMessage('');
    try {
      const updated = await work();
      if (updated) {
        clearInspection();
        setVersions(items => [updated, ...items.filter(item => item.id !== updated.id)]);
        setVersionId(updated.id);
        setRefresh(value => value + 1);
      }
    } catch {
      setMessage('Could not reach the server. Refresh to check the graph before retrying.');
    } finally {
      setBusy(false);
    }
  }

  const intent = () => ({ 'Idempotency-Key': crypto.randomUUID() });
  const versionAction = () => ({ path: { versionId }, header: intent() });

  async function build(mode: 'build' | 'copy') {
    const { data, error } = await api.POST('/graph/versions', {
      headers, params: { header: intent() }, body: { zoneId, mode, baseVersionId: mode === 'copy' ? versionId : undefined },
    });
    if (!data) setMessage(messageForError(error?.error?.code));
    return data;
  }

  async function removeEdges() {
    const { data, error } = await api.POST('/graph/versions/{versionId}/edge-removals', {
      headers, params: versionAction(), body: { edgeIds: selected, reason: reason.trim() },
    });
    if (!data) setMessage(messageForError(error?.error?.code));
    return data;
  }

  async function publish(ids: string[]) {
    const { data, error } = await api.POST('/graph/versions/{versionId}/publish', {
      headers, params: versionAction(), body: { confirmNewlyUnroutable: ids },
    });
    if (error?.error?.code === 'PUBLISH_NEEDS_CONFIRMATION') {
      const rejected = error.error.details?.newlyUnroutable;
      setConfirmation(Array.isArray(rejected) ? rejected.filter((id): id is string => typeof id === 'string') : []);
    }
    if (!data) setMessage(messageForError(error?.error?.code));
    return data;
  }

  return (
    <section className="stack" aria-label="Walking graph">
      <div className="card">
        <div className="card-head">
          <div>
            <span className="eyebrow">Route network</span>
            <h2 style={{ marginTop: '.3rem', marginBottom: '.2rem' }}>Walking graph</h2>
            <p className="muted small" style={{ margin: 0 }}>
              Routes are built from the walks mappers record. Build a version, check it, then publish it;
              responders get directions from the published version.
            </p>
          </div>
          {status && (
            <span className={`badge ${status.published ? 'confirmed' : 'pending'}`}>
              {status.published ? `Published v${status.published.number}` : 'Not published'}
            </span>
          )}
        </div>

        <div className="stat-row" style={{ marginBottom: '1rem' }}>
          <div className="stat">
            <div className="n">{status?.published ? `v${status.published.number}` : '—'}</div>
            <div className="k">Published version</div>
          </div>
          <div className="stat accent">
            <div className="n">{status?.newTracesSinceLastBuild ?? '—'}</div>
            <div className="k">New walks since build</div>
          </div>
          <div className="stat">
            <div className="n">{edges.length}</div>
            <div className="k">Edges in view</div>
          </div>
          <div className="stat">
            <div className="n">{snaps.length ? `${snaps.filter(item => item.routable).length}/${snaps.length}` : '—'}</div>
            <div className="k">Targets connected</div>
          </div>
        </div>

        <div className="row" style={{ justifyContent: 'space-between' }}>
          <label style={{ flex: '1 1 14rem', maxWidth: '24rem' }}>Zone
            <select value={zoneId} disabled={busy} onChange={event => {
              setZoneId(event.target.value);
              setStatus(undefined);
              setVersions([]);
              setVersionId('');
              clearInspection();
            }}>
              <option value="" disabled>Choose a zone</option>
              {zones.map(zone => <option key={zone.id} value={zone.id}>{zone.name}</option>)}
            </select>
          </label>
          {versions.length > 0 && (
            <label style={{ flex: '1 1 14rem', maxWidth: '22rem' }}>Version
              <select value={versionId} disabled={busy} onChange={event => {
                setVersionId(event.target.value);
                clearInspection();
              }}>
                {versions.map(item => <option key={item.id} value={item.id}>Version {item.number} · {item.status}</option>)}
              </select>
            </label>
          )}
        </div>

        <div className="actions" style={{ marginTop: '1rem' }}>
          <button disabled={busy || !zoneId || status?.buildInProgress} onClick={() => void action(() => build('build'))}>
            {status?.buildInProgress ? 'Building…' : 'Build from walks'}
          </button>
          {version?.status === 'published' && (
            <button className="ghost" disabled={busy} onClick={() => void action(() => build('copy'))}>Edit a copy</button>
          )}
          {version?.status === 'draft' && (
            <button className="soft" disabled={busy || !edges.length} onClick={() => void action(() => publish([]))}>
              Publish draft
            </button>
          )}
        </div>

        {version?.failureReason && <p className="notice bad" role="alert" style={{ marginTop: '.9rem' }}>{version.failureReason}</p>}
        {confirmation.length > 0 && (
          <div className="notice bad" role="alert" style={{ marginTop: '.9rem' }}>
            <p style={{ marginBottom: '.5rem' }}>Publishing would disconnect {confirmation.length} entrances:</p>
            <ul className="list" style={{ marginBottom: '.75rem' }}>
              {confirmation.map(id => <li key={id} className="mono small">{id}</li>)}
            </ul>
            <div className="actions">
              <button disabled={busy} onClick={() => void action(() => publish(confirmation))}>Confirm publication</button>
              <button className="ghost sm" disabled={busy} onClick={() => setConfirmation([])}>Keep draft</button>
            </div>
          </div>
        )}
        {message && <p className="notice" role="status" style={{ marginTop: '.9rem' }}>{message}</p>}
      </div>

      {(edges.length > 0 || snaps.length > 0) && (
        <div className="split">
          {edges.length > 0 && (
            <div className="card">
              <div className="card-head">
                <h3>Walking segments</h3>
                <span className="badge">{edges.length} edges</span>
              </div>
              <details className="disclosure" open>
                <summary>{edges.length} edges</summary>
                <ul className="list" style={{ marginTop: '.75rem', maxHeight: '24rem', overflowY: 'auto' }}>
                  {edges.map(edge => (
                    <li key={edge.id}>
                      <div className="unit-row">
                        {version?.status === 'draft' ? (
                          <label style={{ margin: 0 }}>
                            <input type="checkbox" checked={selected.includes(edge.id)} onChange={event => {
                              const checked = event.currentTarget.checked;
                              setSelected(values => checked ? [...values, edge.id] : values.filter(id => id !== edge.id));
                            }} />
                            <span className="mono small">Edge {edge.id}</span>
                          </label>
                        ) : (
                          <span className="mono small">Edge {edge.id}</span>
                        )}
                        <span className="meta mono">{Math.round(edge.properties.lengthM)} m · {edge.properties.supportCount} walks</span>
                      </div>
                    </li>
                  ))}
                </ul>
                {!!selected.length && (
                  <div className="detail-block" style={{ marginTop: '.9rem' }}>
                    <label>Removal reason
                      <input value={reason} maxLength={300} placeholder="Why remove these edges?"
                        onChange={event => setReason(event.target.value)} />
                    </label>
                    <div className="actions">
                      <button className="danger" disabled={busy || !reason.trim()} onClick={() => void action(removeEdges)}>
                        Remove {selected.length} selected
                      </button>
                    </div>
                  </div>
                )}
              </details>
            </div>
          )}

          {snaps.length > 0 && (
            <div className="card">
              <div className="card-head">
                <h3>Connected targets</h3>
                <span className="badge confirmed">
                  {snaps.filter(item => item.routable).length} of {snaps.length} routable
                </span>
              </div>
              <details className="disclosure" open>
                <summary>{snaps.filter(item => item.routable).length} of {snaps.length} targets connected</summary>
                <ul className="list" style={{ marginTop: '.75rem', maxHeight: '24rem', overflowY: 'auto' }}>
                  {snaps.map(item => (
                    <li key={item.targetId}>
                      <div className="unit-row">
                        <div>
                          <div className="title">{item.targetType.replace('_', ' ')}</div>
                          <div className="meta mono">{item.targetId}</div>
                        </div>
                        <div className="actions">
                          {item.distanceM !== null && <span className="meta mono">{Math.round(item.distanceM)} m</span>}
                          <span className={`badge ${item.routable ? 'confirmed' : 'pending'}`}>
                            {item.routable ? 'routable' : 'unroutable'}
                          </span>
                        </div>
                      </div>
                    </li>
                  ))}
                </ul>
              </details>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
