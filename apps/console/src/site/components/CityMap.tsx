import { useEffect, useRef, useState } from 'react';
import { buildings, alleyPath, gate, ROUTES, W, H, type Building, type Pt } from '../lib/world';

const alleys = alleyPath();
const pathD = (pts: Pt[]) => 'M' + pts.map(p => `${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join('L');

export function CityMap({ active, hot = false, flagged, onPick, onPoint, replay = 0, className = '' }: {
  active?: Building | null; hot?: boolean; flagged?: Set<string>; onPick?: (b: Building) => void; onPoint?: (p: Pt) => void; replay?: number; className?: string;
}) {
  const route = active ? ROUTES.get(active.id) ?? null : null;
  const casing = useRef<SVGPathElement>(null), line = useRef<SVGPathElement>(null), walker = useRef<SVGCircleElement>(null);
  const [arrived, setArrived] = useState(false);
  const [tip, setTip] = useState<{ x: number; y: number; t: string } | null>(null);
  const svg = useRef<SVGSVGElement>(null);

  useEffect(() => {
    setArrived(false);
    const l = line.current, c = casing.current, w = walker.current; if (!l || !c || !w || !route) return;
    const total = l.getTotalLength(); const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
    const dur = Math.min(2600, 900 + route.metres * 6); let raf = 0; const t0 = performance.now();
    const set = (p: number) => {
      [l, c].forEach(e => { e.style.strokeDasharray = `${total}`; e.style.strokeDashoffset = `${total * (1 - p)}`; });
      const pt = l.getPointAtLength(total * p); w.setAttribute('cx', `${pt.x}`); w.setAttribute('cy', `${pt.y}`);
    };
    if (reduce) { set(1); setArrived(true); return; }
    const tick = (t: number) => { const p = Math.min(1, (t - t0) / dur); set(1 - Math.pow(1 - p, 3)); if (p < 1) raf = requestAnimationFrame(tick); else setArrived(true); };
    set(0); raf = requestAnimationFrame(tick); return () => cancelAnimationFrame(raf);
  }, [route, replay]);

  const click = (e: React.MouseEvent) => {
    if (!onPoint) return; const s = svg.current!, r = s.getBoundingClientRect();
    const k = Math.min(r.width / W, r.height / H); const ox = (r.width - W * k) / 2, oy = (r.height - H * k) / 2;
    onPoint([(e.clientX - r.left - ox) / k, (e.clientY - r.top - oy) / k]);
  };

  return (
    <div style={{ position: 'relative' }}>
      <svg ref={svg} className={`map ${className}`} viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Illustrative settlement map with alleys, buildings and a walking route" onClick={click} style={{ cursor: onPoint ? 'crosshair' : undefined }}>
        <rect className="road" x="0" y="0" width="38" height={H} />
        <path className="alley" d={alleys} />
        {buildings.map(b => {
          const cls = ['b', b.code ? 'coded' : '', active?.id === b.id ? 'pick' : '', flagged?.has(b.id) ? 'flag' : '', hot && b.code ? 'hot' : ''].join(' ');
          return <rect key={b.id} className={cls} x={b.x} y={b.y} width={b.w} height={b.h} rx="3"
            onMouseEnter={hot && b.code ? e => { const r = svg.current!.parentElement!.getBoundingClientRect(); setTip({ x: e.clientX - r.left, y: e.clientY - r.top, t: b.code! }); } : undefined}
            onMouseLeave={() => setTip(null)} onClick={hot && b.code ? ev => { ev.stopPropagation(); onPick?.(b); } : undefined} />;
        })}
        {buildings.filter(b => b.code && active?.id !== b.id).map(b => <circle key={b.id} className="mk" cx={b.cx} cy={b.cy} r="3" />)}
        <rect className="gate" x={gate[0] - 6} y={gate[1] - 6} width="12" height="12" rx="2" />
        <text x="46" y={gate[1] - 12}>Gate</text>
        {route && <>
          <path ref={casing} className="casing" d={pathD(route.points.slice(0, -1))} />
          <path ref={line} className="route" d={pathD(route.points.slice(0, -1))} />
          <path className="final" d={pathD(route.points.slice(-2))} style={{ opacity: arrived ? 1 : 0, transition: 'opacity 400ms' }} />
          <circle ref={walker} className="walker" r="6.5" cx={gate[0]} cy={gate[1]} />
          {arrived && <><circle className="mk-ring" cx={route.entrance[0]} cy={route.entrance[1]} r="7" /><circle fill="#fd7b41" cx={route.entrance[0]} cy={route.entrance[1]} r="5" stroke="#fbf9f6" strokeWidth="2" /></>}
        </>}
      </svg>
      {tip && <span className="tip" style={{ left: tip.x, top: tip.y }}>{tip.t}</span>}
    </div>
  );
}
