import { useEffect, useState } from 'react';
import { CityMap } from './CityMap';
import { coded, ROUTES } from '../lib/world';
import { Check } from './Icons';

const tgt = coded[1];

export function SceneMap() {
  const [synced, setSynced] = useState(false);
  useEffect(() => { const t = setInterval(() => setSynced(s => !s), 3200); return () => clearInterval(t); }, []);
  const rows = ['Building · footprint', 'Entrance · north side', 'Photo · entrance'];
  return (
    <div className="phone"><div className="phone__in">
      <div className="phone__bar"><span>Mapper</span><span className={`badge ${synced ? 'badge--ok' : ''}`}><i />{synced ? 'Online · syncing' : 'Offline · 3 waiting'}</span></div>
      <div className="phone__body">
        <div className="mini"><CityMap active={null} /></div>
        {rows.map((r, i) => <div className="qrow" key={r} data-done={synced}><span>{r}</span><span style={{ transitionDelay: `${i * 140}ms` }}>{synced ? 'Synced' : 'Saved on phone'}</span></div>)}
      </div>
      <div className="phone__foot"><button className="pbtn">Save and keep walking</button></div>
    </div></div>
  );
}

export function SceneReview() {
  const [pick, setPick] = useState<string | null>(null);
  return (
    <div className="consolecard">
      <header><h4>Review queue</h4><span className="badge"><i />2 possible duplicates</span></header>
      <div className="pair"><div><span className="muted">Mapper 1</span><b>Blue door, Lane 4</b></div><div><span className="muted">Mapper 2</span><b>Blue door, Lane 4</b></div></div>
      <p className="muted" style={{ fontSize: '0.8125rem' }}>Captured 0.5 m apart. A person decides; nothing merges on its own.</p>
      <div className="seg" role="group" aria-label="Decision">{['Merge', 'Distinct', 'Defer'].map(o => <button key={o} aria-pressed={pick === o} onClick={() => setPick(o)}>{o}</button>)}</div>
      <div style={{ minHeight: 44, display: 'flex', alignItems: 'center', gap: 12 }}>
        {pick === 'Defer' || !pick ? <span className="muted" style={{ fontSize: '0.8125rem' }}>{pick ? 'Held for the next review.' : 'Choose a decision to issue a code.'}</span> : <><span className="stamp" key={pick}>{coded[0].code}</span><span className="muted" style={{ fontSize: '0.8125rem' }}>{pick === 'Merge' ? 'One record kept, one code.' : 'Two structures, two codes.'}</span></>}
      </div>
    </div>
  );
}

export function SceneDispatch() {
  const r = ROUTES.get(tgt.id)!;
  return (
    <div className="consolecard" style={{ width: 'min(480px,100%)' }}>
      <header><h4>Incoming call</h4><span className="badge badge--ok"><i />Check character matches</span></header>
      <div className="stamp" style={{ justifySelf: 'start' }}>{tgt.code}</div>
      <div className="mini"><CityMap active={tgt} /></div>
      <div className="pair"><div><span className="muted">Walk from gate</span><b>{r.metres} m · {r.minutes} min</b></div><div><span className="muted">Entrance</span><b>{tgt.label}</b></div></div>
      <button className="pbtn pbtn--o">Send responder link</button>
    </div>
  );
}

export function SceneResponder() {
  const [res, setRes] = useState<'reached' | 'lost' | null>(null);
  const r = ROUTES.get(tgt.id)!;
  return (
    <div className="phone"><div className="phone__in">
      <div className="phone__bar"><span>Responder</span><span className="badge"><i />{tgt.code}</span></div>
      <div className="phone__body">
        <div className="mini"><CityMap active={tgt} /></div>
        {r.steps.map((s, i) => <div className="qrow" key={i}><span>{s}</span></div>)}
        {res && <div className="refusal" style={{ padding: 12 }}>{res === 'reached' ? <b>Outcome sent to the dispatcher.</b> : <><b>Priority 1 task created.</b><span className="muted" style={{ fontSize: '0.8125rem' }}>A mapper will re-verify this door.</span></>}</div>}
      </div>
      <div className="phone__foot" style={{ display: 'grid', gap: 8 }}>
        <button className="pbtn" onClick={() => setRes('reached')}>Reached</button>
        <button className="pbtn pbtn--g" onClick={() => setRes('lost')}>Couldn't find it</button>
      </div>
    </div></div>
  );
}
export const Scenes = [SceneMap, SceneReview, SceneDispatch, SceneResponder];
export { Check };
