import { useEffect, useMemo, useState } from 'react';
import { createDoorstepClient } from '@doorstep/shared/api';
import { messageForError } from '@doorstep/shared/errors';
import type { components } from '@doorstep/shared/api-types';

type Zone = components['schemas']['Zone'];
type Structure = components['schemas']['Structure'];
type AccessPoint = components['schemas']['AccessPoint'];
type EdgeFeature = components['schemas']['GraphEdgeCollection']['features'][number];
type GraphStatus = components['schemas']['GraphStatus'];
type Task = components['schemas']['VerificationTask'];
type Grievance = components['schemas']['Grievance'];
type Incident = components['schemas']['IncidentSummary'];

const REASON_LABEL: Record<string, string> = {
  couldn_t_find: "Responder couldn't find the door",
  couldnt_find: "Responder couldn't find the door",
  wrong_location: 'Reported location looks wrong',
  far_from_unit: 'Responder ended far from the door',
  outside_network: 'Door is outside the walking network',
  no_route: 'No walking route to the door',
  path_problem: 'Path problem reported',
  still_true_check: 'Routine re-check',
};

const PRIO_LABEL: Record<number, string> = { 1: 'Urgent', 2: 'High', 3: 'Normal', 4: 'Low' };

export function VerificationView({ origin, token, revision, onOpenStructure }: {
  origin: string; token: string; revision: number; onOpenStructure: (id: string) => void;
}) {
  const api = useMemo(() => createDoorstepClient(origin), [origin]);
  const headers = { Authorization: 'Bearer ' + token };

  const [zones, setZones] = useState<Zone[]>([]);
  const [zoneId, setZoneId] = useState('');
  const [structures, setStructures] = useState<Structure[]>([]);
  const [accessPoints, setAccessPoints] = useState<AccessPoint[]>([]);
  const [edges, setEdges] = useState<EdgeFeature[]>([]);
  const [graph, setGraph] = useState<GraphStatus>();
  const [tasks, setTasks] = useState<Task[]>([]);
  const [reports, setReports] = useState<Grievance[]>([]);
  const [incidents, setIncidents] = useState<Incident[]>([]);
  const [message, setMessage] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    api.GET('/zones', { headers, signal }).then(async ({ data }) => {
      if (signal.aborted || !data?.length) return;
      const published = await Promise.all(data.map(zone =>
        api.GET('/graph/status', { headers, signal, params: { query: { zoneId: zone.id } } })
          .then(result => result.data?.published ? zone.id : null)
          .catch(() => null)));
      if (signal.aborted) return;
      const preferred = published.find(Boolean) ?? data[0].id;
      setZones(data);
      setZoneId(prev => data.some(z => z.id === prev) ? prev : preferred);
    }).catch(() => { if (!signal.aborted) setMessage('Could not load zones.'); });
    return () => controller.abort();
  }, [origin, token]);

  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;

    api.GET('/tasks', { headers, signal, params: { query: { status: 'open,assigned' as never, limit: 40 } } })
      .then(({ data }) => { if (!signal.aborted && data) setTasks(data.data); })
      .catch(() => { /* empty state is fine */ });

    api.GET('/grievances', { headers, signal, params: { query: { status: 'received,corroborating' as never, limit: 20 } } })
      .then(({ data }) => { if (!signal.aborted && data) setReports(data.data); })
      .catch(() => { /* empty state is fine */ });

    api.GET('/incidents', { headers, signal, params: { query: { limit: 30 } } })
      .then(({ data }) => { if (!signal.aborted && data) setIncidents(data.data); })
      .catch(() => { /* empty state is fine */ });

    return () => controller.abort();
  }, [origin, token, revision]);

  useEffect(() => {
    if (!zoneId) return;
    const controller = new AbortController();
    const signal = controller.signal;

    api.GET('/structures', { headers, signal, params: { query: { zoneId, status: 'confirmed,pending_review,candidate' as never, limit: 200 } } })
      .then(({ data }) => { if (!signal.aborted && data) setStructures(data.data); })
      .catch(() => { /* map degrades */ });

    api.GET('/zones/{zoneId}/access-points', { headers, signal, params: { path: { zoneId } } })
      .then(({ data }) => { if (!signal.aborted && data) setAccessPoints(data.filter(a => a.status === 'active')); })
      .catch(() => { /* gates optional */ });

    api.GET('/graph/status', { headers, signal, params: { query: { zoneId } } })
      .then(async ({ data }) => {
        if (signal.aborted || !data) return;
        setGraph(data);
        if (!data.published) { setEdges([]); return; }
        const result = await api.GET('/graph/versions/{versionId}/edges', {
          headers, signal, params: { path: { versionId: data.published.id } },
        });
        if (!signal.aborted && result.data) setEdges(result.data.features);
      })
      .catch(() => { if (!signal.aborted) setEdges([]); });

    return () => controller.abort();
  }, [origin, token, zoneId, revision]);

  const confirmed = structures.filter(s => s.status === 'confirmed').length;
  const waiting = structures.filter(s => s.status !== 'confirmed').length;
  const openTasks = tasks.length;
  const openReports = reports.length;
  const openIncidents = incidents.filter(i => !['closed', 'cancelled'].includes(i.status)).length;

  const loop = [
    { n: '01', t: 'Mapper walks', d: 'A field mapper walks the lanes and records doors, units and paths.', count: confirmed, unit: 'buildings on map' },
    { n: '02', t: 'Resident asks', d: 'A linked household raises an SOS or a service request.', count: openIncidents, unit: 'open requests', alert: openIncidents > 0 },
    { n: '03', t: 'Dispatcher sends', d: 'The request is handed to a response team with a walking route.', count: incidents.filter(i => i.status === 'assigned').length, unit: 'teams out' },
    { n: '04', t: 'Team reports back', d: 'Reached the door, or could not find it — either way we learn.', count: openReports, unit: 'reports to review' },
    { n: '05', t: 'Map is corrected', d: 'A miss sends the mapper back to fix the location and update the registry.', count: openTasks, unit: 'need remapping', alert: openTasks > 0 },
  ];

  return (
    <div className="stack">
      <div className="card">
        <div className="card-head">
          <h2>How a request comes back to the map</h2>
          {message && <span className="small" style={{ color: 'var(--sand)' }}>{message}</span>}
        </div>
        <div className="loop">
          {loop.map(step => (
            <div key={step.n} className={`loop-step${step.alert ? ' alert' : ''}`}>
              <span className="step-n">STEP {step.n}</span>
              <span className="step-t">{step.t}</span>
              <span className="step-d">{step.d}</span>
              <span className="step-count">{step.count}</span>
              <span className="step-d">{step.unit}</span>
            </div>
          ))}
        </div>
        <p className="muted small" style={{ marginTop: '.9rem', marginBottom: 0 }}>
          When a response team cannot find a door, the request lands here as a remapping task — and the
          loop starts again at step one.
        </p>
      </div>

      <div className="split">
        <div className="card">
          <div className="card-head">
            <h3>Walking network</h3>
            <span className="badge">{graph?.published ? `version ${graph.published.number}` : 'not published'}</span>
          </div>
          <div className="actions" style={{ marginBottom: '.8rem' }}>
            {zones.map(zone => (
              <button key={zone.id} className="sm" aria-pressed={zone.id === zoneId}
                onClick={() => setZoneId(zone.id)}>{zone.name}</button>
            ))}
          </div>
          {edges.length
            ? <PathGraph edges={edges} accessPoints={accessPoints} structures={structures} />
            : <div className="empty">
                No walking paths published for this area yet. Approve buildings and record walks first.
              </div>}
          {graph?.published && (
            <div className="actions" style={{ marginTop: '.8rem' }}>
              <span className="badge">{edges.length} paths</span>
              <span className="badge">{graph.published.metrics?.routableEntrances ?? 0} doors reachable</span>
              <span className="badge">{graph.newTracesSinceLastBuild} new walks since last build</span>
            </div>
          )}
        </div>

        <div className="card">
          <div className="card-head">
            <h3>Needs remapping</h3>
            <span className="badge accent">{openTasks}</span>
          </div>
          {openTasks === 0
            ? <p className="muted small">Every door has been verified. Nothing to remap.</p>
            : <ul className="list">
                {tasks.map(task => {
                  const targetId = task.target.type === 'structure' ? task.target.id : null;
                  return (
                    <li key={task.id}>
                      <div className="task-row">
                        <div>
                          <div className="title">
                            {REASON_LABEL[task.reason] ?? task.reason.replaceAll('_', ' ')}
                          </div>
                          <div className="meta">
                            {task.target.type.replaceAll('_', ' ')}
                            {task.evidence.length ? ` · ${task.evidence.length} piece${task.evidence.length > 1 ? 's' : ''} of evidence` : ''}
                          </div>
                        </div>
                        <div className="actions" style={{ gap: '.4rem' }}>
                          <span className={`prio p${task.priority}`}>{PRIO_LABEL[task.priority] ?? `P${task.priority}`}</span>
                          {targetId && (
                            <button className="ghost sm" onClick={() => onOpenStructure(targetId)}>Open →</button>
                          )}
                        </div>
                      </div>
                    </li>
                  );
                })}
              </ul>}

          <h4 style={{ marginTop: '1.2rem' }}>Resident reports</h4>
          {openReports === 0
            ? <p className="muted small">No reports waiting.</p>
            : <ul className="list">
                {reports.map(report => (
                  <li key={report.id}>
                    <div className="title">{report.category.replaceAll('_', ' ')}</div>
                    <div className="meta">{report.text ?? 'No description provided.'}</div>
                  </li>
                ))}
              </ul>}
        </div>
      </div>
    </div>
  );
}

function PathGraph({ edges, accessPoints, structures }: {
  edges: EdgeFeature[]; accessPoints: AccessPoint[]; structures: Structure[];
}) {
  const W = 720;
  const PAD = 24;
  const coords = [
    ...edges.flatMap(e => e.geometry.coordinates),
    ...accessPoints.map(a => a.location.coordinates),
    ...structures.filter(s => s.status === 'confirmed').map(s => s.centroid.coordinates),
  ];
  if (!coords.length) return <div className="empty">Nothing to draw yet.</div>;

  const lons = coords.map(c => c[0]);
  const lats = coords.map(c => c[1]);
  const minLon = Math.min(...lons), maxLon = Math.max(...lons);
  const minLat = Math.min(...lats), maxLat = Math.max(...lats);
  const spanLon = Math.max(maxLon - minLon, 1e-6);
  const spanLat = Math.max(maxLat - minLat, 1e-6);
  const H = Math.round(W * Math.min(Math.max(spanLat / spanLon, 0.5), 1.3));
  const px = (lon: number) => PAD + ((lon - minLon) / spanLon) * (W - PAD * 2);
  const py = (lat: number) => PAD + ((maxLat - lat) / spanLat) * (H - PAD * 2);

  return (
    <div className="graph-frame">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Walking network">
        <defs>
          <pattern id="pgrid" width="36" height="36" patternUnits="userSpaceOnUse">
            <path d="M36 0H0V36" fill="none" stroke="rgba(255,255,255,0.04)" strokeWidth="1" />
          </pattern>
        </defs>
        <rect width={W} height={H} fill="url(#pgrid)" />
        {edges.map(edge => {
          const [a, b] = edge.geometry.coordinates;
          return <line key={edge.id} x1={px(a[0])} y1={py(a[1])} x2={px(b[0])} y2={py(b[1])}
            stroke="rgba(243,240,234,0.30)" strokeWidth={4} strokeLinecap="round" />;
        })}
        {structures.filter(s => s.status === 'confirmed').map(s => {
          const x = px(s.centroid.coordinates[0]);
          const y = py(s.centroid.coordinates[1]);
          return (
            <g key={s.id}>
              <circle cx={x} cy={y} r={9} fill="rgba(111,191,139,0.9)" stroke="#14171a" strokeWidth={2} />
              <text x={x} y={y + 1} textAnchor="middle" dominantBaseline="middle"
                fontSize={8} fontFamily="var(--mono)" fill="#14171a" fontWeight={700} pointerEvents="none">
                {s.code ? s.code.slice(3, 7) : '··'}
              </text>
            </g>
          );
        })}
        {accessPoints.map(ap => {
          const x = px(ap.location.coordinates[0]);
          const y = py(ap.location.coordinates[1]);
          return (
            <g key={ap.id}>
              <rect x={x - 6} y={y - 6} width={12} height={12} transform={`rotate(45 ${x} ${y})`}
                fill="#fd7b41" stroke="#14171a" strokeWidth={2} />
              <text x={x} y={y + 20} textAnchor="middle" fontSize={9} fontFamily="var(--mono)"
                fill="rgba(243,240,234,0.7)">{ap.label}</text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
