import { useEffect, useState, type FormEvent } from 'react';
import { QrCode } from './QrCode';
import { createDoorstepClient } from '@doorstep/shared/api';
import { messageForError } from '@doorstep/shared/errors';
import type { components, operations } from '@doorstep/shared/api-types';

type Schema = components['schemas'];
type PhotoReason = operations['removePhoto']['parameters']['query']['reason'];
type Decision = 'apply' | 'keep_current' | 'dismiss';
const display = (value: unknown) => value == null ? '—' : typeof value === 'object' ? JSON.stringify(value) : String(value);
const intent = () => ({ 'Idempotency-Key': crypto.randomUUID() });

export function RegistryReview({ origin, token, revision }: { origin: string; token: string; revision: number }) {
  const api = createDoorstepClient(origin);
  const headers = { Authorization: 'Bearer ' + token };
  const [edits, setEdits] = useState<Schema['EditReview'][]>([]);
  const [editCursor, setEditCursor] = useState<string | null>(null);
  const [scope, setScope] = useState<'open' | 'resolved'>('open');
  const [refresh, setRefresh] = useState(0);
  const [query, setQuery] = useState('');
  const [matches, setMatches] = useState<Schema['StructureSearchHit'][]>([]);
  const [selected, select] = useState<Schema['StructureDetail']>();
  const [history, setHistory] = useState<Schema['FieldChange'][]>([]);
  const [services, setServices] = useState<Schema['ServiceRecord'][]>([]);
  const [card, setCard] = useState<Schema['CodeCard']>();
  const [retirementReason, setRetirementReason] = useState<'demolished' | 'departed' | 'other'>('demolished');
  const [preview, setPreview] = useState<{ id: string; url: string }>();
  const [photoReason, setPhotoReason] = useState<PhotoReason>('face');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);

  async function loadEdits(signal?: AbortSignal, cursor?: string) {
    const { data } = await api.GET('/review/edits', { headers, signal, params: { query: { state: scope, cursor, limit: 20 } } });
    if (signal?.aborted) return;
    if (!data) throw new Error('Could not load edit reviews.');
    setEdits(items => cursor ? [...items, ...data.data.filter(row => !items.some(item => row.id === item.id))] : data.data);
    setEditCursor(data.nextCursor);
  }

  useEffect(() => {
    const controller = new AbortController();
    loadEdits(controller.signal).catch(() => {
      if (!controller.signal.aborted) setMessage('Could not load edit reviews.');
    });
    return () => controller.abort();
  }, [origin, token, revision, scope, refresh]);

  useEffect(() => () => { if (preview) URL.revokeObjectURL(preview.url); }, [preview]);

  async function run(work: () => Promise<void>) {
    setBusy(true);
    setMessage('');
    try { await work(); }
    catch { setMessage('The server could not confirm the request. Reload before retrying.'); }
    finally { setBusy(false); }
  }

  async function open(structureId: string) {
    const params = { path: { structureId } };
    const rows = await Promise.all([
      api.GET('/structures/{structureId}', { headers, params }),
      api.GET('/structures/{structureId}/history', { headers, params }),
      api.GET('/structures/{structureId}/service-records', { headers, params }),
    ]);
    const [structure, changes, measurements] = rows;
    if (!structure.data || !changes.data || !measurements.data) { setMessage('Could not open the registry record.'); return; }
    select(structure.data);
    setHistory(changes.data.data);
    setServices(measurements.data);
    setCard(undefined);
    setPreview(undefined);
  }

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void run(async () => {
      const { data, error } = await api.GET('/structures', { headers, params: { query: { q: query.trim() || undefined, limit: 25 } } });
      if (data) { setMatches(data.data); if (!data.data.length) setMessage('No matching structures.'); }
      else setMessage(messageForError(error?.error?.code));
    });
  }

  async function decide(row: Schema['EditReview'], decision: Decision) {
    const { data, error } = await api.POST('/review/edits/{editReviewId}/decision', {
      headers, params: { path: { editReviewId: row.id }, header: intent() }, body: { decision },
    });
    if (!data) { setMessage(messageForError(error?.error?.code)); return; }
    setRefresh(value => value + 1);
    if (selected?.id === row.structureId) await open(row.structureId);
  }

  async function retire(structureId: string) {
    const { data, error } = await api.POST('/structures/{structureId}/retirement', {
      headers, params: { path: { structureId }, header: intent() }, body: { reason: retirementReason },
    });
    if (!data) { setMessage(messageForError(error?.error?.code)); return; }
    await open(structureId);
    setMessage(data.warnedIncidentIds.length
      ? 'Structure retired. Open incidents were notified.' : 'Structure retired.');
  }

  async function openPhoto(photoId: string) {
    const { data, response } = await api.GET('/photos/{photoId}', {
      headers, params: { path: { photoId }, query: { variant: 'thumbnail' } }, parseAs: 'blob',
    });
    if (!data || !response.ok) { setMessage('This photo is unavailable.'); return; }
    setPreview({ id: photoId, url: URL.createObjectURL(data) });
  }

  async function removePhoto(structureId: string, photoId: string) {
    const { response } = await api.DELETE('/photos/{photoId}', {
      headers, params: { path: { photoId }, query: { reason: photoReason } },
    });
    if (response.status !== 204) { setMessage('The photo could not be removed.'); return; }
    await open(structureId);
    setMessage('Photo removed.');
  }

  return <section aria-label="Registry">
    <h2>Registry</h2>
    <form onSubmit={search}>
      <label>Landmark or colour<input value={query} onChange={event => setQuery(event.target.value)} /></label>
      <button disabled={busy}>Find structures</button>
    </form>
    {matches.length > 0 && <ul>{matches.map(row => <li key={row.id}>
      <button disabled={busy} onClick={() => void run(() => open(row.id))}>{row.landmarkName ?? row.code ?? row.id}</button>
    </li>)}</ul>}
    <h3>Edit reviews</h3>
    <label>State<select value={scope} onChange={event => setScope(event.target.value === 'resolved' ? 'resolved' : 'open')}>
      <option value="open">Open</option><option value="resolved">Resolved</option>
    </select></label>
    <ul>{edits.map(row => <li key={row.id}>
      <p>{row.kind.replaceAll('_', ' ')} · {row.field}</p>
      <dl><dt>Proposed</dt><dd>{display(row.proposedValue)}</dd><dt>Current at submission</dt><dd>{display(row.currentValue)}</dd></dl>
      <div className="actions">
        <button disabled={busy} onClick={() => void run(() => open(row.structureId))}>Open structure</button>
        {row.state === 'open' && (['apply', 'keep_current', 'dismiss'] as const).filter(value =>
          row.kind !== 'edit_on_retired' || value !== 'apply').map(value => <button key={value} disabled={busy}
            onClick={() => void run(() => decide(row, value))}>{value.replaceAll('_', ' ')}</button>)}
      </div>
    </li>)}</ul>
    {editCursor && <button disabled={busy} onClick={() => void run(() => loadEdits(undefined, editCursor))}>More edit reviews</button>}
    {selected && <section aria-label="Structure details">
      <h3>{selected.landmarkName ?? selected.code ?? 'Structure'}</h3>
      <p>{selected.status} · {selected.code ?? 'Code pending'}</p>
      {selected.status !== 'retired' && <div className="actions">
        <label>Retirement reason<select value={retirementReason} onChange={event =>
          setRetirementReason(event.target.value as typeof retirementReason)}>
          <option value="demolished">Demolished</option><option value="departed">Departed</option><option value="other">Other</option>
        </select></label>
        <button disabled={busy} onClick={() => {
          if (window.confirm('Retire this structure and unbind its residents?')) void run(() => retire(selected.id));
        }}>Retire structure</button>
      </div>}
      {selected.code && selected.status === 'confirmed' && selected.units.filter(unit => unit.status === 'active').map(unit =>
        <button key={unit.id} disabled={busy} onClick={() => void run(async () => {
          const { data, error } = await api.GET('/units/{unitId}/code-card', { headers, params: { path: { unitId: unit.id } } });
          if (data) setCard(data); else setMessage(messageForError(error?.error?.code));
        })}>Show code card for unit {unit.number}</button>)}
      {card && <section className="unit-code-card" aria-label="Printable code card">
        <h4>{card.code} · Unit {card.unitNumber}</h4>
        {card.unitLabel && <p>{card.unitLabel}</p>}
        <p>{card.spokenForm}</p>
        <QrCode value={card.qrPayload} label="QR code for this unit" />
        <button onClick={() => window.print()}>Print code card</button>
      </section>}
      {selected.photoIds.length > 0 && <section aria-label="Registry photos">
        <h4>Photos</h4>
        <div className="actions">{selected.photoIds.map((photoId, index) => <button key={photoId} disabled={busy}
          onClick={() => void run(() => openPhoto(photoId))}>View photo {index + 1}</button>)}</div>
        {preview && <>
          <img src={preview.url} alt="Registry photo thumbnail" />
          <label>Removal reason<select value={photoReason} onChange={event => setPhotoReason(event.target.value as PhotoReason)}>
            <option value="face">Face</option><option value="person">Person</option>
            <option value="private_interior">Private interior</option><option value="other">Other</option>
          </select></label>
          <button disabled={busy} onClick={() => {
            if (window.confirm('Permanently remove this photo and its thumbnail?')) {
              void run(() => removePhoto(selected.id, preview.id));
            }
          }}>Remove photo</button>
        </>}
      </section>}
      <h4>Field history</h4>
      <ul>{history.map((row, index) => <li key={row.at + row.field + index}>
        {row.field} · {display(row.previousValue)} → {display(row.value)} · {row.outcome.replaceAll('_', ' ')}
      </li>)}</ul>
      <h4>Service records</h4>
      <ul>{services.map(row => <li key={row.id}>{row.type} · {row.source}
        {row.supplyHours != null && ' · ' + row.supplyHours + ' hours'} · {row.status}</li>)}</ul>
    </section>}
    {message && <p role="status">{message}</p>}
  </section>;
}