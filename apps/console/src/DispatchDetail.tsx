import { useEffect, useState, type FormEvent } from 'react';
import { createDoorstepClient } from '@doorstep/shared/api';
import { messageForError } from '@doorstep/shared/errors';
import { normalizeCode } from '@doorstep/shared/codes';
import type { components } from '@doorstep/shared/api-types';
import { RouteSteps } from './RouteSteps';
import { send } from './lib/rest';

type Incident = components['schemas']['Incident'];
type ErrorCode = components['schemas']['ErrorCode'];

// The timeline stores event types; people read sentences.
const EVENT_LABEL: Record<string, string> = {
  'incident.created': 'Request received',
  'incident.acknowledged': 'Seen by the desk',
  'incident.located': 'Building located',
  'incident.assigned': 'Responder sent',
  'incident.reached': 'Responder reached the door',
  'incident.couldnt_find': 'Responder could not find it',
  'incident.cancelled': 'Cancelled',
  'incident.closed': 'Closed',
  'incident.deleted': 'Deleted from the queue',
  'incident.escalated': 'Escalated — not picked up in time',
  'incident.location_shared': 'Caller shared their location',
  'incident.updated': 'Updated',
};

export function DispatchDetail({ origin, token, accountId, incidentId, revision, onChanged, onDeleted }: {
  origin: string; token: string; accountId: string; incidentId: string; revision: number;
  onChanged: () => void; onDeleted: () => void;
}) {
  const api = createDoorstepClient(origin);
  const headers = { Authorization: 'Bearer ' + token };
  const path = { incidentId };
  const [incident, setIncident] = useState<Incident>();
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState('');
  const [reload, setReload] = useState(0);
  const [link, setLink] = useState('');
  const [shareLink, setShareLink] = useState('');
  const [matches, setMatches] = useState<components['schemas']['StructureSearchHit'][]>([]);
  const [searchTerm, setSearchTerm] = useState('');
  const [shareMatch, setShareMatch] = useState<string>();
  const [label, setLabel] = useState('');
  const own = incident?.lock?.holder.id === accountId;
  const ended = incident?.status === 'closed' || incident?.status === 'cancelled';
  const latestShare = incident?.locationShares.find(share => share.positions?.length);
  const received = latestShare?.positions?.at(-1);
  const params = () => ({ path, header: { 'Idempotency-Key': crypto.randomUUID() } });

  useEffect(() => {
    const controller = new AbortController();
    api.GET('/incidents/{incidentId}', { headers, params: { path }, signal: controller.signal })
      .then(({ data, error }) => {
        if (controller.signal.aborted) return;
        if (data) setIncident(data);
        else setStatus(messageForError(error?.error?.code));
      }).catch(() => {
        if (!controller.signal.aborted) setStatus('Could not load the incident.');
      });
    return () => controller.abort();
  }, [origin, token, incidentId, revision, reload]);

  useEffect(() => {
    if (ended) { setLink(''); setShareLink(''); }
  }, [ended]);

  async function run(work: () => Promise<ErrorCode | undefined>, changes = true) {
    setBusy(true);
    setStatus('');
    try {
      if (!own && !ended) {
        const claim = await api.POST('/incidents/{incidentId}/lock', {
          headers, params: params(), body: { takeover: false },
        });
        if (claim.error?.error.code === 'INCIDENT_LOCKED') {
          setStatus(messageForError(claim.error.error.code));
          return;
        }
      }
      const error = await work();
      if (error) setStatus(messageForError(error));
      if (changes) {
        setReload(value => value + 1);
        onChanged();
      }
    } catch {
      setStatus('The server could not confirm the request. Refresh before retrying.');
    } finally {
      setBusy(false);
    }
  }

  async function locate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const parsed = normalizeCode(String(form.get('code')));
    if ('error' in parsed) {
      setStatus(messageForError(parsed.error));
      return;
    }
    await run(async () => {
      const result = await api.GET('/codes/lookup', { headers, params: { query: { q: parsed.code + (parsed.unit ? '/' + parsed.unit : '') } } });
      if (result.error) return result.error.error.code;
      if (result.data?.status === 'retired') {
        setStatus(result.data.retired?.replacementCode
          ? 'Retired code. Replacement ' + result.data.retired.replacementCode : 'This code has been retired.');
        return;
      }
      if (result.data?.unitNotFound) {
        setStatus('That unit is missing. Use the building code alone to locate the building.');
        return;
      }
      if (!result.data?.structure) return 'CODE_NOT_ISSUED';
      return (await api.POST('/incidents/{incidentId}/location', { headers, params: params(), body: {
        method: 'code', structureId: result.data.structure.id, unitId: result.data.unit?.id,
      } })).error?.error.code;
    });
  }

  async function findStructures(nearCaller = false) {
    const point = nearCaller ? received?.position : undefined;
    const response = await api.GET('/structures', { headers, params: { query: {
      q: searchTerm.trim() || undefined, status: ['confirmed'], limit: 12,
      nearLat: point?.lat, nearLon: point?.lon, radiusM: point ? 100 : undefined,
    } } });
    if (response.data) {
      setMatches(response.data.data);
      setShareMatch(nearCaller ? latestShare?.id : undefined);
      if (!response.data.data.length) setStatus('No matching buildings.');
    }
    return response.error?.error.code;
  }

  async function route() {
    const location = incident?.location;
    if (!location) return 'INCIDENT_NOT_LOCATED';
    const target = location.unitId ? { unitId: location.unitId }
      : location.entranceId ? { entranceId: location.entranceId } : { structureId: location.structureId! };
    return (await api.POST('/routes', { headers, params: { header: params().header },
      body: { incidentId, target } })).error?.error.code;
  }

  async function assign(replacesAssignmentId?: string) {
    const result = await api.POST('/incidents/{incidentId}/assignments', {
      headers, params: params(), body: { responderLabel: label.trim(), replacesAssignmentId },
    });
    if (result.data?.url) setLink(result.data.url);
    return result.error?.error.code;
  }

  async function removeIncident() {
    const code = (incident as { publicCode?: string | null } | undefined)?.publicCode;
    const label = code ? `job ${code}` : 'this request';
    if (!window.confirm(`Delete ${label}? It leaves the queue and its responder link stops working.`)) return;
    setBusy(true);
    try {
      const result = await send(origin, token, 'DELETE', `/incidents/${incidentId}`);
      if (!result.ok) { setStatus(messageForError(result.errorCode as never)); return; }
      onDeleted();
    } catch {
      setStatus('The request could not be deleted. Refresh and try again.');
    } finally {
      setBusy(false);
    }
  }

  if (!incident) return <p className="muted" role="status">{status || 'Loading incident…'}</p>;
  const steps = [
    { label: 'Locate', done: Boolean(incident.location) },
    { label: 'Route', done: Boolean(incident.routes[0]) },
    { label: 'Send a team', done: incident.assignments.length > 0 },
    { label: 'Outcome', done: Boolean(incident.outcome) },
  ];
  const publicCode = (incident as { publicCode?: string | null } | undefined)?.publicCode;
  return <section className="detail-panel" aria-label="Incident details">
    <div className="detail-head">
      <div>
        <span className="eyebrow">Active incident</span>
        <h3 style={{ marginTop: '.3rem', marginBottom: '.2rem' }}>
          {incident.code ?? (incident.source === 'sos' ? 'Resident SOS' : (incident.source as string) === 'resident' ? 'Resident request' : 'Dispatch call')}
        </h3>
        <div className="actions">
          {publicCode && <span className="stamp">JOB {publicCode}</span>}
          {incident.unitNumber && <span className="badge">Unit {incident.unitNumber}</span>}
          <span className={`badge ${ended ? 'retired' : incident.outcome ? 'confirmed' : 'accent'}`}>
            {incident.status.replaceAll('_', ' ')}
          </span>
        </div>
      </div>
    </div>

    {incident.flags.includes('far_from_registered_location') && (
      <p className="notice">Caller may be away from the registered unit.</p>
    )}
    {incident.flags.includes('registered_location_retired') && (
      <p className="notice bad">The registered location has been retired.</p>
    )}

    <ol className="steps" aria-label="Progress" style={{ margin: 0 }}>
      {steps.map((step, index) => <li key={step.label} className={step.done ? 'done' : ''}>
        <span className="step-number">{index + 1}</span>{step.label}
      </li>)}
    </ol>

    {!ended && incident.source === 'sos' && !incident.acknowledged && (
      <div className="actions">
        <button disabled={busy} onClick={() => void run(async () =>
          (await api.POST('/incidents/{incidentId}/acknowledgement', { headers, params: params() })).error?.error.code
        )}>Acknowledge</button>
      </div>
    )}

    <div className="detail-block">
      <h4>1 · Locate building</h4>
      {!ended && !['assigned', 'reached', 'failed'].includes(incident.status) && (
        <form onSubmit={event => void locate(event)}>
          <label>Building code and optional unit
            <input name="code" required maxLength={40} placeholder="RV-2GK9-9 / 2" />
          </label>
          <div className="actions">
            <button disabled={busy}>Locate by code</button>
          </div>
        </form>
      )}
      {typeof incident.sosDistanceFromUnitM === 'number' && (
        <p className="small muted">Device position is {Math.round(incident.sosDistanceFromUnitM)} m from the registered unit.</p>
      )}
      {!ended && !incident.outcome && !received?.position && (
        <div className="actions">
          <button type="button" className="ghost" disabled={busy} onClick={() => void run(async () => {
            const result = await api.POST('/incidents/{incidentId}/location-shares', { headers, params: params() });
            if (result.data?.url) setShareLink(result.data.url);
            return result.error?.error.code;
          })}>Ask the caller for their location</button>
        </div>
      )}
      {shareLink && (
        <div className="notice">
          <div className="actions">
            <a className="btn ghost sm" href={shareLink} rel="noreferrer" target="_blank">Open caller link</a>
            <button type="button" className="sm soft" onClick={() => void navigator.clipboard.writeText(shareLink).then(() => setStatus('Caller link copied.'))
              .catch(() => setStatus('Open the link and copy it from the address bar.'))}>Copy caller link</button>
          </div>
        </div>
      )}
      {received?.landmarkText && <p className="small">Caller landmark · {received.landmarkText}</p>}
      {received?.position && (
        <p className="small mono">
          Caller position · {received.position.lat.toFixed(5)}, {received.position.lon.toFixed(5)}
          {received.resubmission ? ' · Updated' : ''}
        </p>
      )}
      {!ended && !['assigned', 'reached', 'failed'].includes(incident.status) && <>
        <form onSubmit={event => { event.preventDefault(); void run(() => findStructures(), false); }}>
          <label>Landmark or colour
            <input value={searchTerm} onChange={event => setSearchTerm(event.target.value)} maxLength={120} placeholder="Search by name, colour, or code" />
          </label>
          <div className="actions">
            <button className="ghost" disabled={busy || !searchTerm.trim()}>Search buildings</button>
            {received?.position && (
              <button type="button" className="ghost" disabled={busy} onClick={() => void run(() => findStructures(true), false)}>
                Find buildings near caller
              </button>
            )}
          </div>
        </form>
        {matches.length > 0 && (
          <ul className="list">
            {matches.map(item => (
              <li key={item.id}>
                <button type="button" className="ghost sm" style={{ width: '100%', justifyContent: 'space-between' }} disabled={busy}
                  onClick={() => void run(async () => (await api.POST('/incidents/{incidentId}/location', {
                    headers, params: params(), body: { method: shareMatch ? 'location_share' : 'search',
                      structureId: item.id, locationShareId: shareMatch },
                  })).error?.error.code)}>
                  <span>{item.landmarkName || item.code || item.material}</span>
                  {item.distanceM !== undefined && <span className="mono">{Math.round(item.distanceM)} m</span>}
                </button>
              </li>
            ))}
          </ul>
        )}
      </>}
    </div>

    <div className="detail-block">
      <h4>2 · Walking route</h4>
      {!ended && incident.location && (
        <div className="actions">
          <button disabled={busy} onClick={() => void run(route)}>Compute walking route</button>
        </div>
      )}
      {!incident.location && !incident.routes[0] && (
        <p className="small muted">Locate a building first to compute a walking route.</p>
      )}
      {incident.routes[0] && <RouteSteps route={incident.routes[0]} />}
    </div>

    <div className="detail-block">
      <h4>3 · Responder</h4>
      {!ended && !['reached', 'failed'].includes(incident.status) && (
        <form onSubmit={event => {
          event.preventDefault();
          void run(() => assign());
        }}>
          <label>Responder call sign
            <input value={label} onChange={event => setLabel(event.target.value)} maxLength={40} required placeholder="e.g. Team A" />
            <span className="small muted">The name the responder sees, and the name in this log. Anything you both recognise: a team letter, a vehicle, a first name.</span>
          </label>
          <div className="actions">
            <button disabled={busy || !label.trim() || !incident.location}>Assign responder</button>
          </div>
        </form>
      )}
      {link && (
        <div className="notice ok">
          <div className="actions">
            <a className="btn ghost sm" href={link} rel="noreferrer" target="_blank">Open latest responder link</a>
            <button type="button" className="sm soft" onClick={() => void navigator.clipboard.writeText(link).then(() => setStatus('Responder link copied.'))
              .catch(() => setStatus('Open the link and copy it from the address bar.'))}>Copy link</button>
            {'share' in navigator && (
              <button type="button" className="sm ghost" onClick={() => void navigator.share({ title: 'Doorstep dispatch', url: link }).catch(() => {})}>Share link</button>
            )}
          </div>
        </div>
      )}
      {incident.assignments.length > 0 && (
        <ul className="list">
          {incident.assignments.map(item => (
            <li key={item.id}>
              <div className="unit-row">
                <div className="title">{item.responderLabel}</div>
                <span className={`badge ${item.status === 'active' ? 'confirmed' : 'retired'}`}>
                  {item.status}{item.outcome ? ` · ${item.outcome.replaceAll('_', ' ')}` : ''}
                </span>
              </div>
              {item.outcomePressedAt && <div className="meta">Reported at {new Date(item.outcomePressedAt).toLocaleString()}</div>}
              {item.outcomeNote && <div className="small">{item.outcomeNote}</div>}
              {!ended && (
                <div className="actions">
                  {item.status === 'active' && (
                    <button type="button" className="danger sm" disabled={busy} onClick={() => void run(async () => {
                      const result = await api.POST('/assignments/{assignmentId}/revocation', {
                        headers, params: { path: { assignmentId: item.id }, header: params().header },
                      });
                      if (result.data) setLink('');
                      return result.error?.error.code;
                    })}>Revoke</button>
                  )}
                  {!['reached', 'failed'].includes(incident.status) && (
                    <button type="button" className="ghost sm" disabled={busy} onClick={() => {
                      setLabel(item.responderLabel);
                      void run(async () => {
                        const result = await api.POST('/incidents/{incidentId}/assignments', {
                          headers, params: params(), body: { responderLabel: item.responderLabel, replacesAssignmentId: item.id },
                        });
                        if (result.data?.url) setLink(result.data.url);
                        return result.error?.error.code;
                      });
                    }}>Reissue responder link</button>
                  )}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>

    <div className="detail-block">
      <h4>4 · Outcome &amp; closure</h4>
      {!ended && !incident.outcome && <p className="small muted">If the responder cannot report:</p>}
      {!ended && (
        <div className="actions">
          {!incident.outcome && (['reached', 'failed'] as const).map(outcome => (
            <button key={outcome} type="button" className="ghost sm" disabled={busy}
              onClick={() => void run(async () => (await api.POST('/incidents/{incidentId}/outcome', {
                headers, params: params(), body: { outcome },
              })).error?.error.code)}>Mark {outcome}</button>
          ))}
          {incident.outcome ? (
            <button type="button" disabled={busy} onClick={() => void run(async () =>
              (await api.POST('/incidents/{incidentId}/closure', { headers, params: params() })).error?.error.code
            )}>Close incident</button>
          ) : (
            <button type="button" className="danger sm" disabled={busy} onClick={() => {
              if (window.confirm('Cancel this incident as a false alarm?')) void run(async () => (await api.POST(
                '/incidents/{incidentId}/cancellation', { headers, params: params(), body: { reason: 'false_alarm' } },
              )).error?.error.code);
            }}>Cancel as false alarm</button>
          )}
        </div>
      )}
      <div className="actions">
        <button type="button" className="ghost sm" disabled={busy} onClick={() => void removeIncident()}>
          Delete request
        </button>
      </div>
    </div>

    <div className="detail-block">
      <h4>Timeline</h4>
      <ol className="timeline">
        {incident.timeline.map((entry, index) => (
          <li key={entry.at + index}>
            <span className="mono">{new Date(entry.at).toLocaleTimeString()}</span>
            <span>{EVENT_LABEL[entry.kind] ?? entry.kind.replaceAll('_', ' ')}</span>
          </li>
        ))}
      </ol>
    </div>
    {status && <p className="notice" role="status">{status}</p>}
  </section>;
}
