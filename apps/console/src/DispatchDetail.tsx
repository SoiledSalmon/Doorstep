import { useEffect, useState, type FormEvent } from 'react';
import { createDoorstepClient } from '@doorstep/shared/api';
import { messageForError } from '@doorstep/shared/errors';
import { normalizeCode } from '@doorstep/shared/codes';
import type { components } from '@doorstep/shared/api-types';
import { RouteSteps } from './RouteSteps';
import { send } from './lib/rest';

type Incident = components['schemas']['Incident'];
type ErrorCode = components['schemas']['ErrorCode'];
type OccupantContext = components['schemas']['OccupantContext'];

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
  'incident.escalated': 'Escalated â€” not picked up in time',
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
  const [occupants, setOccupants] = useState<OccupantContext>();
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
    setOccupants(undefined);
    return () => controller.abort();
  }, [origin, token, incidentId, revision, reload]);

  useEffect(() => {
    if (ended) { setLink(''); setShareLink(''); }
  }, [ended]);

  async function run(work: () => Promise<ErrorCode | undefined>, changes = true) {
    setBusy(true);
    setStatus('');
    try {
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

  if (!incident) return <p role="status">{status || 'Loading incidentâ€¦'}</p>;
  return <section aria-label="Incident details">
    <h3>{incident.code ?? (incident.source === 'sos' ? 'Resident SOS' : 'Dispatch call')}</h3>
    {incident.unitNumber && <p>Unit {incident.unitNumber}</p>}
    {incident.flags.includes('far_from_registered_location') && <p>Caller may be away from the registered unit.</p>}
    {incident.flags.includes('registered_location_retired') && <p>The registered location has been retired.</p>}
    <p>{incident.status.replaceAll('_', ' ')} Â· {own ? 'You hold the lock' : incident.lock ? 'Locked by another dispatcher' : 'Unclaimed'}</p>
    {!own && !ended && <p className="notice small" style={{ marginTop: '.5rem' }}>
      {incident.lock
        ? 'Another dispatcher is working on this one. Take over only if they have stopped.'
        : 'Claim this request to locate it, route it, and send a team.'}
    </p>}
    {!ended && <div className="actions">
      {incident.source === 'sos' && !incident.acknowledged && <button disabled={busy} onClick={() => void run(async () =>
        (await api.POST('/incidents/{incidentId}/acknowledgement', { headers, params: params() })).error?.error.code
      )}>Acknowledge</button>}
      <button disabled={busy || own} onClick={() => {
        if (incident.lock && !window.confirm('Take over this incident from the other dispatcher?')) return;
        void run(async () => (await api.POST('/incidents/{incidentId}/lock', {
          headers, params: params(), body: { takeover: Boolean(incident.lock) },
        })).error?.error.code);
      }}>{incident.lock && !own ? 'Take over' : 'Claim incident'}</button>
      {own && <button disabled={busy} onClick={() => void run(async () => (await api.DELETE('/incidents/{incidentId}/lock', {
        headers, params: { path },
      })).error?.error.code)}>Release lock</button>}
    </div>}
    {own && !ended && !['assigned', 'reached', 'failed'].includes(incident.status) && <form onSubmit={event => void locate(event)}>
      <label>Building code and optional unit<input name="code" required maxLength={40} placeholder="RV-2GK9-9 / 2" /></label>
      <button disabled={busy}>Locate by code</button>
    </form>}
    {typeof incident.sosDistanceFromUnitM === 'number' && <p>Device position is {Math.round(incident.sosDistanceFromUnitM)} m from the registered unit.</p>}
    {own && !ended && !incident.outcome && !received?.position && <button disabled={busy} onClick={() => void run(async () => {
      const result = await api.POST('/incidents/{incidentId}/location-shares', { headers, params: params() });
      if (result.data?.url) setShareLink(result.data.url);
      return result.error?.error.code;
    })}>Ask the caller for their location</button>}
    {shareLink && <p><a href={shareLink} rel="noreferrer" target="_blank">Open caller link</a>{' '}
      <button onClick={() => void navigator.clipboard.writeText(shareLink).then(() => setStatus('Caller link copied.'))
        .catch(() => setStatus('Open the link and copy it from the address bar.'))}>Copy caller link</button></p>}
    {received?.landmarkText && <p>Caller landmark · {received.landmarkText}</p>}
    {received?.position && <p>Caller position · {received.position.lat.toFixed(5)}, {received.position.lon.toFixed(5)}
      {received.resubmission ? ' · Updated' : ''}</p>}
    {own && !ended && !['assigned', 'reached', 'failed'].includes(incident.status) && <>
      <form onSubmit={event => { event.preventDefault(); void run(() => findStructures(), false); }}>
        <label>Landmark or colour<input value={searchTerm} onChange={event => setSearchTerm(event.target.value)} maxLength={120} /></label>
        <div className="actions">
          <button disabled={busy || !searchTerm.trim()}>Search buildings</button>
          {received?.position && <button type="button" disabled={busy} onClick={() => void run(() => findStructures(true), false)}>Find buildings near caller</button>}
        </div>
      </form>
      {matches.length > 0 && <ul>{matches.map(item => <li key={item.id}>
        <button disabled={busy} onClick={() => void run(async () => (await api.POST('/incidents/{incidentId}/location', {
          headers, params: params(), body: { method: shareMatch ? 'location_share' : 'search',
            structureId: item.id, locationShareId: shareMatch },
        })).error?.error.code)}>{item.landmarkName || item.code || item.material}
          {item.distanceM !== undefined ? ' · ' + Math.round(item.distanceM) + ' m' : ''}</button>
      </li>)}</ul>}
    </>}
    {own && !ended && incident.location && <button disabled={busy} onClick={() => void run(route)}>Compute walking route</button>}
    {incident.routes[0] && <RouteSteps route={incident.routes[0]} />}
    {!ended && incident.location?.unitId && <button disabled={busy} onClick={() => void run(async () => {
      const result = await api.GET('/incidents/{incidentId}/occupant-context', { headers, params: { path } });
      if (result.data) setOccupants(result.data);
      return result.error?.error.code;
    }, false)}>Show occupant contact</button>}
    {occupants && <div className="small">
      <p className="muted">Shown only because this household agreed to share it.</p>
      {occupants.occupants.length ? <ul>{occupants.occupants.map((item, index) => <li key={index}>
        {[item.name, item.phone, item.notes].filter(Boolean).join(' Â· ')}
      </li>)}</ul> : <p>{occupants.status === 'vault_unavailable' ? 'Identity service unavailable.' :
        occupants.status === 'not_located' ? 'Locate a unit to check consent.' : 'This household has not agreed to share contact details.'}</p>}
    </div>}
    {!ended && !['reached', 'failed'].includes(incident.status) && (own || !incident.lock) && <form onSubmit={event => {
      event.preventDefault();
      void run(() => assign());
    }}>
      <label>Responder call sign
        <input value={label} onChange={event => setLabel(event.target.value)} maxLength={40} required placeholder="e.g. Team A" />
        <span className="small muted">The name the responder sees, and the name in this log. Anything you both recognise: a team letter, a vehicle, a first name.</span>
      </label>
      <button disabled={busy || !label.trim() || !incident.location}>Assign responder</button>
    </form>}
    {link && <div className="actions">
      <a href={link} rel="noreferrer" target="_blank">Open latest responder link</a>
      <button onClick={() => void navigator.clipboard.writeText(link).then(() => setStatus('Responder link copied.'))
        .catch(() => setStatus('Open the link and copy it from the address bar.'))}>Copy link</button>
      {'share' in navigator && <button onClick={() => void navigator.share({ title: 'Doorstep dispatch', url: link }).catch(() => {})}>Share link</button>}
    </div>}
    {incident.assignments.length > 0 && <ul>{incident.assignments.map(item => <li key={item.id}>
      {item.responderLabel} Â· {item.status}{item.outcome ? ' Â· ' + item.outcome.replaceAll('_', ' ') : ''}
      {item.outcomePressedAt && <div>Reported at {new Date(item.outcomePressedAt).toLocaleString()}</div>}
      {item.outcomeNote && <div>{item.outcomeNote}</div>}
      {own && !ended && <div className="actions">
        {item.status === 'active' && <button disabled={busy} onClick={() => void run(async () => {
          const result = await api.POST('/assignments/{assignmentId}/revocation', {
            headers, params: { path: { assignmentId: item.id }, header: params().header },
          });
          if (result.data) setLink('');
          return result.error?.error.code;
        })}>Revoke</button>}
        {!['reached', 'failed'].includes(incident.status) && <button disabled={busy} onClick={() => {
          setLabel(item.responderLabel);
          void run(async () => {
            const result = await api.POST('/incidents/{incidentId}/assignments', {
              headers, params: params(), body: { responderLabel: item.responderLabel, replacesAssignmentId: item.id },
            });
            if (result.data?.url) setLink(result.data.url);
            return result.error?.error.code;
          });
        }}>Reissue responder link</button>}
      </div>}
    </li>)}</ul>}
    {own && !ended && <div className="actions">
      {(['reached', 'failed'] as const).filter(() => !incident.outcome).map(outcome => <button key={outcome} disabled={busy}
        onClick={() => void run(async () => (await api.POST('/incidents/{incidentId}/outcome', {
          headers, params: params(), body: { outcome },
        })).error?.error.code)}>Mark {outcome}</button>)}
      {incident.outcome ? <button disabled={busy} onClick={() => void run(async () =>
        (await api.POST('/incidents/{incidentId}/closure', { headers, params: params() })).error?.error.code
      )}>Close incident</button> : <button disabled={busy} onClick={() => {
        if (window.confirm('Cancel this incident as a false alarm?')) void run(async () => (await api.POST(
          '/incidents/{incidentId}/cancellation', { headers, params: params(), body: { reason: 'false_alarm' } },
        )).error?.error.code);
      }}>Cancel as false alarm</button>}
    </div>}
    <div className="actions" style={{ marginTop: '1.2rem' }}>
      <button type="button" className="ghost" disabled={busy} onClick={() => void removeIncident()}>
        Delete request
      </button>
    </div>
    <h4>Timeline</h4>
    <ol>{incident.timeline.map((entry, index) => <li key={entry.at + index}>
      {new Date(entry.at).toLocaleTimeString()} Â· {EVENT_LABEL[entry.kind] ?? entry.kind.replaceAll('_', ' ')}
    </li>)}</ol>
    {status && <p role="status">{status}</p>}
  </section>;
}
