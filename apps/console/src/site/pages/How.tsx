import { useState } from 'react';
import { Reveal } from '../components/Reveal';
import { Btn } from '../components/Chrome';
import { Caret } from '../components/Icons';

const roles = [
  { n: 'Mapper', d: 'Walks the ground with an Android phone and records what is really there.', does: ['Records buildings, entrances and units', 'Walks the path from road to door', 'Captures consent in person, with the resident present', 'Works fully offline and syncs later'], never: ['Issue a code', 'See dispatch incidents'] },
  { n: 'Reviewer', d: 'The human check between a capture and a permanent code.', does: ['Decides merge, distinct or defer on possible duplicates', 'Approves clear captures in bulk', 'Reviews and publishes versions of the path graph', 'Resolves conflicting field edits'], never: ['Be bypassed by automation'] },
  { n: 'Dispatcher', d: 'Turns a call into a location and a route, and picks a responder.', does: ['Looks up a code, a landmark or a caller’s shared position', 'Sees the route from a gate to the entrance', 'Assigns a responder and sends a link', 'Reads occupant details only if consent allows'], never: ['See per-unit service records'] },
  { n: 'Responder', d: 'The person actually walking the lane. Needs one phone-sized page.', does: ['Follows the route and the step list', 'Sees the entrance photo', 'Reports reached, or couldn’t find it', 'Adds a note, photo or position as evidence'], never: ['Need an account or an app'] },
  { n: 'Resident', d: 'Claims a unit, shows and speaks its code, and can ask for help.', does: ['Claims a unit with a one-time code', 'Sends an SOS that creates exactly one incident', 'Reports problems with their entrance', 'Views and withdraws consent at any time'], never: ['Have to share identity to be found'] },
];
const guar: [string, string][] = [
  ['It refuses before it guesses.', 'Sending a responder to the wrong door is worse than saying “can’t route”. When the path graph cannot support a route, the console says why.'],
  ['A code means one structure, forever.', 'Codes are issued only after human review, never reused, and retired codes stay reserved.'],
  ['No SOS goes missing.', 'Every request carries its own id, so a dropped connection or a retry never creates a second incident or loses the first.'],
  ['Nothing real is dialled.', 'Calls and texts are simulated. The system refuses to use a real emergency number.'],
];

function Arch() {
  const box = (x: number, y: number, w: number, t: string, s: string, v = false) => (<g key={t}><rect className={`n ${v ? 'v' : ''}`} x={x} y={y} width={w} height={64} rx={14} /><text x={x + 18} y={y + 28}>{t}</text><text className="s" x={x + 18} y={y + 48}>{s}</text></g>);
  return (
    <svg className="arch" viewBox="0 0 960 360" role="img" aria-label="Architecture: phones and browsers reach one core service, which uses a registry database, a graph worker and a separate consent vault">
      <path className="l" d="M230 62H330M230 182H330M230 302H330" /><path className="l o" d="M590 182H690M590 182V62H690M590 182V302H690" />
      <path className="l" d="M520 214V250" />
      {box(40, 30, 190, 'Android app', 'Mapper and resident')}{box(40, 150, 190, 'Web console', 'Review, dispatch, admin')}{box(40, 270, 190, 'Public pages', 'Responder, caller, report')}
      {box(330, 150, 260, 'Core service', 'Registry, sync, routing, dispatch')}
      {box(690, 30, 230, 'Registry database', 'Locations. No personal data.')}{box(690, 150, 230, 'Graph worker', 'Builds versioned paths')}{box(690, 270, 230, 'Consent vault', 'Separate database and keys', true)}
    </svg>
  );
}

export default function How() {
  const [i, setI] = useState(0); const r = roles[i];
  return (
    <div className="page">
      <section className="phead wrap"><span className="eyebrow">How it works</span><h1>Five roles, one rule: a person decides.</h1><p className="lead">Doorstep is three things working together: a registry that gives structures stable codes, a path graph built from real walks, and a dispatch console that joins them.</p></section>
      <section className="section--tight"><div className="wrap roles">
        <div className="rolelist" role="tablist" aria-label="Roles">{roles.map((x, k) => <button key={x.n} role="tab" aria-selected={i === k} onClick={() => setI(k)}>{x.n}<Caret /></button>)}</div>
        <div className="rolepanel" key={r.n} role="tabpanel"><h3>{r.n}</h3><p className="lead">{r.d}</p>
          <div className="rolepanel__cols"><div><h4>Does</h4><ul>{r.does.map(t => <li key={t}>{t}</li>)}</ul></div><div><h4>Cannot</h4><ul>{r.never.map(t => <li key={t}>{t}</li>)}</ul></div></div></div>
      </div></section>
      <section className="section"><div className="wrap"><Reveal className="sec-head"><span className="eyebrow">The parts</span><h2>One laptop, three data stores.</h2></Reveal><Reveal><Arch /></Reveal></div></section>
      <section className="section" style={{ paddingTop: 0 }}><div className="wrap"><Reveal className="sec-head"><span className="eyebrow">What it promises</span><h2>Four things it will not do.</h2></Reveal>
        <ul className="guar">{guar.map(([h, p], k) => <Reveal as="li" i={k} key={h}><b>{h}</b><p className="muted">{p}</p></Reveal>)}</ul>
        <div style={{ marginTop: 48 }}><Btn to="/try">Try the lookup</Btn></div></div></section>
    </div>
  );
}
