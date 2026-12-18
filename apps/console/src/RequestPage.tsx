import { useEffect, useRef, useState, type FormEvent } from 'react';
import { StandaloneShell } from './Shell';
import { MapCanvas, type MapBuilding } from './views/MapCanvas';
import { rankBuildings } from './lib/footprint';

const KINDS = [
  { value: 'medical', label: 'Medical emergency' },
  { value: 'fire', label: 'Fire' },
  { value: 'security', label: 'Security' },
  { value: 'other', label: 'Something else' },
];

type Position = { lon: number; lat: number; accuracyM: number; capturedAt: string };
type Building = MapBuilding & { code: string };

export function RequestPage({ origin }: { origin: string }) {
  const [form, setForm] = useState({ name: '', buildingCode: '', phone: '', kind: 'medical', note: '' });
  const [position, setPosition] = useState<Position>();
  const [locating, setLocating] = useState(false);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState('');
  const [reference, setReference] = useState('');
  const [buildings, setBuildings] = useState<Building[]>();
  const [showMap, setShowMap] = useState(false);
  const [choice, setChoice] = useState<Building>();
  const [confirmed, setConfirmed] = useState<Building>();
  const [skip, setSkip] = useState(false);
  const stop = useRef(() => {});
  const match = position && rankBuildings(buildings ?? [], position);
  const candidate = choice ?? match?.nearest;
  const review = !skip && !confirmed && !form.buildingCode.trim() && !!position;
  const replacing = showMap && !!form.buildingCode.trim() && choice && choice.code !== form.buildingCode.trim();

  useEffect(() => {
    const controller = new AbortController();
    fetch(origin.replace(/\/+$/, '') + '/api/v1/public/campus-buildings', { signal: controller.signal })
      .then(response => response.ok ? response.json() : [])
      .then(rows => { if (!controller.signal.aborted) setBuildings(Array.isArray(rows)
        ? rows.sort((a, b) => (a.landmarkName || a.code).localeCompare(b.landmarkName || b.code)) : []); })
      .catch(() => { if (!controller.signal.aborted) setBuildings([]); });
    return () => { controller.abort(); stop.current(); };
  }, [origin]);

  const set = (key: keyof typeof form, value: string) =>
    setForm(current => ({ ...current, [key]: value }));

  function locate() {
    if (!('geolocation' in navigator)) { setStatus('This browser cannot read a location.'); return; }
    if (!window.isSecureContext) { setStatus('Location needs a secure page (https://).'); return; }
    stop.current();
    setPosition(undefined);
    setChoice(undefined);
    setSkip(false);
    setLocating(true);
    setStatus('');
    let active = true;
    let best = Infinity;
    const watch = navigator.geolocation.watchPosition(
      fix => {
        if (!active || fix.coords.accuracy >= best) return;
        best = fix.coords.accuracy;
        setPosition({
          lon: fix.coords.longitude, lat: fix.coords.latitude, accuracyM: best,
          capturedAt: new Date(fix.timestamp).toISOString(),
        });
        if (best <= 3) stop.current();
      },
      () => { if (active) stop.current(); },
      { enableHighAccuracy: true, timeout: 10000, maximumAge: 0 },
    );
    const timer = window.setTimeout(() => stop.current(), 10000);
    stop.current = () => {
      active = false;
      navigator.geolocation.clearWatch(watch);
      window.clearTimeout(timer);
      setLocating(false);
      if (!Number.isFinite(best)) setStatus('No GPS fix. Choose a building or send without GPS.');
      stop.current = () => {};
    };
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!form.name.trim() || !form.phone.trim()) { setStatus('Add your name and a phone number.'); return; }
    stop.current();
    setBusy(true);
    setStatus('');
    try {
      const response = await fetch(origin.replace(/\/+$/, '') + '/api/v1/public/requests', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Idempotency-Key': crypto.randomUUID() },
        body: JSON.stringify({
          name: form.name.trim(),
          phone: form.phone.trim(),
          buildingCode: replacing ? undefined : form.buildingCode.trim() || undefined,
          kind: form.kind,
          note: form.note.trim() || undefined,
          position,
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
              setShowMap(false); setChoice(undefined); setConfirmed(undefined); setSkip(false);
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
              onChange={event => { setConfirmed(undefined); set('buildingCode', event.target.value); }} />
            <span className="small muted">If you don't know the code, attach your location below.</span>
          </label>
          <label>Anything else (optional)
            <textarea value={form.note} maxLength={400} rows={3}
              onChange={event => set('note', event.target.value)} />
          </label>
          <div className="actions">
            <button type="button" className="ghost" disabled={locating || busy} onClick={locate}>
              {locating ? position ? 'Refining GPS…' : 'Finding you…' : position ? 'Retry GPS' : 'Attach my location'}
            </button>
            {position && (
              <span className="badge confirmed">
                GPS ±{Math.ceil(position.accuracyM)} m
              </span>
            )}
          </div>
          {confirmed && !showMap && <p className="notice" role="status">
            Confirmed: {confirmed.landmarkName} · {confirmed.code}
          </p>}
          {(review || showMap) && <section className="detail-block" aria-label="Confirm your building">
            <div aria-live="polite">
              {!buildings ? <p>Loading the RVCE map…</p> : !buildings.length ?
                <p>Map unavailable. Enter a code above or send without one.</p> :
                candidate ? <>
                  <h3>Are you at {candidate.landmarkName || candidate.code}?</h3>
                  <span className="stamp">{candidate.code}</span>
                  {!choice && <p className="small muted">{match?.confidence === 'inside'
                    ? 'Your GPS estimate fits within this building.'
                    : match?.confidence === 'ambiguous' ? 'GPS overlaps several buildings. Check the map if unsure.'
                    : 'This is the closest outline. Check the building before confirming.'}</p>}
                </> : <p>{position ? 'No mapped RVCE building within 100 m.' : 'Choose your building on the RVCE map.'}</p>}
            </div>
            {showMap && !!buildings?.length && <>
              <div className="map-frame request-map">
                <MapCanvas zones={[]} structures={buildings} accessPoints={[]} edges={[]} filter="confirmed"
                  pin={match?.nearest ? position : undefined} selectedId={candidate?.id}
                  onSelect={building => { stop.current(); setChoice(building); }} />
              </div>
              <a className="small muted" href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">© OpenStreetMap contributors</a>
              <label>RVCE building
                <select value={candidate?.id ?? ''} onChange={event => {
                  stop.current(); setChoice(buildings.find(item => item.id === event.target.value));
                }}>
                  <option disabled value="">Select a building</option>
                  {buildings.map(item => <option key={item.id} value={item.id}>{item.landmarkName} · {item.code}</option>)}
                </select>
              </label>
            </>}
            <div className="actions">
              {candidate && <button type="button" onClick={() => {
                stop.current(); setStatus(''); setConfirmed(candidate); setChoice(undefined);
                set('buildingCode', candidate.code); setShowMap(false);
              }}>Yes, I’m here</button>}
              {!showMap && !!buildings?.length && <button className="ghost" type="button" onClick={() => setShowMap(true)}>
                {candidate ? 'Choose another building' : 'Choose on map'}
              </button>}
              <button type="button" className="ghost" onClick={() => {
                setSkip(true); setShowMap(false); setChoice(undefined);
              }}>{form.buildingCode.trim() ? 'Keep entered code' : 'Skip confirmation'}</button>
            </div>
          </section>}
          {!review && !showMap && !!buildings?.length && <button type="button" className="ghost"
            onClick={() => { setChoice(confirmed); setShowMap(true); }}>
            {confirmed ? 'Change building' : 'Choose on RVCE map'}
          </button>}
          <div className="actions">
            <button type="submit" disabled={busy}>{busy ? 'Sending…' : replacing || review || (showMap && !form.buildingCode.trim())
              ? 'Send without confirming building' : 'Send request'}</button>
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
