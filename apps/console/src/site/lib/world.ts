// An illustrative settlement, generated deterministically. Not real data.
export type Pt = [number, number];
export interface Building {
  id: string; x: number; y: number; w: number; h: number; cx: number; cy: number;
  code?: string; label?: string; attrs?: string;
}
export const W = 640, H = 520;

function rng(seed: number) {
  return () => {
    seed |= 0; seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
const rnd = rng(7);
const xs = [64, 158, 268, 362, 476, 588].map(v => v + (rnd() - 0.5) * 10);
const ys = [40, 146, 250, 352, 470].map(v => v + (rnd() - 0.5) * 10);
const A = 7; // half alley width

export const buildings: Building[] = [];
const skip = new Set(['1,1', '3,2']); // open ground
for (let j = 0; j < ys.length - 1; j++) for (let i = 0; i < xs.length - 1; i++) {
  if (skip.has(`${i},${j}`)) continue;
  const x0 = xs[i] + A, x1 = xs[i + 1] - A, y0 = ys[j] + A, y1 = ys[j + 1] - A;
  const g = 4;
  const vertical = rnd() > 0.5;
  const parts = rnd() > 0.55 ? 3 : 2;
  const cuts = [0, ...Array.from({ length: parts - 1 }, (_, k) => (k + 1) / parts + (rnd() - 0.5) * 0.14), 1];
  for (let k = 0; k < parts; k++) {
    const a = cuts[k], b = cuts[k + 1];
    const bx = vertical ? x0 + (x1 - x0) * a + (k ? g / 2 : 0) : x0;
    const bw = vertical ? (x1 - x0) * (b - a) - (k ? g / 2 : 0) - (k < parts - 1 ? g / 2 : 0) : x1 - x0;
    const by = vertical ? y0 : y0 + (y1 - y0) * a + (k ? g / 2 : 0);
    const bh = vertical ? y1 - y0 : (y1 - y0) * (b - a) - (k ? g / 2 : 0) - (k < parts - 1 ? g / 2 : 0);
    buildings.push({ id: `b${buildings.length}`, x: bx, y: by, w: bw, h: bh, cx: bx + bw / 2, cy: by + bh / 2 });
  }
}

// Alley lattice
const nid = (i: number, j: number) => j * xs.length + i;
export const nodes: Pt[] = [];
for (let j = 0; j < ys.length; j++) for (let i = 0; i < xs.length; i++) nodes.push([xs[i], ys[j]]);
const removed = new Set(['2,1-3,1', '3,2-3,3', '0,3-0,4', '4,0-5,0']);
export const edges: [number, number][] = [];
for (let j = 0; j < ys.length; j++) for (let i = 0; i < xs.length; i++) {
  if (i + 1 < xs.length && !removed.has(`${i},${j}-${i + 1},${j}`)) edges.push([nid(i, j), nid(i + 1, j)]);
  if (j + 1 < ys.length && !removed.has(`${i},${j}-${i},${j + 1}`)) edges.push([nid(i, j), nid(i, j + 1)]);
}
const adj: number[][] = nodes.map(() => []);
edges.forEach(([a, b]) => { adj[a].push(b); adj[b].push(a); });
const d2 = (a: Pt, b: Pt) => Math.hypot(a[0] - b[0], a[1] - b[1]);

export const gate: Pt = [18, ys[2]];
const gateNode = nid(0, 2);
export const M_PER_UNIT = 0.42;

// Dijkstra from the gate
const dist = nodes.map(() => Infinity), prev = nodes.map(() => -1);
dist[gateNode] = 0;
const todo = new Set(nodes.map((_, i) => i));
while (todo.size) {
  let u = -1, best = Infinity;
  todo.forEach(n => { if (dist[n] < best) { best = dist[n]; u = n; } });
  if (u < 0) break; todo.delete(u);
  for (const v of adj[u]) { const nd = dist[u] + d2(nodes[u], nodes[v]); if (nd < dist[v]) { dist[v] = nd; prev[v] = u; } }
}

const clamp = (v: number, a: number, b: number) => Math.max(a, Math.min(b, v));
export interface Route { points: Pt[]; entrance: Pt; metres: number; steps: string[]; minutes: number }
export function routeTo(b: Building): Route | null {
  let bestN = -1, bestD = Infinity;
  nodes.forEach((n, i) => {
    if (!isFinite(dist[i])) return;
    const ex = clamp(n[0], b.x, b.x + b.w), ey = clamp(n[1], b.y, b.y + b.h);
    const dd = Math.hypot(n[0] - ex, n[1] - ey) + dist[i] * 0.02;
    if (dd < bestD) { bestD = dd; bestN = i; }
  });
  if (bestN < 0) return null;
  const chain: number[] = [];
  for (let n = bestN; n >= 0; n = prev[n]) chain.unshift(n);
  const pts: Pt[] = [gate, ...chain.map(n => nodes[n])];
  const n = nodes[bestN];
  const entrance: Pt = [clamp(n[0], b.x, b.x + b.w), clamp(n[1], b.y, b.y + b.h)];
  pts.push(entrance);
  // merge collinear points
  const simp: Pt[] = [pts[0]];
  for (let i = 1; i < pts.length - 1; i++) {
    const a = simp[simp.length - 1], c = pts[i + 1], m = pts[i];
    const cross = (m[0] - a[0]) * (c[1] - m[1]) - (m[1] - a[1]) * (c[0] - m[0]);
    if (Math.abs(cross) > 1) simp.push(m);
  }
  simp.push(pts[pts.length - 1]);
  let len = 0; const steps: string[] = [];
  const compass = (dx: number, dy: number) => ['north', 'north-east', 'east', 'south-east', 'south', 'south-west', 'west', 'north-west'][Math.round(((Math.atan2(dx, -dy) * 180) / Math.PI + 360) % 360 / 45) % 8];
  let pd: Pt | null = null;
  for (let i = 0; i < simp.length - 1; i++) {
    const dx = simp[i + 1][0] - simp[i][0], dy = simp[i + 1][1] - simp[i][1];
    const l = Math.hypot(dx, dy); len += l;
    const m = Math.max(5, Math.round((l * M_PER_UNIT) / 5) * 5);
    if (i === simp.length - 2) steps.push(`Final approach, ${m} m to the entrance`);
    else if (!pd) steps.push(`Enter at the gate and head ${compass(dx, dy)} for ${m} m`);
    else {
      const cr = pd[0] * dy - pd[1] * dx;
      steps.push(`Turn ${cr > 0 ? 'right' : 'left'}, continue ${compass(dx, dy)} for ${m} m`);
    }
    pd = [dx, dy];
  }
  const metres = Math.round((len * M_PER_UNIT) / 5) * 5;
  return { points: simp, entrance, metres, steps, minutes: Math.max(1, Math.round(metres / 75)) };
}

// Sample registry: a handful of coded buildings
import { makeCode } from './code';
const picks: [number, string, string][] = [
  [3, '4K7M', 'Blue door, water tank on the roof'],
  [8, '9QX2', 'Two floors, tin roof, shop at ground level'],
  [13, 'B6TN', 'Green gate, next to the temple steps'],
  [18, '2WJ8', 'Corner house, red shutters'],
  [23, 'R5E1', 'Three floors, outside staircase'],
  [28, '7HV4', 'Clinic, white wall, near the open ground'],
];
picks.forEach(([i, body, attrs]) => {
  const b = buildings[i % buildings.length];
  b.code = makeCode('DS', body); b.label = `Lane ${(i % 6) + 1}, house ${10 + i}`; b.attrs = attrs;
});
export const coded = buildings.filter(b => b.code);
export const byCode = (c: string) => coded.find(b => b.code === c) ?? null;
export const ROUTES = new Map(coded.map(b => [b.id, routeTo(b)]));
// One building with a code that no alley reaches: shows the refusal path
export const unreachable: Building = (() => {
  const b = buildings[buildings.length - 2];
  return { ...b, code: makeCode('DS', 'C4M7'), label: 'Lane 6, house 3', attrs: 'Behind the water pump, no marked path yet' };
})();
export const alleyPath = () => edges.map(([a, b]) => `M${nodes[a][0]} ${nodes[a][1]}L${nodes[b][0]} ${nodes[b][1]}`).join('');
export const nearestCoded = (p: Pt, n = 3) =>
  [...coded].map(b => ({ b, d: Math.hypot(b.cx - p[0], b.cy - p[1]) * M_PER_UNIT })).sort((a, b) => a.d - b.d).slice(0, n);
