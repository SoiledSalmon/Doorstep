import { useEffect, useRef, useState } from 'react';
import { createDoorstepClient } from '@doorstep/shared/api';
import type { components } from '@doorstep/shared/api-types';

type Incident = components['schemas']['IncidentSummary'];

export function DispatchQueue({ origin, token, revision }: { origin: string; token: string; revision: number }) {
  const [rows, setRows] = useState<Incident[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [message, setMessage] = useState('');
  const [loading, setLoading] = useState(false);
  const api = createDoorstepClient(origin);
  const currentRequest = useRef<AbortController>(null);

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

  return (
    <section aria-label="Dispatch queue">
      <h2>Dispatch queue</h2>
      {message && <p role="status">{message}</p>}
      {loading && !rows.length && <p role="status">Loading incidents…</p>}
      {!loading && !message && !rows.length && <p>No incidents.</p>}
      <ul className="review-list">{rows.map(row => <li key={row.id}>
        <strong>{row.source === 'sos' ? 'SOS' : 'Dispatch call'} · {row.status.replaceAll('_', ' ')}</strong>
        {' · '}{new Date(row.createdAt).toLocaleString()}
        {row.code && <div>{row.code}{row.unitNumber ? ' · Unit ' + row.unitNumber : ''}</div>}
        {!row.acknowledged && row.source === 'sos' && <div>Awaiting acknowledgement</div>}
        {row.flags.includes('position_unavailable') && <div>Device GPS unavailable</div>}
        {row.flags.includes('registered_location_retired') && <div>Registered location retired</div>}
        <small>{row.id}</small>
      </li>)}</ul>
      {cursor && <button disabled={loading} onClick={() => void load(cursor)}>Load older incidents</button>}
    </section>
  );
}
