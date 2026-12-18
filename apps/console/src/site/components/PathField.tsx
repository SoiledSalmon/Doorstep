import { useEffect, useRef } from 'react';

// Living background: a footpath graph where orange routes strike and fade like smooth lightning bolts.
export function PathField() {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const cv = ref.current!, ctx = cv.getContext('2d')!;
    let W = 0, H = 0, dpr = 1, raf = 0;

    type N = { x: number; y: number; ph: number; nb: number[] };
    type Fork = { from: number; to: number; atDist: number };
    type Bolt = {
      path: number[];
      cum: number[];
      total: number;
      head: number;
      tail: number;
      speed: number;
      life: number;
      hold: number;
      alpha: number;
      width: number;
      forks: Fork[];
      primary?: boolean;
    };

    let nodes: N[] = [];
    let gate = 0;
    let bolts: Bolt[] = [];
    let pointerTarget = -1;
    const ptr = { x: -1, y: -1, t: 0, on: false };
    let seed = 11;
    const rnd = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };

    const shortestPath = (from: number, to: number): number[] => {
      if (from < 0 || to < 0 || from === to) return [];
      const dist = nodes.map(() => Infinity);
      const prev = nodes.map(() => -1);
      const done = new Set<number>();
      dist[from] = 0;
      while (done.size < nodes.length) {
        let u = -1, b = Infinity;
        for (let i = 0; i < nodes.length; i++) if (!done.has(i) && dist[i] < b) { b = dist[i]; u = i; }
        if (u < 0 || u === to) break;
        done.add(u);
        for (const v of nodes[u].nb) {
          const d = Math.hypot(nodes[u].x - nodes[v].x, nodes[u].y - nodes[v].y);
          const nd = dist[u] + d * (0.84 + ((u * 7 + v * 13) % 7) * 0.06);
          if (nd < dist[v]) { dist[v] = nd; prev[v] = u; }
        }
      }
      const np: number[] = [];
      for (let n = to; n >= 0; n = prev[n]) np.unshift(n);
      return np[0] === from && np.length > 1 ? np : [];
    };

    const makeBolt = (from: number, to: number, primary = false): Bolt | null => {
      const path = shortestPath(from, to);
      if (path.length < 2) return null;
      const cum = [0];
      for (let i = 1; i < path.length; i++) {
        const a = nodes[path[i - 1]], b = nodes[path[i]];
        cum.push(cum[i - 1] + Math.hypot(b.x - a.x, b.y - a.y));
      }
      const forks: Fork[] = [];
      for (let i = 1; i < path.length - 1; i++) {
        if (rnd() > 0.5) continue;
        const u = path[i];
        const choices = nodes[u].nb.filter(v => v !== path[i - 1] && v !== path[i + 1]);
        if (choices.length) forks.push({ from: u, to: choices[Math.floor(rnd() * choices.length)], atDist: cum[i] });
      }
      return {
        path,
        cum,
        total: cum[cum.length - 1],
        head: 0,
        tail: 0,
        speed: primary ? 2.4 : 1.7 + rnd() * 0.9,
        life: 0,
        hold: primary ? 850 : 350 + rnd() * 300,
        alpha: 1,
        width: primary ? 1.45 : 1.1 + rnd() * 0.3,
        forks,
        primary,
      };
    };

    const nearestTo = (x: number, y: number) => {
      let b = -1, bd = 1e9;
      nodes.forEach((n, i) => {
        const d = Math.hypot(n.x - x, n.y - y);
        if (d < bd) { bd = d; b = i; }
      });
      return b;
    };

    const build = () => {
      W = innerWidth; H = innerHeight; dpr = Math.min(1.5, devicePixelRatio || 1);
      cv.width = W * dpr; cv.height = H * dpr; ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      const cell = W < 700 ? 84 : 104;
      seed = 11;
      nodes = [];
      for (let j = -1; j * cell < H + cell; j++) {
        for (let i = -1; i * cell < W + cell; i++) {
          nodes.push({
            x: (i + 0.5 + (rnd() - 0.5) * 0.75) * cell,
            y: (j + 0.5 + (rnd() - 0.5) * 0.75) * cell,
            ph: rnd() * 6.28,
            nb: [],
          });
        }
      }
      nodes.forEach((a, ia) => {
        const near = nodes
          .map((b, ib) => ({ ib, d: Math.hypot(a.x - b.x, a.y - b.y) }))
          .filter(o => o.ib !== ia && o.d < cell * 1.55)
          .sort((p, q) => p.d - q.d)
          .slice(0, 3);
        near.forEach(o => {
          if (!a.nb.includes(o.ib)) a.nb.push(o.ib);
          if (!nodes[o.ib].nb.includes(ia)) nodes[o.ib].nb.push(ia);
        });
      });
      let g = 0, gd = 1e9;
      nodes.forEach((n, i) => {
        const d = Math.hypot(n.x, n.y - H * 0.62);
        if (d < gd) { gd = d; g = i; }
      });
      gate = g;
      bolts = [];
      pointerTarget = -1;
    };

    const spawnAmbientBolt = () => {
      if (!nodes.length) return;
      const fromGate = rnd() < 0.55;
      const origin = fromGate ? gate : nearestTo(W * (0.05 + rnd() * 0.5), H * (0.1 + rnd() * 0.8));
      const dest = nearestTo(W * (0.25 + rnd() * 0.7), H * (0.08 + rnd() * 0.84));
      const bolt = makeBolt(origin, dest, false);
      if (bolt) bolts.push(bolt);
      if (bolts.length > 3) bolts = bolts.slice(-3);
    };

    const pointAlong = (bolt: Bolt, P: [number, number][], dist: number): [number, number] => {
      const clamped = Math.max(0, Math.min(bolt.total, dist));
      for (let i = 1; i < bolt.path.length; i++) {
        if (bolt.cum[i] >= clamped) {
          const span = Math.max(1e-6, bolt.cum[i] - bolt.cum[i - 1]);
          const f = (clamped - bolt.cum[i - 1]) / span;
          const [ax, ay] = P[bolt.path[i - 1]];
          const [bx, by] = P[bolt.path[i]];
          return [ax + (bx - ax) * f, ay + (by - ay) * f];
        }
      }
      return P[bolt.path[bolt.path.length - 1]];
    };

    const strokeSegmentRange = (bolt: Bolt, P: [number, number][], startD: number, endD: number) => {
      if (endD <= startD) return;
      ctx.beginPath();
      const [sx, sy] = pointAlong(bolt, P, startD);
      ctx.moveTo(sx, sy);
      for (let i = 1; i < bolt.path.length; i++) {
        const d = bolt.cum[i];
        if (d > startD && d < endD) {
          const [vx, vy] = P[bolt.path[i]];
          ctx.lineTo(vx, vy);
        }
      }
      const [ex, ey] = pointAlong(bolt, P, endD);
      ctx.lineTo(ex, ey);
      ctx.stroke();
    };

    let last = 0;
    let nextStrikeAt = 0;
    let targetOpacity = 1;
    let currentOpacity = 1;

    const frame = (t: number) => {
      const dt = last ? Math.min(50, t - last) : 16;
      last = t;

      // Smoothly interpolate canvas opacity without touching :root CSS variables on scroll
      if (Math.abs(currentOpacity - targetOpacity) > 0.005) {
        currentOpacity += (targetOpacity - currentOpacity) * 0.18;
        cv.style.opacity = currentOpacity.toFixed(3);
      }

      if (t >= nextStrikeAt) {
        spawnAmbientBolt();
        nextStrikeAt = t + 1600 + rnd() * 1200;
      }

      ctx.clearRect(0, 0, W, H);
      const P: [number, number][] = new Array(nodes.length);
      for (let i = 0; i < nodes.length; i++) {
        const n = nodes[i];
        P[i] = [n.x + Math.sin(t * 0.0007 + n.ph) * 4, n.y + Math.cos(t * 0.00055 + n.ph * 1.3) * 4];
      }

      // Base footpath graph
      ctx.lineWidth = 1;
      ctx.strokeStyle = 'rgba(60,64,68,0.11)';
      ctx.beginPath();
      for (let i = 0; i < nodes.length; i++) {
        const nb = nodes[i].nb;
        for (let k = 0; k < nb.length; k++) {
          const j = nb[k];
          if (j > i) { ctx.moveTo(P[i][0], P[i][1]); ctx.lineTo(P[j][0], P[j][1]); }
        }
      }
      ctx.stroke();

      // Graph nodes
      for (let i = 0; i < nodes.length; i++) {
        const [x, y] = P[i];
        const d = ptr.on ? Math.hypot(x - ptr.x, y - ptr.y) : 1e9;
        const k = Math.max(0, 1 - d / 160);
        ctx.fillStyle = k > 0.01 ? `rgba(253,123,65,${0.25 + k * 0.6})` : 'rgba(60,64,68,0.22)';
        ctx.beginPath();
        ctx.arc(x, y, 1.7 + k * 3, 0, 6.283);
        ctx.fill();
      }

      // Lightning-bolt routes
      const alive: Bolt[] = [];
      for (const bolt of bolts) {
        if (bolt.head < bolt.total) {
          bolt.head = Math.min(bolt.total, bolt.head + dt * bolt.speed);
        } else {
          bolt.life += dt;
          if (bolt.life > bolt.hold) {
            bolt.tail = Math.min(bolt.total, bolt.tail + dt * bolt.speed * 1.15);
            bolt.alpha = Math.max(0, 1 - (bolt.life - bolt.hold) / 680);
          }
        }
        if (bolt.alpha <= 0.01) continue;
        alive.push(bolt);

        const a = bolt.alpha;
        ctx.lineCap = 'round';
        ctx.lineJoin = 'round';

        // Secondary lightning forks off intermediate vertices
        for (const fork of bolt.forks) {
          if (bolt.head < fork.atDist || bolt.tail > fork.atDist) continue;
          const progress = Math.min(1, (bolt.head - fork.atDist) / 55);
          const [fx, fy] = P[fork.from];
          const [tx, ty] = P[fork.to];
          ctx.strokeStyle = `rgba(253,155,108,${0.22 * a * (1 - progress * 0.25)})`;
          ctx.lineWidth = 0.9;
          ctx.beginPath();
          ctx.moveTo(fx, fy);
          ctx.lineTo(fx + (tx - fx) * progress * 0.72, fy + (ty - fy) * progress * 0.72);
          ctx.stroke();
        }

        // Subtle warm outer aura
        ctx.strokeStyle = `rgba(253,155,108,${0.12 * a})`;
        ctx.lineWidth = bolt.width * 2.5;
        strokeSegmentRange(bolt, P, bolt.tail, bolt.head);

        // Light orange background arc
        ctx.strokeStyle = `rgba(253,142,88,${0.46 * a})`;
        ctx.lineWidth = bolt.width;
        strokeSegmentRange(bolt, P, bolt.tail, bolt.head);

        // Gentle bright surge near the moving tip
        if (bolt.head > 8 && a > 0.15) {
          const surgeStart = Math.max(bolt.tail, bolt.head - 110);
          ctx.strokeStyle = `rgba(255,212,182,${0.65 * a})`;
          ctx.lineWidth = Math.max(0.85, bolt.width * 0.65);
          strokeSegmentRange(bolt, P, surgeStart, bolt.head);
        }

        // Soft leading tip + destination ring
        const [hx, hy] = pointAlong(bolt, P, bolt.head);
        ctx.fillStyle = `rgba(253,142,88,${0.55 * a})`;
        ctx.beginPath();
        ctx.arc(hx, hy, bolt.primary ? 3.4 : 2.8, 0, 6.283);
        ctx.fill();
        ctx.fillStyle = `rgba(94,98,102,${0.55 * a})`;
        ctx.beginPath();
        ctx.arc(hx, hy, 1.6, 0, 6.283);
        ctx.fill();

        if (bolt.head >= bolt.total) {
          const ph = Math.min(1, bolt.life / 850);
          ctx.strokeStyle = `rgba(253,142,88,${(1 - ph) * a * 0.48})`;
          ctx.lineWidth = 1.1;
          ctx.beginPath();
          ctx.arc(hx, hy, 3 + ph * 16, 0, 6.283);
          ctx.stroke();
        }
      }
      bolts = alive;

      // Gate marker
      const g = P[gate];
      if (g) {
        ctx.fillStyle = '#3c4044';
        ctx.fillRect(g[0] - 5, g[1] - 5, 10, 10);
      }

      raf = requestAnimationFrame(frame);
    };

    const move = (e: PointerEvent) => {
      ptr.x = e.clientX;
      ptr.y = e.clientY;
      ptr.on = true;
      ptr.t = performance.now();
      const target = nearestTo(ptr.x, ptr.y);
      if (target !== pointerTarget && target >= 0) {
        pointerTarget = target;
        const bolt = makeBolt(gate, target, true);
        if (bolt) {
          bolts = [...bolts.filter(b => !b.primary).slice(-2), bolt];
        }
      }
    };
    const leave = () => { ptr.on = false; };
    const scroll = () => { targetOpacity = Math.max(0.32, 1 - scrollY / (innerHeight * 0.9)); };
    const vis = () => {
      cancelAnimationFrame(raf);
      last = 0;
      if (!document.hidden) raf = requestAnimationFrame(frame);
    };

    build();
    spawnAmbientBolt();
    nextStrikeAt = performance.now() + 1400;
    raf = requestAnimationFrame(frame);

    const rs = () => { build(); spawnAmbientBolt(); };

    addEventListener('resize', rs);
    addEventListener('pointermove', move, { passive: true });
    document.addEventListener('pointerleave', leave);
    addEventListener('scroll', scroll, { passive: true });
    document.addEventListener('visibilitychange', vis);
    return () => {
      cancelAnimationFrame(raf);
      removeEventListener('resize', rs);
      removeEventListener('pointermove', move);
      document.removeEventListener('pointerleave', leave);
      removeEventListener('scroll', scroll);
      document.removeEventListener('visibilitychange', vis);
    };
  }, []);

  return <canvas ref={ref} className="field" aria-hidden="true" />;
}
