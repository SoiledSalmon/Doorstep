import { useEffect, useMemo, useRef, useState } from 'react';
import { createDoorstepClient } from '@doorstep/shared/api';
import { messageForError } from '@doorstep/shared/errors';
import type { components } from '@doorstep/shared/api-types';
import { DispatchDetail } from '../DispatchDetail';
import { send } from '../lib/rest';

type Incident = components['schemas']['IncidentSummary'];

const STATUS_LABEL: Record<string, string> = {
  open: 'New',
  acknowledged: 'Seen',
  located: 'Located',
  assigned: 'Team sent',
  reached: 'Reached',
  failed: 'Could not reach',
  closed: 'Closed',
  cancelled: 'Cancelled',
};

const SOURCE_LABEL: Record<string, string> = {
  sos: 'Resident SOS',
  resident: 'Resident request',
  call: 'Dispatch call',
  manual: 'Dispatch call',
};

type Row = Omit<Incident, 'source'> & { source: string; publicCode?: string | null };

export function DispatchView({ origin, token, accountId, revision, onChanged }: {
  origin: string; token: string; accountId: string; revision: number; onChanged: () => void;
}) {
  const api = useMemo(() => createDoorstepClient(origin), [origin]);
  const headers = { Authorization: 'Bearer ' + token };
  const [rows, setRows] = useState<Row[]>([]);
  const [selected, setSelected] = useState<string>();
  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState('');
  const [removing, setRemoving] = useState<string>();
  const current = useRef<AbortController>(null);

  async function load(after?: string) {
    current.current?.abort();
    const controller = new AbortController();
    current.current = controller;
    const { signal } = controller;
    setLoading(true);
    try {
      const { data } = await api.GET('/incidents', { signal, headers, params: { query: { cursor: after, limit: 30 } } });
      if (signal.aborted) return;
      if (!data) throw new Error();
      setRows(previous => after
        ? [...previous, ...data.data.filter(item => !previous.some(row => row.id === item.id))]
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
    return () => current.current?.abort();
  }, [origin, token, revision]);

  async function newCall() {
    setLoading(true);
    try {
      const { data, error } = await api.POST('/incidents', {
        headers, params: { header: { 'Idempotency-Key': crypto.randomUUID() } }, body: { source: 'call' },
      });
      if (data) { setSelected(data.id); await load(); onChanged(); }
      else setMessage(messageForError(error?.error?.code));
    } catch {
      setMessage('The server could not confirm the call. Refresh the queue before retrying.');
    } finally {
      setLoading(false);
    }
  }

  async function remove(row: Row) {
    const label = row.publicCode ? `job ${row.publicCode}` : 'this request';
    if (!window.confirm(`Delete ${label}? It leaves the queue and its responder link stops working.`)) return;
    setRemoving(row.id);
    setMessage('');
    try {
      const result = await send(origin, token, 'DELETE', `/incidents/${row.id}`);
      if (!result.ok) { setMessage(messageForError(result.errorCode as never) ?? 'Could not delete that request.'); return; }
      setRows(previous => previous.filter(item => item.id !== row.id));
      setSelected(current => current === row.id ? undefined : current);
      onChanged();
    } catch {
      setMessage('The request could not be deleted. Refresh the queue and try again.');
    } finally {
      setRemoving(undefined);
    }
  }

  const active = rows.filter(row => !['closed', 'cancelled'].includes(row.status));
  const requests = rows.filter(row => row.source === 'resident');
  const calls = rows.filter(row => row.source !== 'resident');

  const renderRow = (row: Row) => (
    <li key={row.id} className="queue-row">
      <button className={`incident${row.source === 'sos' ? ' sos' : row.source === 'resident' ? ' resident' : ''}`}
        aria-pressed={selected === row.id} onClick={() => setSelected(row.id)}>
        <span className="top">
          <strong>{SOURCE_LABEL[row.source] ?? 'Dispatch call'}</strong>
          <span className="time">{new Date(row.createdAt).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</span>
        </span>
        <span className="small muted">
          {row.publicCode && <span className="mono">job {row.publicCode}</span>}
          {row.publicCode && ' · '}
          {STATUS_LABEL[row.status] ?? row.status.replaceAll('_', ' ')}
          {row.code ? ` · ${row.code}` : ''}
          {row.unitNumber ? ` · Unit ${row.unitNumber}` : ''}
        </span>
        {row.source === 'sos' && !row.acknowledged && <span className="badge pending">Needs acknowledgement</span>}
        {row.source === 'resident' && !row.acknowledged && <span className="badge pending">Wants help</span>}
        {!!row.escalationLevel && <span className="badge accent">Escalated</span>}
      </button>
      <button type="button" className="ghost sm queue-delete" disabled={removing === row.id}
        aria-label={`Delete ${row.publicCode ? 'job ' + row.publicCode : 'request'}`}
        onClick={() => void remove(row)}>
        {removing === row.id ? 'Deleting…' : 'Delete'}
      </button>
    </li>
  );

  return (
    <div className="stack">
      <div className="stat-row">
        <div className="stat accent"><div className="n">{active.length}</div><div className="k">Active requests</div></div>
        <div className="stat"><div className="n">{requests.length}</div><div className="k">From residents</div></div>
        <div className="stat"><div className="n">{calls.length}</div><div className="k">Dispatch calls</div></div>
        <div className="stat"><div className="n">{rows.length}</div><div className="k">Loaded in queue</div></div>
      </div>

      <div className="split">
        <div className="card">
          <div className="card-head">
            <div>
              <span className="eyebrow">Live queue</span>
              <h2 style={{ marginTop: '.25rem', marginBottom: 0 }}>Dispatch queue</h2>
            </div>
            <button disabled={loading} onClick={() => void newCall()}>New call</button>
          </div>
          {message && <p className="notice bad" role="status">{message}</p>}
          {loading && !rows.length && <p className="muted small">Loading requests…</p>}
          {!loading && !rows.length && <div className="empty">No requests yet. Residents can ask for help at <a href="/request" className="mono">/request</a>.</div>}

          {requests.length > 0 && (
            <>
              <h3 style={{ margin: '.4rem 0 .5rem' }}>Requests from residents</h3>
              <ul className="list">{requests.map(renderRow)}</ul>
            </>
          )}

          {calls.length > 0 && (
            <>
              <h3 style={{ margin: '1.1rem 0 .5rem' }}>{requests.length ? 'Dispatch calls' : 'Requests'}</h3>
              <ul className="list">{calls.map(renderRow)}</ul>
            </>
          )}

          {cursor && <div className="actions" style={{ marginTop: '.9rem' }}>
            <button className="ghost sm" disabled={loading} onClick={() => void load(cursor)}>Load older</button>
          </div>}
        </div>

        <div className="card">
          {selected
            ? <DispatchDetail key={selected} origin={origin} token={token} accountId={accountId}
                incidentId={selected} revision={revision}
                onChanged={() => { void load(); onChanged(); }}
                onDeleted={() => { setSelected(undefined); setRows(previous => previous.filter(row => row.id !== selected)); onChanged(); }} />
            : <div className="empty">Select a request on the left to locate it, send a team, and record the outcome.</div>}
        </div>
      </div>
    </div>
  );
}
