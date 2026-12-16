import { useEffect, useRef } from 'react';

// Living background: a footpath graph. A route grows from the gate to whichever node is nearest the pointer.
export function PathField() {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const cv = ref.current!, ctx = cv.getContext('2d')!;
    const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
    let W = 0, H = 0, dpr = 1, raf = 0;
    type N = { x: number; y: number; ph: number; nb: number[] };
    let nodes: N[] = []; let gate = 0;
    let path: number[] = [], cum: number[] = [], shown = 0, target = -1;
    const ptr = { x: -1, y: -1, t: 0, on: false };
    let seed = 11; const rnd = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };

    const build = () => {
      W = innerWidth; H = innerHeight; dpr = Math.min(2, devicePixelRatio || 1);
      cv.width = W * dpr; cv.height = H * dpr; ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      const cell = W < 700 ? 84 : 104; seed = 11; nodes = [];
      for (let j = -1; j * cell < H + cell; j++) for (let i = -1; i * cell < W + cell; i++)
        nodes.push({ x: (i + 0.5 + (rnd() - 0.5) * 0.75) * cell, y: (j + 0.5 + (rnd() - 0.5) * 0.75) * cell, ph: rnd() * 6.28, nb: [] });
      nodes.forEach((a, ia) => {
        const near = nodes.map((b, ib) => ({ ib, d: Math.hypot(a.x - b.x, a.y - b.y) })).filter(o => o.ib !== ia && o.d < cell * 1.55).sort((p, q) => p.d - q.d).slice(0, 3);
        near.forEach(o => { if (!a.nb.includes(o.ib)) a.nb.push(o.ib); if (!nodes[o.ib].nb.includes(ia)) nodes[o.ib].nb.push(ia); });
      });
      let g = 0, gd = 1e9; nodes.forEach((n, i) => { const d = Math.hypot(n.x, n.y - H * 0.62); if (d < gd) { gd = d; g = i; } }); gate = g;
      path = []; cum = []; shown = 0; target = -1;
    };

    const retarget = (t: number) => {
      if (t === target || t < 0) return; target = t;
      const dist = nodes.map(() => Infinity), prev = nodes.map(() => -1), done = new Set<number>(); dist[gate] = 0;
      while (done.size < nodes.length) {
        let u = -1, b = Infinity; for (let i = 0; i < nodes.length; i++) if (!done.has(i) && dist[i] < b) { b = dist[i]; u = i; }
        if (u < 0 || u === t) break; done.add(u);
        for (const v of nodes[u].nb) { const nd = dist[u] + Math.hypot(nodes[u].x - nodes[v].x, nodes[u].y - nodes[v].y); if (nd < dist[v]) { dist[v] = nd; prev[v] = u; } }
      }
      const np: number[] = []; for (let n = t; n >= 0; n = prev[n]) np.unshift(n);
      if (np[0] !== gate) return;
      let k = 0; while (k < np.length && k < path.length && np[k] === path[k]) k++;
      const keep = k > 0 ? cum[k - 1] ?? 0 : 0;
      path = np; cum = [0]; for (let i = 1; i < np.length; i++) cum.push(cum[i - 1] + Math.hypot(nodes[np[i]].x - nodes[np[i - 1]].x, nodes[np[i]].y - nodes[np[i - 1]].y));
      shown = Math.min(shown, keep);
    };

    const nearestTo = (x: number, y: number) => { let b = -1, bd = 1e9; nodes.forEach((n, i) => { const d = Math.hypot(n.x - x, n.y - y); if (d < bd) { bd = d; b = i; } }); return b; };
    const pos = (n: N, t: number): [number, number] => reduce ? [n.x, n.y] : [n.x + Math.sin(t * 0.0005 + n.ph) * 4, n.y + Math.cos(t * 0.0004 + n.ph * 1.3) * 4];

    let last = 0, idleAt = 0;
    const frame = (t: number) => {
      const dt = Math.min(64, t - last); last = t;
      if (!ptr.on && t > idleAt) { idleAt = t + 4200; retarget(nearestTo(W * (0.45 + rnd() * 0.5), H * (0.15 + rnd() * 0.7))); }
      ctx.clearRect(0, 0, W, H);
      ctx.lineWidth = 1; ctx.strokeStyle = 'rgba(60,64,68,0.10)'; ctx.beginPath();
      const P = nodes.map(n => pos(n, t));
      nodes.forEach((n, i) => n.nb.forEach(j => { if (j > i) { ctx.moveTo(P[i][0], P[i][1]); ctx.lineTo(P[j][0], P[j][1]); } }));
      ctx.stroke();
      nodes.forEach((_, i) => {
        const [x, y] = P[i]; const d = ptr.on ? Math.hypot(x - ptr.x, y - ptr.y) : 1e9; const k = Math.max(0, 1 - d / 160);
        ctx.fillStyle = k > 0.01 ? `rgba(253,123,65,${0.25 + k * 0.6})` : 'rgba(60,64,68,0.2)';
        ctx.beginPath(); ctx.arc(x, y, 1.7 + k * 3, 0, 6.283); ctx.fill();
      });
      if (path.length > 1) {
        const total = cum[cum.length - 1]; shown = Math.min(total, shown + dt * 0.75);
        ctx.strokeStyle = 'rgba(253,123,65,0.55)'; ctx.lineWidth = 2; ctx.lineCap = 'round'; ctx.lineJoin = 'round'; ctx.beginPath();
        ctx.moveTo(P[path[0]][0], P[path[0]][1]);
        let hx = P[path[0]][0], hy = P[path[0]][1];
        for (let i = 1; i < path.length; i++) {
          const [x, y] = P[path[i]];
          if (cum[i] <= shown) { ctx.lineTo(x, y); hx = x; hy = y; }
          else { const f = (shown - cum[i - 1]) / (cum[i] - cum[i - 1]); const [px, py] = P[path[i - 1]]; hx = px + (x - px) * Math.max(0, f); hy = py + (y - py) * Math.max(0, f); ctx.lineTo(hx, hy); break; }
        }
        ctx.stroke();
        ctx.fillStyle = '#3c4044'; ctx.beginPath(); ctx.arc(hx, hy, 4, 0, 6.283); ctx.fill();
        if (shown >= total) { const ph = (t % 1800) / 1800; ctx.strokeStyle = `rgba(253,123,65,${1 - ph})`; ctx.lineWidth = 1.5; ctx.beginPath(); ctx.arc(hx, hy, 5 + ph * 16, 0, 6.283); ctx.stroke(); }
      }
      const g = P[gate]; ctx.fillStyle = '#3c4044'; ctx.fillRect(g[0] - 5, g[1] - 5, 10, 10);
      if (!reduce) raf = requestAnimationFrame(frame);
    };

    const move = (e: PointerEvent) => { ptr.x = e.clientX; ptr.y = e.clientY; ptr.on = true; ptr.t = performance.now(); retarget(nearestTo(ptr.x, ptr.y)); idleAt = performance.now() + 5000; };
    const leave = () => { ptr.on = false; };
    const scroll = () => document.documentElement.style.setProperty('--field', String(Math.max(0.3, 1 - scrollY / (innerHeight * 0.9))));
    const vis = () => { cancelAnimationFrame(raf); if (!document.hidden && !reduce) raf = requestAnimationFrame(frame); };
    build();
    if (reduce) { retarget(nearestTo(W * 0.75, H * 0.35)); shown = 1e9; frame(0); } else raf = requestAnimationFrame(frame);
    const rs = () => { build(); if (reduce) { retarget(nearestTo(W * 0.75, H * 0.35)); shown = 1e9; frame(0); } };
    addEventListener('resize', rs); addEventListener('pointermove', move, { passive: true }); document.addEventListener('pointerleave', leave);
    addEventListener('scroll', scroll, { passive: true }); document.addEventListener('visibilitychange', vis);
    return () => { cancelAnimationFrame(raf); removeEventListener('resize', rs); removeEventListener('pointermove', move); document.removeEventListener('pointerleave', leave); removeEventListener('scroll', scroll); document.removeEventListener('visibilitychange', vis); };
  }, []);
  return <canvas ref={ref} className="field" aria-hidden="true" />;
}
