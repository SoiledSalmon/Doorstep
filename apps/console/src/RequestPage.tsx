import { useState, type FormEvent } from 'react';
import { StandaloneShell } from './Shell';

const KINDS = [
  { value: 'medical', label: 'Medical emergency' },
  { value: 'fire', label: 'Fire' },
  { value: 'security', label: 'Security' },
  { value: 'other', label: 'Something else' },
];

type Position = { lon: number; lat: number; accuracyM: number };

export function RequestPage({ origin }: { origin: string }) {
  const [form, setForm] = useState({ name: '', buildingCode: '', phone: '', kind: 'medical', note: '' });
  const [position, setPosition] = useState<Position>();
  const [locating, setLocating] = useState(false);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState('');
  const [reference, setReference] = useState('');

  const set = (key: keyof typeof form, value: string) =>
    setForm(current => ({ ...current, [key]: value }));

  function locate() {
    if (!('geolocation' in navigator)) { setStatus('This browser cannot read a location.'); return; }
    if (!window.isSecureContext) { setStatus('Location needs a secure page (https://).'); return; }
    setLocating(true);
    setStatus('');
    navigator.geolocation.getCurrentPosition(
      fix => {
        setPosition({
          lon: Number(fix.coords.longitude.toFixed(6)),
          lat: Number(fix.coords.latitude.toFixed(6)),
          accuracyM: Math.round(fix.coords.accuracy),
        });
        setLocating(false);
      },
      () => { setLocating(false); setStatus('Could not get a location. Move into the open and try again.'); },
      { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 },
    );
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!form.name.trim() || !form.phone.trim()) { setStatus('Add your name and a phone number.'); return; }
    setBusy(true);
    setStatus('');
    try {
      const response = await fetch(origin.replace(/\/+$/, '') + '/api/v1/public/requests', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Idempotency-Key': crypto.randomUUID() },
        body: JSON.stringify({
          name: form.name.trim(),
          phone: form.phone.trim(),
          buildingCode: form.buildingCode.trim() || undefined,
          kind: form.kind,
          note: form.note.trim() || undefined,
          position: position ? { ...position, capturedAt: new Date().toISOString() } : undefined,
        }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        setStatus(data?.error?.message || 'Could not send the request. Try again.');
        return;
      }
      setReference(String(data.reference ?? ''));
    } catch {
      setStatus('Could not reach the dispatch desk. Try again.');
    } finally {
      setBusy(false);
    }
  }

  if (reference) {
    return (
      <StandaloneShell tag="Request help" activeHref="/request">
        <main className="public-page">
          <span className="eyebrow">Request sent</span>
          <h1>Help is on the way</h1>
          <p className="muted">Your request reached the dispatch desk. Quote this reference if you call again.</p>
          <div style={{ display: 'grid', gap: '.45rem' }}>
            <span className="small muted">Your reference</span>
            <span className="stamp" style={{ justifySelf: 'start', fontSize: '1.6rem', letterSpacing: '.14em' }}>{reference}</span>
          </div>
          <p className="small muted">Keep your phone with you. A responder will follow up on the number you gave.</p>
          <div className="actions">
            <button type="button" className="ghost" onClick={() => { setReference(''); setPosition(undefined);
              setForm({ name: '', buildingCode: '', phone: '', kind: 'medical', note: '' }); }}>
              Send another request
            </button>
          </div>
        </main>
      </StandaloneShell>
    );
  }

  return (
    <StandaloneShell tag="Request help" activeHref="/request">
      <main className="public-page">
        <span className="eyebrow">Resident SOS · no sign-in needed</span>
        <h1>Request help</h1>
        <p className="muted">Tell the dispatch desk where you are and what has happened. No account needed.</p>
        <form onSubmit={submit}>
          <label>Your name
            <input value={form.name} maxLength={80} required autoComplete="name"
              onChange={event => set('name', event.target.value)} />
          </label>
          <label>Phone number
            <input value={form.phone} maxLength={20} required inputMode="tel" autoComplete="tel"
              onChange={event => set('phone', event.target.value)} />
          </label>
          <label>What is happening
            <select value={form.kind} onChange={event => set('kind', event.target.value)}>
              {KINDS.map(kind => <option key={kind.value} value={kind.value}>{kind.label}</option>)}
            </select>
          </label>
          <label>Building code and unit (optional)
            <input value={form.buildingCode} maxLength={40} placeholder="RV-2GK9-9 / 2"
              onChange={event => set('buildingCode', event.target.value)} />
            <span className="small muted">If you don't know the code, attach your location below.</span>
          </label>
          <label>Anything else (optional)
            <textarea value={form.note} maxLength={400} rows={3}
              onChange={event => set('note', event.target.value)} />
          </label>
          <div className="actions">
            <button type="button" className="ghost" disabled={locating} onClick={locate}>
              {locating ? 'Finding you…' : position ? 'Location attached' : 'Attach my location'}
            </button>
            {position && (
              <span className="badge confirmed">
                Within {Math.round(position.accuracyM)} m
              </span>
            )}
          </div>
          <div className="actions">
            <button type="submit" disabled={busy}>{busy ? 'Sending…' : 'Send request'}</button>
          </div>
          {status && <p className="notice bad" role="status">{status}</p>}
        </form>
        <p className="small muted" style={{ marginBottom: 0 }}>
          Not an emergency? <a href="/report">Report a problem with a building</a> instead · <a href="/">Back to website</a>
        </p>
      </main>
    </StandaloneShell>
  );
}
