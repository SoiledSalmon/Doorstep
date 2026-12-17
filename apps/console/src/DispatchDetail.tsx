import { useEffect, useRef, useState, type FormEvent } from 'react';
import { createDoorstepClient } from '@doorstep/shared/api';
import { messageForError } from '@doorstep/shared/errors';
import { normalizeCode } from '@doorstep/shared/codes';
import type { components } from '@doorstep/shared/api-types';
import { RouteSteps } from './RouteSteps';

type Incident = components['schemas']['Incident'];
type ErrorCode = components['schemas']['ErrorCode'];
type OccupantContext = components['schemas']['OccupantContext'];

export function DispatchDetail({ origin, token, accountId, incidentId, revision, onChanged }: {
  origin: string; token: string; accountId: string; incidentId: string; revision: number; onChanged: () => void;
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
  const [points, setPoints] = useState<components['schemas']['AccessPoint'][]>();
  const [pointError, setPointError] = useState(false);
  const [pointReload, reloadPoints] = useState(0);
  const [originPoint, setOriginPoint] = useState('');
  const [routeCheck, setRouteCheck] = useState<{ key: string; id?: string; refusal?: ErrorCode }>();
  const intent = useRef<{ label: string; key: string; routeId: string | null; replaces?: string }>(undefined);
  const structureId = incident?.location?.structureId;
  const destination = [structureId, incident?.location?.unitId, incident?.location?.entranceId].join('/');
  const routeKey = destination + '/' + originPoint;
  const pinned = incident?.routes[0];
  const checked = routeCheck?.key === routeKey ? routeCheck : undefined;
  const hasRoute = !!pinned && ((!routeCheck && !originPoint) || checked?.id === pinned.id);
  const refusal = routeCheck ? checked?.refusal : !originPoint ? incident?.routeRefusal : undefined;
  const withoutRoute = !pinned && !!refusal && ['NO_GRAPH_PUBLISHED', 'NO_ROUTE', 'OUTSIDE_NETWORK'].includes(refusal);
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

  useEffect(() => {
    setOriginPoint('');
    setRouteCheck(undefined);
    setOccupants(undefined);
  }, [destination]);

  useEffect(() => {
    if (!own) { setLink(''); setShareLink(''); setOccupants(undefined); }
    setPoints(undefined);
    setPointError(false);
    const controller = new AbortController();
    if (own && structureId && !ended) {
      const options = { headers, signal: controller.signal };
      void (async () => {
        const structure = await api.GET('/structures/{structureId}', { ...options, params: { path: { structureId } } });
        if (!structure.data) throw new Error();
        const response = await api.GET('/zones/{zoneId}/access-points', { ...options, params: { path: { zoneId: structure.data.zoneId } } });
        if (!response.data) throw new Error();
        if (!controller.signal.aborted) setPoints(response.data.filter(point => point.status === 'active'));
      })().catch(() => { if (!controller.signal.aborted) setPointError(true); });
    }
    return () => controller.abort();
  }, [origin, token, own, structureId, ended, pointReload]);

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
    setRouteCheck({ key: routeKey });
    const result = await api.POST('/routes', { headers, params: { header: params().header },
      body: { incidentId, target, originAccessPointId: originPoint || undefined } });
    const refusal = result.error?.error.code;
    setRouteCheck({ key: routeKey, id: result.data?.id, refusal });
    if (refusal === 'ORIGIN_INVALID') reloadPoints(value => value + 1);
    return refusal;
  }

  async function assign(responderLabel: string, replacesAssignmentId?: string) {
    if (!hasRoute && (!withoutRoute || !window.confirm('Send the destination without walking directions?'))) return;
    const current = await api.GET('/incidents/{incidentId}', { headers, params: { path } });
    if (!current.data) return current.error?.error.code;
    const location = current.data.location;
    if (current.data.routes[0]?.id !== pinned?.id ||
        [location?.structureId, location?.unitId, location?.entranceId].join('/') !== destination ||
        current.data.lock?.holder.id !== incident?.lock?.holder.id ||
        current.data.lock?.acquiredAt !== incident?.lock?.acquiredAt) {
      setStatus('The incident changed. Review the destination and route again.');
      return;
    }
    const routeId = pinned?.id ?? null;
    const attempt = intent.current?.label === responderLabel && intent.current?.replaces === replacesAssignmentId && intent.current?.routeId === routeId
      ? intent.current : { label: responderLabel, key: crypto.randomUUID(), replaces: replacesAssignmentId, routeId };
    intent.current = attempt;
    const result = await api.POST('/incidents/{incidentId}/assignments', {
      headers, params: { path, header: { 'Idempotency-Key': attempt.key } },
      body: { responderLabel, replacesAssignmentId, expectedRouteId: routeId },
    });
    if (result.data?.url) { setLink(result.data.url); intent.current = undefined; }
    return result.error?.error.code;
  }

  if (!incident) return <p role="status">{status || 'Loading incident…'}</p>;
  return <section aria-label="Incident details">
    <h3>{incident.code ?? (incident.source === 'sos' ? 'Resident SOS' : 'Dispatch call')}</h3>
    {incident.unitNumber && <p>Unit {incident.unitNumber}</p>}
    {incident.flags.includes('far_from_registered_location') && <p>Caller may be away from the registered unit.</p>}
    {incident.flags.includes('registered_location_retired') && <p>The registered location has been retired.</p>}
    <p>{incident.status.replaceAll('_', ' ')} · {own ? 'You hold the lock' : incident.lock ? 'Locked by another dispatcher' : 'Unclaimed'}</p>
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
    {own && !ended && !incident.outcome && <button disabled={busy} onClick={() => void run(async () => {
      const result = await api.POST('/incidents/{incidentId}/location-shares', { headers, params: params() });
      if (result.data?.url) setShareLink(result.data.url);
      return result.error?.error.code;
    })}>Share caller location</button>}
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
    {own && !ended && incident.location && <fieldset>
      <legend>Walking route</legend>
      <label>Start at<select value={originPoint} disabled={busy || !points} onChange={event => setOriginPoint(event.target.value)}>
        <option value="">Automatic (nearest)</option>
        {originPoint && !points?.some(point => point.id === originPoint) && <option value={originPoint} disabled>Unavailable access point</option>}
        {points?.map(point => <option key={point.id} value={point.id}>{point.label}</option>)}
      </select></label>
      {!points && <p role="status">{pointError ? 'Could not load access points.' : 'Loading access points…'}</p>}
      {pointError && <button onClick={() => reloadPoints(value => value + 1)}>Retry access points</button>}
      {points?.length === 0 && <p>No active access points for this destination.</p>}
      <button disabled={busy || !points || Boolean(originPoint && !points.some(point => point.id === originPoint))}
        onClick={() => void run(route)}>Compute walking route</button>
      {checked?.refusal === 'ORIGIN_INVALID' && <p>Choose a different access point and compute the route again.</p>}
      {pinned && !hasRoute && <p><button disabled={busy} onClick={() => {
        setOriginPoint(pinned.originAccessPointId);
        setRouteCheck({ key: destination + '/' + pinned.originAccessPointId, id: pinned.id });
      }}>Use saved route</button></p>}
    </fieldset>}
    {pinned && <div><p>{hasRoute ? 'Current route' : 'Previously saved route'} · {points?.find(point => point.id === pinned.originAccessPointId)?.label}</p><RouteSteps route={pinned} /></div>}
    {withoutRoute && <p>{messageForError(refusal ?? undefined)} You can still send the destination without walking directions.</p>}
    {!ended && <button disabled={busy} onClick={() => void run(async () => {
      const result = await api.GET('/incidents/{incidentId}/occupant-context', { headers, params: { path } });
      if (result.data) setOccupants(result.data);
      return result.error?.error.code;
    }, false)}>Check consented occupant details</button>}
    {occupants && <div>
      {occupants.occupants.length ? <ul>{occupants.occupants.map((item, index) => <li key={index}>
        {[item.name, item.phone, item.notes].filter(Boolean).join(' · ')}
      </li>)}</ul> : <p>{occupants.status === 'vault_unavailable' ? 'Identity service unavailable.' :
        occupants.status === 'not_located' ? 'Locate a unit to check consent.' : 'No consented details.'}</p>}
    </div>}
    {!ended && !['reached', 'failed'].includes(incident.status) && (own || !incident.lock) && <form onSubmit={event => {
      event.preventDefault();
      void run(() => assign(label.trim()));
    }}>
      <label>Responder call sign<input value={label} onChange={event => setLabel(event.target.value)} maxLength={40} required /></label>
      <button disabled={busy || !label.trim() || !incident.location || (!hasRoute && !withoutRoute)}>{withoutRoute ? 'Assign without directions' : 'Assign responder'}</button>
    </form>}
    {link && <div className="actions">
      <a href={link} rel="noreferrer" target="_blank">Open latest responder link</a>
      <button onClick={() => void navigator.clipboard.writeText(link).then(() => setStatus('Responder link copied.'))
        .catch(() => setStatus('Open the link and copy it from the address bar.'))}>Copy link</button>
      {'share' in navigator && <button onClick={() => void navigator.share({ title: 'Doorstep dispatch', url: link }).catch(() => {})}>Share link</button>}
    </div>}
    {incident.assignments.length > 0 && <ul>{incident.assignments.map(item => <li key={item.id}>
      {item.responderLabel} · {item.status} · Expires {new Date(item.expiresAt).toLocaleString()}{item.outcome ? ' · ' + item.outcome.replaceAll('_', ' ') : ''}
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
        {!['reached', 'failed'].includes(incident.status) && <button disabled={busy || (!hasRoute && !withoutRoute)} onClick={() =>
          void run(() => assign(item.responderLabel, item.id))
        }>Reissue responder link</button>}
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
    <h4>Timeline</h4>
    <ol>{incident.timeline.map((entry, index) => <li key={entry.at + index}>
      {new Date(entry.at).toLocaleTimeString()} · {entry.kind.replaceAll('_', ' ')}
    </li>)}</ol>
    {status && <p role="status">{status}</p>}
  </section>;
}
