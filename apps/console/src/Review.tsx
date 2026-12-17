import { useEffect, useState } from 'react';
import { createDoorstepClient } from '@doorstep/shared/api';
import { messageForError } from '@doorstep/shared/errors';
import type { components } from '@doorstep/shared/api-types';

type Item = components['schemas']['ReviewItem'];
type Candidate = components['schemas']['DuplicateCandidateDetail'];

const structureName = (structure: components['schemas']['Structure']) =>
  structure.landmarkName || structure.code || 'Building ' + structure.id.slice(-8);

export function Review({ origin, token, revision }: { origin: string; token: string; revision: number }) {
  const [lane, setLane] = useState<'clear' | 'duplicate'>('clear');
  const [deferred, setDeferred] = useState(false);
  const [items, setItems] = useState<Item[]>([]);
  const [selection, select] = useState<string[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [candidate, setCandidate] = useState<Candidate>();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [reloaded, reload] = useState(0);
  const api = createDoorstepClient(origin);
  const headers = { Authorization: 'Bearer ' + token };

  async function load(signal?: AbortSignal, after?: string) {
    const { data } = await api.GET('/review/items', {
      headers, signal, params: { query: { lane, cursor: after, state: deferred ? 'deferred' : 'open', limit: 20 } },
    });
    if (signal?.aborted) return;
    if (!data) {
      setMessage('The review request could not be completed. Reload and try again.');
      return;
    }
    setItems(previous => after ? [...previous, ...data.data] : data.data);
    setCursor(data.nextCursor);
  }

  useEffect(() => {
    const controller = new AbortController();
    select([]);
    setItems([]);
    setCursor(null);
    load(controller.signal).catch(() => {
      if (!controller.signal.aborted) setMessage('Could not load review items.');
    });
    return () => controller.abort();
  }, [origin, token, lane, deferred, revision, reloaded]);

  async function action(work: () => Promise<void>) {
    setBusy(true);
    setMessage('');
    try {
      await work();
    } catch {
      setMessage('The review request was interrupted. Reload the item before trying again.');
    } finally {
      setBusy(false);
    }
  }

  async function approve() {
    const rows = items.filter(item => selection.includes(item.structure.id) && !item.capturedByMe);
    if (!rows.length) return;
    const { data } = await api.POST('/review/approvals', {
      headers, params: { header: { 'Idempotency-Key': crypto.randomUUID() } },
      body: { items: rows.map(({ structure }) => ({ structureId: structure.id, version: structure.version })) },
    });
    if (!data) {
      setMessage('The review request could not be completed. Reload and try again.');
      return;
    }
    setMessage(data.results.map(result => result.status === 'issued'
      ? 'Issued ' + result.code : messageForError(result.error?.error.code)).join(' '));
    reload(value => value + 1);
  }

  async function openCandidate(candidateId: string) {
    const { data, error } = await api.GET('/review/duplicates/{candidateId}', { headers, params: { path: { candidateId } } });
    if (data) setCandidate(data);
    else setMessage(messageForError(error?.error?.code));
  }

  async function decide(decision: 'distinct' | 'defer' | 'merge', survivorId?: string) {
    if (!candidate) return;
    const { data, error } = await api.POST('/review/duplicates/{candidateId}/decision', {
      headers, params: { path: { candidateId: candidate.id }, header: { 'Idempotency-Key': crypto.randomUUID() } },
      body: { decision, version: candidate.version, survivorId },
    });
    if (!data) {
      setMessage(messageForError(error?.error?.code));
      return;
    }
    setMessage(decision === 'merge' ? 'Captures merged.' : decision === 'distinct' ? 'Captures marked as separate.' : 'Decision deferred.');
    setCandidate(undefined);
    reload(value => value + 1);
  }

  return <section aria-labelledby="review-heading">
    <h2 id="review-heading">Structure review</h2>
    <div className="actions">
      <button aria-pressed={lane === 'clear'} onClick={() => { setLane('clear'); setDeferred(false); setCandidate(undefined); }}>Clear lane</button>
      <button aria-pressed={lane === 'duplicate' && !deferred} onClick={() => { setLane('duplicate'); setDeferred(false); setCandidate(undefined); }}>Possible duplicates</button>
      <button aria-pressed={deferred} onClick={() => { setLane('duplicate'); setDeferred(true); setCandidate(undefined); }}>Deferred</button>
    </div>
    {!items.length && <p>No items in this lane.</p>}
    {items.length > 0 && <ul className="review-items">
      {items.map(item => <li key={item.structure.id}>
        {lane === 'clear' ? <label>
          <input type="checkbox" disabled={busy || item.capturedByMe} checked={selection.includes(item.structure.id)}
            onChange={event => select(event.target.checked ? [...selection, item.structure.id] : selection.filter(id => id !== item.structure.id))} />
          {structureName(item.structure)}{item.capturedByMe ? ' (your capture)' : ''}
        </label> : <>
          <strong>{structureName(item.structure)}</strong>
          <div className="actions">{item.duplicateCandidateIds.map((id, index) =>
            <button key={id} disabled={busy} onClick={() => void action(() => openCandidate(id))}>
              Compare{item.duplicateCandidateIds.length > 1 ? ' ' + (index + 1) : ''}
            </button>)}</div>
        </>}
      </li>)}
    </ul>}
    {lane === 'clear' && <button disabled={busy || !selection.length} onClick={() => void action(approve)}>Approve selected</button>}
    {cursor && <button disabled={busy} onClick={() => void action(() => load(undefined, cursor))}>Load more</button>}
    {candidate && <section aria-labelledby="compare-heading">
      <h3 id="compare-heading">Compare captures</h3>
      <p>{candidate.signals.map(signal => signal.kind.replaceAll('_', ' ') + ': ' + signal.value + (signal.unit ? ' ' + signal.unit : '')).join(' · ')}</p>
      <div className="actions">
        <button disabled={busy} onClick={() => void action(() => decide('distinct'))}>Keep separate</button>
        <button disabled={busy} onClick={() => void action(() => decide('defer'))}>Defer</button>
      </div>
      <div className="capture-comparison">
        {[candidate.structureA, candidate.structureB].map(structure => <article key={structure.id}>
          <h4>{structureName(structure)}</h4>
          <p>Record <code>{structure.id}</code></p>
          <p>{structure.centroid.coordinates.map(value => value.toFixed(5)).join(', ')}</p>
          <button disabled={busy} onClick={() => {
            if (window.confirm('Merge the two captures and keep ' + structureName(structure) + ' (' + structure.id + ')?')) {
              void action(() => decide('merge', structure.id));
            }
          }}>Merge into {structureName(structure)} · {structure.id.slice(-8)}</button>
        </article>)}
      </div>
    </section>}
    {message && <p role="status">{message}</p>}
  </section>;
}
