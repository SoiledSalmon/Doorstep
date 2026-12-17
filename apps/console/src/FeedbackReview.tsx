import { useEffect, useState } from 'react';
import { createDoorstepClient } from '@doorstep/shared/api';
import { messageForError } from '@doorstep/shared/errors';
import type { components } from '@doorstep/shared/api-types';

const statusQuery = { array: { style: 'form', explode: false } } as const;

type Task = components['schemas']['VerificationTask'];
type Report = components['schemas']['Grievance'];
type ErrorCode = components['schemas']['ErrorCode'];

export function FeedbackReview({ origin, token, revision }: { origin: string; token: string; revision: number }) {
  const [tasks, setTasks] = useState<Task[]>([]);
  const [reports, setReports] = useState<Report[]>([]);
  const [tab, setTab] = useState<'tasks' | 'reports'>('tasks');
  const [cursor, setCursor] = useState<string | null>(null);
  const [reload, refresh] = useState(0);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const client = createDoorstepClient(origin);
  const headers = { Authorization: 'Bearer ' + token };

  async function load(signal?: AbortSignal, after?: string) {
    const query = { limit: 25, cursor: after };
    if (tab === 'tasks') {
      const result = await client.GET('/tasks', { signal, headers, querySerializer: statusQuery, params: { query: { ...query, status: ['open', 'assigned'] } } });
      if (signal?.aborted) return;
      if (!result.data) throw new Error();
      setTasks(previous => after ? [...previous, ...result.data!.data.filter(row => !previous.some(item => item.id === row.id))] : result.data!.data);
      setCursor(result.data.nextCursor);
    } else {
      const result = await client.GET('/grievances', { signal, headers, querySerializer: statusQuery, params: { query: { ...query, status: ['received', 'corroborating'] } } });
      if (signal?.aborted) return;
      if (!result.data) throw new Error();
      setReports(previous => after ? [...previous, ...result.data!.data.filter(row => !previous.some(item => item.id === row.id))] : result.data!.data);
      setCursor(result.data.nextCursor);
    }
  }

  useEffect(() => {
    const controller = new AbortController();
    setCursor(null);
    load(controller.signal).catch(() => {
      if (!controller.signal.aborted) setMessage('Could not load field feedback.');
    });
    return () => controller.abort();
  }, [origin, token, tab, revision, reload]);

  async function work(task: () => Promise<ErrorCode | undefined>) {
    setBusy(true);
    setMessage('');
    try {
      const error = await task();
      if (error) setMessage(messageForError(error));
      else refresh(value => value + 1);
    } catch {
      setMessage('The server could not confirm the change. Reload before retrying.');
    } finally {
      setBusy(false);
    }
  }

  async function changePriority(row: Task, value: Task['priority']) {
    const result = await client.PATCH('/tasks/{taskId}', { headers, params: { path: { taskId: row.id } }, body: { priority: value } });
    return result.error?.error?.code;
  }

  async function decide(row: Report, decision: 'confirmed' | 'rejected') {
    return (await client.POST('/grievances/{grievanceId}/decision', {
      headers, params: { path: { grievanceId: row.id }, header: { 'Idempotency-Key': crypto.randomUUID() } },
      body: { decision },
    })).error?.error?.code;
  }

  return <section aria-label="Field feedback">
    <h2>Field feedback</h2>
    <div className="actions">
      <button aria-pressed={tab === 'tasks'} disabled={busy} onClick={() => setTab('tasks')}>Verification tasks</button>
      <button aria-pressed={tab === 'reports'} disabled={busy} onClick={() => setTab('reports')}>Reports</button>
    </div>
    {tab === 'tasks' ? <ul className="review-items">{tasks.map(row => <li key={row.id}>
      <strong>P{row.priority} · {row.reason.replaceAll('_', ' ')}</strong>
      <p>{row.target.type.replaceAll('_', ' ')} {row.target.id ?? ''} · {row.status}</p>
      {row.evidence.length > 0 && <ul>{row.evidence.map(event => <li key={event.id}>
        {event.sourceType.replaceAll('_', ' ')} · weight {event.weight}{event.note && <div>{event.note}</div>}
      </li>)}</ul>}
      <div className="actions">
        <label>Priority
          <select value={row.priority} disabled={busy} onChange={event =>
            void work(() => changePriority(row, Number(event.target.value) as Task['priority']))}>
            {[1, 2, 3, 4].map(value => <option key={value} value={value}>P{value}</option>)}
          </select>
        </label>
        <button disabled={busy} onClick={() => {
          if (window.confirm('Dismiss this verification task?')) void work(async () =>
            (await client.PATCH('/tasks/{taskId}', { headers, params: { path: { taskId: row.id } },
              body: { status: 'dismissed' } })).error?.error?.code);
        }}>Dismiss</button>
      </div>
    </li>)}</ul> : <ul className="review-items">{reports.map(row => <li key={row.id}>
      <strong>{row.category.replaceAll('_', ' ')} · {row.status}</strong>
      <p>{row.source} · Evidence weight {row.weight}</p>
      {row.locationMismatch && <p>Reported position differs from the registered location.</p>}
      {row.text && <p>{row.text}</p>}
      <div className="actions">
        <button disabled={busy} onClick={() => void work(() => decide(row, 'confirmed'))}>Confirm and queue verification</button>
        <button disabled={busy} onClick={() => { if (window.confirm('Reject this report?')) void work(() => decide(row, 'rejected')); }}>Reject report</button>
      </div>
    </li>)}</ul>}
    {cursor && <button disabled={busy} onClick={() => void load(undefined, cursor).catch(() => setMessage('Could not load more records.'))}>Load more</button>}
    {message && <p role="status">{message}</p>}
  </section>;
}
