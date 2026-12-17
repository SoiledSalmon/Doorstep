import { useEffect, useRef, useState } from 'react';
import { createDoorstepClient } from '@doorstep/shared/api';
import { DispatchDetail } from './DispatchDetail';
import { messageForError } from '@doorstep/shared/errors';
import type { components } from '@doorstep/shared/api-types';

type Incident = components['schemas']['IncidentSummary'];

export function DispatchQueue({ origin, token, accountId, revision }: { origin: string; token: string; accountId: string; revision: number }) {
  const [selected, select] = useState<string>();
  const [rows, setRows] = useState<Incident[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [message, setMessage] = useState('');
  const [loading, setLoading] = useState(false);
  const api = createDoorstepClient(origin);
  const currentRequest = useRef<AbortController>(null);
  const back = useRef<HTMLButtonElement>(null);

  async function load(after?: string) {
    currentRequest.current?.abort();
    const controller = new AbortController();
    currentRequest.current = controller;
    const { signal } = controller;
    setLoading(true);
    try {
      const { data } = await api.GET('/incidents', {
        signal, headers: { Authorization: 'Bearer ' + token }, params: { query: { cursor: after, limit: 30 } },
      });
      if (signal.aborted) return;
      if (!data) throw new Error();
      setRows(previous => after
        ? [...previous, ...data.data.filter(item => !previous.some(incident => incident.id === item.id))]
        : data.data);
      setCursor(data.nextCursor);
      setMessage('');
    } catch {
      if (!signal.aborted) setMessage('Could not load the dispatch queue.');
    } finally {
      if (!signal.aborted) setLoading(false);
    }
  }

  useEffect(() => {
    void load();
    return () => currentRequest.current?.abort();
  }, [origin, token, revision]);
  useEffect(() => {
    if (selected && matchMedia('(max-width: 42rem)').matches) back.current?.focus();
  }, [selected]);

  async function newCall() {
    setLoading(true);
    try {
      const { data, error } = await api.POST('/incidents', {
        headers: { Authorization: 'Bearer ' + token },
        params: { header: { 'Idempotency-Key': crypto.randomUUID() } }, body: { source: 'call' },
      });
      if (data) {
        select(data.id);
        await load();
      } else setMessage(messageForError(error?.error?.code));
    } catch {
      setMessage('The server could not confirm the call. Refresh the queue before retrying.');
    } finally {
      setLoading(false);
    }
  }

  return (
    <section aria-label="Dispatch queue">
      <div className="dispatch-heading">
        <h2>Dispatch queue</h2>
        <button disabled={loading} onClick={() => void newCall()}>New call</button>
      </div>
      <div className="dispatch-columns" data-selected={Boolean(selected)}>
      <div className="dispatch-list">
      {message && <p role="status">{message}</p>}
      {loading && !rows.length && <p role="status">Loading incidents…</p>}
      {!loading && !message && !rows.length && <p>No incidents.</p>}
      <ul className="review-list">{rows.map(row => <li key={row.id} className={row.escalationLevel ? "dispatch-escalated" : undefined}>
        <strong>{row.source === 'sos' ? 'SOS' : 'Dispatch call'} · {row.status.replaceAll('_', ' ')}</strong>
        {' · '}{new Date(row.createdAt).toLocaleString()}
        {row.code && <div>{row.code}{row.unitNumber ? ' · Unit ' + row.unitNumber : ''}</div>}
        {!!row.escalationLevel && <p role="status">Escalation {row.escalationLevel}</p>}
        {!row.acknowledged && row.source === 'sos' && <div>Awaiting acknowledgement</div>}
        {row.flags.includes('position_unavailable') && <div>Device GPS unavailable</div>}
        {row.flags.includes('registered_location_retired') && <div>Registered location retired</div>}
        <button id={'incident-' + row.id} aria-pressed={selected === row.id} onClick={() => select(row.id)}>Open incident</button>
      </li>)}</ul>
      {cursor && <button disabled={loading} onClick={() => void load(cursor)}>Load older incidents</button>}
      </div>
      {selected && <div className="dispatch-focus">
        <button ref={back} className="staff-secondary" onClick={() => { select(undefined); requestAnimationFrame(() => document.getElementById('incident-' + selected)?.focus()); }}>Back to queue</button>
      {selected && <DispatchDetail key={selected} origin={origin} token={token} accountId={accountId}
        incidentId={selected} revision={revision} onChanged={() => void load()} />}
      </div>}
      </div>
    </section>
  );
}
