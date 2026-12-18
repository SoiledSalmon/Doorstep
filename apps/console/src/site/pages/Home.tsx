import { useEffect, useRef, useState } from 'react';
import { createDoorstepClient } from '@doorstep/shared/api';
import type { components } from '@doorstep/shared/api-types';
import { CodePlate } from '../components/CodePlate';
import { CityMap } from '../components/CityMap';
import { Btn } from '../components/Chrome';
import { Reveal, CountUp } from '../components/Reveal';
import { Scenes } from '../components/Scenes';
import { Link } from '../router';
import { coded, byCode, ROUTES } from '../lib/world';
import { inspect, spoken } from '../lib/code';
import { Arrow } from '../components/Icons';
import { SURFACES } from '../site.config';

const samples = coded.slice(0, 3).map(b => b.code!);

function Hero() {
  const [code, setCode] = useState(samples[0]); const [auto, setAuto] = useState(true); const [n, setN] = useState(0);
  useEffect(() => { if (!auto) return; const t = setInterval(() => setN(x => { const k = (x + 1) % coded.length; setCode(coded[k].code!); return k; }), 7000); return () => clearInterval(t); }, [auto]);
  const { state, code: c } = inspect(code); const b = state === 'ok' ? byCode(c) : null; const r = b ? ROUTES.get(b.id) : null;
  void n;
  return (
    <section className="hero"><div className="wrap hero__grid">
      <div className="hero__copy">
        <span className="eyebrow" data-reveal style={{ '--i': 0 } as never}>Address registry and dispatch, for places without addresses</span>
        <h1 data-reveal style={{ '--i': 1 } as never}>The right <em>door</em>, even where there is no address.</h1>
        <p className="lead" data-reveal style={{ '--i': 2 } as never}>Doorstep gives every building, entrance and unit a short code you can say out loud. A dispatcher turns that code into a walking route to the exact doorway.</p>
        <div className="hero__cta" data-reveal style={{ '--i': 3 } as never}>
          <Btn to="/try">Try a code</Btn>
          <Btn to="/how" ghost>How it works</Btn>
          <a className="btn btn--ghost" href="/console">Open Console <Arrow /></a>
        </div>
        <p className="hero__note" data-reveal style={{ '--i': 4 } as never}>A student project. The pilot site is a college campus standing in for a settlement, and every dispatch here is simulated.</p>
      </div>
      <div style={{ display: 'grid', gap: 16 }} data-reveal>
        <CodePlate value={code} onChange={v => { setAuto(false); setCode(v); }} samples={samples} selected={c} />
        <div className="mapframe">
          <CityMap active={b} replay={n} />
          {b && r && <><div className="mapchip mapchip--tl" key={`a${b.id}`} data-pop><span>Say it as</span><b>{spoken(b.code!).split(',').slice(0, 2).join(',')}…</b></div>
            <div className="mapchip mapchip--br" key={`b${b.id}`} data-pop><b className="num">{r.metres} m</b><span>about {r.minutes} min on foot</span></div></>}
          {!b && <div className="mapchip mapchip--br"><span>{state === 'ok' ? 'Valid code, no such door in this demo' : 'Waiting for a valid code'}</span></div>}
        </div>
      </div>
    </div></section>
  );
}

function Surfaces() {
  return (
    <section className="section section--tight" aria-labelledby="surfaces-heading"><div className="wrap">
      <Reveal className="sec-head sec-head--split">
        <div style={{ display: 'grid', gap: 16 }}>
          <span className="eyebrow">Live applications</span>
          <h2 id="surfaces-heading">Open every part of Doorstep.</h2>
        </div>
        <p className="lead muted">Jump straight from the public website into the staff console, resident SOS form, responder handoff, or location problem report.</p>
      </Reveal>
      <div className="surfaces">
        {SURFACES.map((surface, i) => (
          <Reveal key={surface.href} i={i} className="surface-card-wrap">
            <a className="surface-card" href={surface.href}>
              <div className="surface-card__top">
                <span className="surface-card__role">{surface.role}</span>
                <span className="surface-card__path mono">{surface.href}</span>
              </div>
              <h3>{surface.title}</h3>
              <p className="muted">{surface.description}</p>
              <span className="surface-card__cta">{surface.cta} <Arrow /></span>
            </a>
          </Reveal>
        ))}
      </div>
    </div></section>
  );
}

function Problem() {
  return (
    <section className="section"><div className="wrap problem">
      <Reveal className="problem__lead"><span className="eyebrow">The gap</span><h2>Responders can find a district. They cannot find a door.</h2><p className="lead">Informal settlements have no street addresses, so an ambulance gets to the neighbourhood and then loses minutes in the lanes.</p></Reveal>
      <ol className="plist">
        {[['Door plaques and community address drives', 'Label a home once and never look again. When a house is rebuilt or demolished, the label quietly lies.'], ['Open location codes', 'Describe a patch of ground, not a structure with several doors and several families inside.'], ['Everything above', 'Sits beside dispatch instead of inside it. Nobody learns when a route fails.']].map(([h, p], i) => (
          <Reveal as="li" key={h} i={i}><span className="n">0{i + 1}</span><div><h3><s>{h}</s></h3><p className="muted">{p}</p></div></Reveal>))}
      </ol>
    </div></section>
  );
}

const steps: [string, string, string, string[]][] = [
  ['Map', 'Walk it, offline', 'A mapper records buildings, entrances and units on an Android phone, with photos and the walking path from the road to the door.', ['Works with no signal', 'Every edit waits safely in a queue', 'Syncs whenever a connection appears']],
  ['Review', 'A person issues the code', 'New captures land in a review queue. Possible duplicates need an individual decision before any code exists.', ['Merge, keep distinct or defer', 'One code per structure, never reused', 'Retired codes stay reserved']],
  ['Dispatch', 'Code in, route out', 'The dispatcher types the code. The check character is validated first, then the console draws a walking route from the gate to the entrance.', ['Mistyped codes are caught, not guessed at', 'If no path is known, it says so', 'Only consented occupant details appear']],
  ['Respond', 'Follow the link', 'The responder gets a phone-sized page with the route, the steps and two honest buttons: reached, or couldn’t find it.', ['No app to install', 'Outcome returns to the dispatcher live', 'A failure becomes a task, not a shrug']],
];

function Steps() {
  const [active, setActive] = useState(0); const refs = useRef<(HTMLElement | null)[]>([]);
  useEffect(() => {
    const io = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) setActive(Number((e.target as HTMLElement).dataset.i)); }), { rootMargin: '-42% 0px -42% 0px' });
    refs.current.forEach(el => el && io.observe(el)); return () => io.disconnect();
  }, []);
  const Scene = Scenes[active];
  return (
    <section className="section" style={{ paddingTop: 0 }}><div className="wrap">
      <Reveal className="sec-head"><span className="eyebrow">How a code becomes a route</span><h2>Four people, one chain.</h2></Reveal>
      <div className="steps">
        <div className="steps__stage" aria-hidden="true"><div className="stagebg" /><div className="scene" key={active}><Scene /></div></div>
        <div>{steps.map(([k, h, p, l], i) => { const S = Scenes[i]; return (
          <article className="step" key={k} data-i={i} data-active={active === i} ref={el => { refs.current[i] = el; }}>
            <span className="step__n">0{i + 1} · {k}</span><h3>{h}</h3><p>{p}</p><ul>{l.map(x => <li key={x}>{x}</li>)}</ul>
            <div className="step__inline"><S /></div>
          </article>); })}</div>
      </div>
    </div></section>
  );
}

function Loop() {
  const items = ['A responder cannot find the door', 'A priority-1 verification task is created, with their evidence', 'A mapper visits and checks the entrance', 'The record is corrected and its last-verified date updates', 'A changed path queues a rebuild of the route graph'];
  const bars: [string, number][] = [['Dispatch outcome', 1], ['Corroborated report', 0.7], ['Mapper observation', 0.6], ['Imagery change', 0.4], ['Single unverified report', 0.1]];
  return (
    <section className="section" style={{ paddingTop: 0 }}><div className="wrap loop">
      <div><Reveal className="sec-head" style={{ marginBottom: 32 }}><span className="eyebrow">It corrects itself</span><h2>A failed route fixes the map.</h2><p className="lead">Failures, resident reports and changed imagery all become verification tasks. Only a person who visits can change what the registry believes.</p></Reveal>
        <div className="bars" aria-label="How much each signal counts toward task priority">{bars.map(([l, w], i) => <Reveal key={l} i={i} className="bar" style={{ ['--w' as never]: w }}><span>{l}</span><span className="bar__t"><span className="bar__f" style={{ ['--i' as never]: i }} /></span><span className="num mono">{w.toFixed(1)}</span></Reveal>)}</div></div>
      <ol className="loopline">{items.map((t, i) => <Reveal as="li" i={i} key={t}><span className="dot">{i + 1}</span><span style={{ paddingTop: 10 }}>{t}</span></Reveal>)}</ol>
    </div></section>
  );
}

function Privacy() {
  return (
    <section className="section" style={{ paddingTop: 0 }}><div className="dark"><div className="wrap" style={{ padding: '96px 0' }}>
      <Reveal className="sec-head sec-head--split" style={{ marginBottom: 0 }}><div style={{ display: 'grid', gap: 16 }}><span className="eyebrow">Privacy by construction</span><h2>Where a door is, and who lives behind it, never share a database.</h2></div><p className="lead muted">No consent means no occupant details. Dispatch works the same either way.</p></Reveal>
      <div className="vaults">
        <Reveal className="vault"><h3>Registry</h3><dl><div><dt>Holds</dt><dd>Structures, entrances, units, photos, paths, incidents</dd></div><div><dt>Never holds</dt><dd>Names, phone numbers, medical notes</dd></div></dl></Reveal>
        <div className="wall"><span>Separate credentials</span></div>
        <Reveal i={1} className="vault vault--b"><h3>Consent vault</h3><dl><div><dt>Holds</dt><dd>Made-up personas in the pilot, consent per scope, a disclosure audit</dd></div><div><dt>Never holds</dt><dd>Locations or geometry. It knows a unit only by an opaque id</dd></div></dl></Reveal>
      </div>
      <div style={{ marginTop: 40 }}><Link to="/privacy" className="btn btn--light">See what a dispatcher sees<Arrow /></Link></div>
    </div></div></section>
  );
}

type PublicStats = components['schemas']['PublicStats'];

function LiveStats() {
  const [stats, setStats] = useState<PublicStats | null>();

  useEffect(() => {
    const controller = new AbortController();
    const api = createDoorstepClient(window.location.origin);
    let timer: number;

    async function refresh() {
      try {
        const { data } = await api.GET('/public/stats', {
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(5000)]),
        });
        if (!controller.signal.aborted) {
          const valid = data && Number.isInteger(data.structureCount) && Number.isInteger(data.activeIncidentCount);
          setStats(valid ? data : null);
        }
      } catch {
        if (!controller.signal.aborted) setStats(null);
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(refresh, 15000);
      }
    }

    void refresh();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, []);

  return (
    <Reveal className="live-stats">
      <div className="live-stats__header">
        <h3>Live registry and dispatch</h3>
        <span role="status">{stats === undefined ? 'Connecting to the API…' : stats === null ? 'Live counts unavailable' : 'Updates every 15 seconds'}</span>
      </div>
      <dl aria-label="Live counts" className="stats stats--live">
        <div className="stat"><dt>Structures in registry</dt><dd>{stats?.structureCount.toLocaleString() ?? '—'}</dd></div>
        <div className="stat"><dt>Active simulated incidents</dt><dd>{stats?.activeIncidentCount.toLocaleString() ?? '—'}</dd></div>
      </dl>
    </Reveal>
  );
}

function Stats() {
  return (
    <section className="section"><div className="wrap">
      <Reveal className="sec-head"><span className="eyebrow">The pilot, so far</span><h2>A campus standing in for a settlement.</h2></Reveal>
      <div className="stats">{[[55, 'building footprints mapped'], [105, 'footpath segments, still unverified'], [8, 'candidate access points'], [3, 'roles: mapper, dispatcher, admin']].map(([n, l], i) => <Reveal key={l as string} i={i} className="stat"><CountUp to={n as number} /><span>{l}</span></Reveal>)}</div>
      <LiveStats />
      <div style={{ marginTop: 32 }}><Link to="/pilot" className="textlink">Where the pilot stands <Arrow /></Link></div>
    </div></section>
  );
}

function Closing() {
  const [code, setCode] = useState('');
  const { state, code: c } = inspect(code);
  return (
    <section className="section" style={{ paddingTop: 0 }}><div className="dark"><div className="wrap cta">
      <Reveal style={{ display: 'grid', gap: 16 }}><h2>Say a code. See the way.</h2><p className="lead muted">The map demo runs in your browser, on an invented settlement. Pick a sample or mistype one on purpose.</p></Reveal>
      <Reveal i={1} style={{ display: 'grid', gap: 20 }}>
        <div style={{ ['--ink' as never]: '#25282b' }}><CodePlate value={code} onChange={setCode} samples={samples} selected={c} /></div>
        {state === 'ok' ? <div><Link to="/try" className="btn btn--light">Open it on the map<Arrow /></Link></div> : <div><Btn to="/try" light>Open the full demo</Btn></div>}
      </Reveal>
    </div></div></section>
  );
}

export default function Home() { return <div className="page"><Hero /><Surfaces /><Problem /><Steps /><Loop /><Privacy /><Stats /><Closing /></div>; }
