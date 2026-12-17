import { useState } from 'react';
import { Reveal } from '../components/Reveal';
import { coded, ROUTES } from '../lib/world';

const unit = coded[1]; const unitRoute = ROUTES.get(unit.id)!;

const scopes = [['name', 'Name to dispatch', 'So the responder can call out for someone.', 'A. Resident (made-up persona)'], ['phone', 'Phone to dispatch', 'So they can be reached on the way.', '+91 00000 00000 (made up)'], ['notes', 'Access and medical notes', 'Things that change how responders arrive.', 'Uses a walking frame (made up)']] as const;
type Key = typeof scopes[number][0];

export default function Privacy() {
  const [on, setOn] = useState<Record<Key, boolean>>({ name: false, phone: false, notes: false });
  const [down, setDown] = useState(false);
  const [log, setLog] = useState<{ t: string; ok: boolean }[]>([]);
  const stamp = () => new Date().toLocaleTimeString([], { hour12: false });
  const ask = (next: Record<Key, boolean>, outage = down) => {
    const granted = Object.entries(next).filter(([, v]) => v).map(([k]) => k);
    setLog(l => [...l.slice(-4), { t: `${stamp()}  dispatch asked the vault about unit 2`, ok: false }, { t: outage ? `${stamp()}  vault unreachable, dispatch continues` : `${stamp()}  answered: ${granted.length ? granted.join(', ') : 'nothing'}`, ok: true }]);
  };
  const flip = (k: Key) => { const n = { ...on, [k]: !on[k] }; setOn(n); ask(n); };
  return (
    <div className="page">
      <section className="phead wrap"><span className="eyebrow">Privacy</span><h1>No consent, no occupant details.</h1><p className="lead">Locations live in one database. Identity lives in another, with separate keys. A resident chooses, scope by scope, what a dispatcher may see, and can take it back.</p></section>
      <section className="section--tight"><div className="wrap consent">
        <Reveal>
          <h3 style={{ marginBottom: 8 }}>What the resident allows</h3><p className="muted" style={{ marginBottom: 16 }}>Captured by a mapper, with the resident present. Flip a switch to see what changes.</p>
          {scopes.map(([k, t, d]) => <div className="toggle" key={k}><div><b>{t}</b><span>{d}</span></div><button role="switch" aria-checked={on[k]} aria-label={t} className="sw" onClick={() => flip(k)} /></div>)}
          <div className="toggle" style={{ borderBottom: '1px solid var(--line)' }}><div><b>Simulate a vault outage</b><span>Dispatch should not depend on it.</span></div><button role="switch" aria-checked={down} aria-label="Simulate vault outage" className="sw" onClick={() => { setDown(!down); ask(on, !down); }} /></div>
        </Reveal>
        <Reveal i={1} className="dcard">
          <header><b style={{ color: 'var(--paper)' }}>Dispatcher view · unit 2</b><span className="badge"><i />{down ? 'Vault offline' : 'Vault answering'}</span></header>
          <div><div className="field-r"><span className="k">Location</span><span className="val" data-on="true">{`${unit.label} · ${unit.code}`}</span></div>
            <div className="field-r"><span className="k">Route</span><span className="val" data-on="true">{`${unitRoute.metres} m from the gate`}</span></div>
            {scopes.map(([k, , , v]) => <div className="field-r" key={k}><span className="k">{k === 'notes' ? 'Notes' : k[0].toUpperCase() + k.slice(1)}</span><span className="val" data-on={on[k] && !down} key={`${k}${on[k] && !down}`}>{down ? 'Unavailable' : on[k] ? v : 'Not shared'}</span></div>)}</div>
          <div className="log" aria-label="Disclosure audit" aria-live="polite">{log.length ? log.map((l, i) => <div key={i} className={l.ok ? 'g' : ''}>{l.t}</div>) : <div>Disclosure audit: every request and answer is written here.</div>}</div>
        </Reveal>
      </div></section>
      <section className="section"><div className="wrap"><div className="dark" style={{ margin: 0 }}><div style={{ padding: '72px 48px' }}>
        <Reveal className="sec-head" style={{ marginBottom: 0 }}><h2>Four ways identity stays out.</h2></Reveal>
        <ul className="guar" style={{ marginTop: 40 }}>{[['Two databases', 'Registry and vault have separate credentials. The core service has no connection to the vault database.'], ['Opaque links', 'The vault refers to a unit by an id that carries no location.'], ['Scoped and revocable', 'Name, phone and notes are separate choices, each logged with time, mapper and method.'], ['Checked in practice', 'Registry dumps and service logs were searched for the made-up identities and found none.']].map(([h, p]) => <li key={h} style={{ borderColor: 'rgba(255,255,255,.2)' }}><b style={{ color: 'var(--paper)' }}>{h}</b><p className="muted">{p}</p></li>)}</ul>
      </div></div></div></section>
    </div>
  );
}
