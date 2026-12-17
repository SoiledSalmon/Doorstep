import { useRef, useState } from 'react';
import { CodePlate } from '../components/CodePlate';
import { CityMap } from '../components/CityMap';
import { coded, byCode, ROUTES, unreachable, nearestCoded, buildings, type Building, type Pt } from '../lib/world';
import { inspect, spoken, weights, ALPHABET, checkChar } from '../lib/code';
import { Caret } from '../components/Icons';

type Mode = 'code' | 'landmark' | 'caller';
const samples = [...coded.slice(0, 3).map(b => b.code!), unreachable.code!];
interface Task { id: string; code: string; label: string; done: boolean }

function Workings({ code }: { code: string }) {
  const six = code.replace(/-/g, '').slice(0, 6); if (six.length < 6 || [...six].some(c => !ALPHABET.includes(c))) return null;
  const w = weights(six); const sum = w.reduce((s, r) => s + r.folded, 0);
  return (
    <details className="how"><summary><Caret />How the last character is checked</summary>
      <div className="work" style={{ marginTop: 12 }}>
        <table className="worktable"><thead><tr><th>Char</th><th>Value</th><th>Weight</th><th>Folded</th></tr></thead><tbody>
          {w.map((r, i) => <tr key={i}><td>{r.ch}</td><td>{r.idx}</td><td>×{i % 2 ? 2 : 1}</td><td>{r.folded}</td></tr>)}
          <tr><td colSpan={3}>Sum {sum}, so the check value is</td><td>{checkChar(six)}</td></tr></tbody></table>
        <p className="muted" style={{ fontSize: '0.8125rem' }}>This is the Luhn mod-32 idea: it catches any single wrong character and most swapped neighbours.</p>
      </div></details>
  );
}

export default function Try() {
  const [mode, setMode] = useState<Mode>('code');
  const [code, setCode] = useState(() => {
    const requested = new URLSearchParams(location.search).get('code');
    return requested && (byCode(requested) || requested === unreachable.code) ? requested : samples[0];
  }); const [q, setQ] = useState(''); const [picked, setPicked] = useState<Building | null>(null);
  const [caller, setCaller] = useState<Pt | null>(null); const [replay, setReplay] = useState(0);
  const [outcome, setOutcome] = useState<'reached' | 'lost' | null>(null); const [tasks, setTasks] = useState<Task[]>([]);
  const [flagged, setFlagged] = useState<Set<string>>(new Set());

  const results = useRef<HTMLDivElement>(null);
  const [mapPoint, setMapPoint] = useState<Pt>([320, 260]);
  function placeCaller(point: Pt) {
    setMapPoint(point); setCaller(point); setPicked(null); setOutcome(null);
    if (matchMedia('(max-width: 760px)').matches) requestAnimationFrame(() => results.current?.scrollIntoView({ block: 'nearest' }));
  }

  const { state, code: c } = inspect(code);
  const fromCode = state === 'ok' ? (byCode(c) ?? (c === unreachable.code ? unreachable : null)) : null;
  const active = mode === 'code' ? fromCode : picked;
  const route = active ? ROUTES.get(active.id) ?? null : null;
  const refused = !!active && !route;
  const hits = q.trim() ? coded.filter(b => `${b.label} ${b.attrs}`.toLowerCase().includes(q.trim().toLowerCase())) : [];
  const select = (b: Building) => { setPicked(b); setOutcome(null); setReplay(r => r + 1); };
  const lost = () => { if (!active) return; setOutcome('lost'); setFlagged(s => new Set(s).add(active.id)); setTasks(t => t.some(x => x.id === active.id) ? t.map(x => x.id === active.id ? { ...x, done: false } : x) : [{ id: active.id, code: active.code!, label: active.label!, done: false }, ...t]); };
  const verify = (id: string) => { setTasks(t => t.map(x => x.id === id ? { ...x, done: true } : x)); setFlagged(s => { const n = new Set(s); n.delete(id); return n; }); };
  const tab = (m: Mode, l: string) => <button className="tab" role="tab" aria-selected={mode === m} onClick={() => { setMode(m); setOutcome(null); setReplay(r => r + 1); }}>{l}</button>;

  return (
    <div className="page">
      <section className="phead wrap"><span className="eyebrow">Live demo</span><h1>Try finding a door.</h1><p className="lead">An invented settlement, a few coded buildings and one gate. Look up a door three ways, then play the responder who cannot find it.</p></section>
      <div className="wrap try">
        <div style={{ display: 'grid', gap: 24 }}>
          <div className="tabs" role="tablist" aria-label="Lookup method">{tab('code', 'By code')}{tab('landmark', 'By landmark')}{tab('caller', 'From caller location')}</div>
          <div className="panel">
            {mode === 'code' && <><CodePlate value={code} onChange={v => { setCode(v); setOutcome(null); }} samples={samples} selected={c} /><Workings code={c} /></>}
            {mode === 'landmark' && <>
              <label className="sr" htmlFor="lm">Landmark</label>
              <input id="lm" className="plate__input" style={{ boxShadow: '0 0 0 1.5px var(--charcoal)', borderRadius: 14, fontSize: '1.125rem', textTransform: 'none', fontFamily: 'var(--sans)', letterSpacing: 0 }} placeholder="Try: temple, blue, clinic, staircase" value={q} onChange={e => setQ(e.target.value)} />
              <div className="results">{hits.map(b => <button key={b.id} className="rbtn" onClick={() => select(b)}><span><b>{b.label}</b><span className="muted">{b.attrs}</span></span><span className="mono">{b.code}</span></button>)}
                {q && !hits.length && <div className="empty">Nothing matches. Try another colour or landmark.</div>}{!q && <div className="empty">Search what a caller can see, not what they know.</div>}</div></>}
            {mode === 'caller' && <>
              <p className="muted">The caller opens a one-time link and their browser shares a position. Click the map to place them.</p>
              <div ref={results}><p role="status">{caller ? nearestCoded(caller).length + ' nearby doors' : 'No position shared yet.'}</p></div>
              {caller && <div className="results">{nearestCoded(caller).map(({ b, d }) => <button key={b.id} className="rbtn" onClick={() => select(b)}><span><b>{b.label}</b><span className="muted">{Math.round(d)} m away</span></span><span className="mono">{b.code}</span></button> )}</div>}</>}
          </div>

          {refused && <div className="refusal"><b>Can't route to this door.</b><span>{active!.code} is a valid code, but no known path reaches its entrance. Sending someone anyway could be worse than waiting for a mapper to walk it.</span></div>}
          {active && route && <div className="result panel">
            <div><span className="muted">Resolved</span><h3>{active.label}</h3><p className="muted">{active.attrs}</p></div>
            <div className="stamp" style={{ justifySelf: 'start' }}>{active.code}</div><p className="muted" style={{ fontSize: '0.875rem' }}>{spoken(active.code!)}</p>
            <div className="kv"><div><span>Walk</span><b className="num">{route.metres} m</b></div><div><span>Time</span><b className="num">{route.minutes} min</b></div><div><span>Origin</span><b>Gate</b></div></div>
            <ol className="steplist">{route.steps.map((s, i) => <li key={i}>{s}</li>)}</ol>
            <div className="seg"><button aria-pressed={outcome === 'reached'} onClick={() => setOutcome('reached')}>Responder: reached</button><button aria-pressed={outcome === 'lost'} onClick={lost}>Responder: couldn't find it</button></div>
            {outcome === 'reached' && <p className="muted">Outcome returns to the dispatcher. Nothing else changes.</p>}
            {outcome === 'lost' && <p style={{ color: 'var(--orange-ink)', fontWeight: 600 }}>A priority-1 verification task is open below.</p>}
          </div>}
        </div>

        <div style={{ display: 'grid', gap: 24, position: 'sticky', top: 100 }}>
          <div className="mapframe">
            <CityMap active={active} hot={mode !== 'caller'} flagged={flagged} replay={replay} onPick={b => { setMode('landmark'); select(b); }} onPoint={mode === 'caller' ? placeCaller : undefined} />
            {mode === 'caller' && <button className="btn btn--ghost" onClick={() => placeCaller(mapPoint)}
              onKeyDown={event => {
                const moves: Record<string, Pt> = { ArrowLeft: [-20, 0], ArrowRight: [20, 0], ArrowUp: [0, -20], ArrowDown: [0, 20] };
                const delta = moves[event.key];
                if (!delta) return;
                event.preventDefault();
                setMapPoint(([x, y]) => [Math.min(640, Math.max(0, x + delta[0])), Math.min(520, Math.max(0, y + delta[1]))]);
              }}>Place caller marker · Move with arrow keys</button>}
            {mode === 'caller' && <svg viewBox="0 0 640 520" className="map" style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }}><circle cx={mapPoint[0]} cy={mapPoint[1]} r="8" fill="#25282b" stroke="#fbf9f6" strokeWidth="3" /><circle className="mk-ring" cx={mapPoint[0]} cy={mapPoint[1]} r="9" /></svg>}
            <div className="legend"><span><i style={{ background: 'var(--sand)' }} />Coded building</span><span><i style={{ background: 'var(--orange)' }} />Route</span><span><i style={{ background: 'var(--charcoal)' }} />Gate</span><span><i style={{ border: '1.5px dashed var(--orange)' }} />Needs a visit</span></div>
          </div>
          <div className="panel"><h3 style={{ fontSize: '1.125rem' }}>Verification queue</h3>
            {tasks.length ? <ul className="queue">{tasks.map(t => <li key={t.id}><span className="pri" data-done={t.done}>{t.done ? 'DONE' : 'P1'}</span><span><b style={{ color: 'var(--ink)' }}>{t.label}</b><br /><span className="muted mono" style={{ fontSize: '0.8125rem' }}>{t.code}</span></span>{!t.done ? <button className="btn btn--sm btn--ghost" onClick={() => verify(t.id)}>Mapper verified</button> : <span className="muted">Corrected</span>}</li>)}</ul> : <div className="empty">Empty. Press "couldn't find it" on a result to see a task appear here.</div>}
          </div>
        </div>
      </div>
    </div>
  );
}
void buildings;
