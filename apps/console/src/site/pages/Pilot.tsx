import { useState } from 'react';
import { CityMap } from '../components/CityMap';
import { Reveal, CountUp } from '../components/Reveal';
import { Btn } from '../components/Chrome';
import { Check, Dot } from '../components/Icons';
import { site } from '../site.config';

const done = ['Offline capture that syncs without duplicating work', 'Duplicate review that gates code issuance', 'Versioned path graphs, and routes that end at an entrance', 'One SOS, one incident, even across retries', 'Live dispatch with reconnect and first-assignment locking', 'A separate consent vault that dispatch survives losing', 'Registry dumps and logs free of the made-up identities'];
const todo = ['Confirm the operational campus boundary and the responder gate', 'Walk and verify the footpaths and building doors', 'Run the Android device checklist on a real phone', 'Cut the offline basemap and validate the field routing graph', 'Acquire satellite imagery for change detection', 'Drill tunnel address rotation and a full restore'];
const field = [['Confirm the boundary', 'Pick the responder entrance and record access hours and permissions.'], ['Walk the routes', 'From the gate to the pilot buildings, marking stairs, locked gates and missing links.'], ['Check one route in person', 'Every segment walkable, and the last step ending at the right doorway.'], ['Confirm the prefix', 'Agree the two-letter zone prefix before any pilot code is issued.']];

export default function Pilot() {
  const [layer, setLayer] = useState(true);
  return (
    <div className="page">
      <section className="phead wrap"><span className="eyebrow">The pilot</span><h1>A college campus, standing in for a settlement.</h1><p className="lead">RV College of Engineering in Bengaluru is the chosen pilot: roughly 16 acres, many buildings, real paths. Its boundary and routing data are still drafts, and this page says which parts are proven and which are not.</p></section>
      <section className="section--tight"><div className="wrap">
        <div className="stats">{[[55, 'building footprints'], [105, 'footpath segments'], [8, 'candidate access points'], [16, 'acres, approximately']].map(([n, l], i) => <Reveal key={l as string} i={i} className="stat"><CountUp to={n as number} /><span>{l}</span></Reveal>)}</div>
        <div className="mapframe" style={{ marginTop: 40 }}><CityMap active={null} hot={false} className="" />
          <div className="mapchip mapchip--tl"><b>Illustrative map</b><span>{layer ? 'Real campus data replaces this once the boundary is confirmed' : ''}</span></div></div>
        <div className="layers" style={{ marginTop: 16 }}><button className="chip" aria-pressed={layer} onClick={() => setLayer(l => !l)}>Show draft note</button></div>
      </div></section>
      <section className="section"><div className="wrap board">
        <Reveal><h3>Proven with synthetic data</h3><ul>{done.map(t => <li key={t}><Check />{t}</li>)}</ul></Reveal>
        <Reveal i={1} className="todo"><h3>Still to do before field use</h3><ul>{todo.map(t => <li key={t}><Dot />{t}</li>)}</ul></Reveal>
      </div></section>
      <section className="section" style={{ paddingTop: 0 }}><div className="wrap"><Reveal className="sec-head"><span className="eyebrow">Field checklist</span><h2>Four visits before it is real.</h2></Reveal>
        <ol className="plist">{field.map(([h, p], i) => <Reveal as="li" i={i} key={h}><span className="n">0{i + 1}</span><div><h3>{h}</h3><p className="muted">{p}</p></div></Reveal>)}</ol>
        <div style={{ marginTop: 40, display: 'flex', gap: 12, flexWrap: 'wrap' }}><a className="btn" href={site.docs.campus} target="_blank" rel="noreferrer">Read the field notes</a><Btn to="/try" ghost>Back to the demo</Btn></div></div></section>
    </div>
  );
}
