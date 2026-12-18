import { useEffect, useMemo, useRef, useState, type MouseEvent as ReactMouseEvent } from 'react';
import type { components } from '@doorstep/shared/api-types';

type Zone = components['schemas']['Zone'];
type Structure = components['schemas']['Structure'];
export type MapBuilding = Pick<Structure, 'id' | 'code' | 'landmarkName' | 'centroid' | 'footprint' | 'status'>;
type AccessPoint = components['schemas']['AccessPoint'];
type EdgeFeature = components['schemas']['GraphEdgeCollection']['features'][number];

export type MapFilter = 'all' | 'confirmed' | 'pending_review' | 'candidate';

const WIDTH = 1000;
const PAD = 28;
const MAX_ZOOM = 24;

const STATUS_FILL: Record<string, string> = {
  confirmed: 'rgba(111, 191, 139, 0.55)',
  pending_review: 'rgba(230, 180, 80, 0.55)',
  candidate: 'rgba(237, 191, 155, 0.45)',
  retired: 'rgba(107, 113, 120, 0.35)',
};
const STATUS_STROKE: Record<string, string> = {
  confirmed: '#6fbf8b',
  pending_review: '#e6b450',
  candidate: '#edbf9b',
  retired: '#6b7178',
};

type Bounds = { minLon: number; maxLon: number; minLat: number; maxLat: number };

function collectBounds(zones: Zone[], structures: MapBuilding[], accessPoints: AccessPoint[],
                       edges: EdgeFeature[], pin?: { lon: number; lat: number }): Bounds {
  const lons: number[] = [];
  const lats: number[] = [];
  const push = (lon: number, lat: number) => { lons.push(lon); lats.push(lat); };

  for (const zone of zones) {
    for (const ring of zone.boundary.coordinates) for (const [lon, lat] of ring) push(lon, lat);
  }
  for (const s of structures) {
    if (s.footprint) for (const ring of s.footprint.coordinates) for (const [lon, lat] of ring) push(lon, lat);
    push(s.centroid.coordinates[0], s.centroid.coordinates[1]);
  }
  for (const ap of accessPoints) push(ap.location.coordinates[0], ap.location.coordinates[1]);
  for (const edge of edges) for (const [lon, lat] of edge.geometry.coordinates) push(lon, lat);
  // Keep the capture point in view, including when it comes from the phone's GPS.
  if (pin) push(pin.lon, pin.lat);

  if (!lons.length) return { minLon: 0, maxLon: 1, minLat: 0, maxLat: 1 };
  return {
    minLon: Math.min(...lons), maxLon: Math.max(...lons),
    minLat: Math.min(...lats), maxLat: Math.max(...lats),
  };
}

// Zoom window: k = magnification, cx/cy = window centre as a fraction of the
// full extent (0..1). Keeping the drawing in fixed user units means labels and
// strokes stay the same size on screen however far you zoom in.
type View = { k: number; cx: number; cy: number };

const clampCentre = (value: number, k: number) =>
  k <= 1 ? 0.5 : Math.min(Math.max(value, 0.5 / k), 1 - 0.5 / k);

export function MapCanvas<T extends MapBuilding>({
  zones, structures, accessPoints, edges, selectedId, onSelect, filter, onPick, pin,
}: {
  zones: Zone[];
  structures: T[];
  accessPoints: AccessPoint[];
  edges: EdgeFeature[];
  selectedId?: string;
  onSelect: (structure: T) => void;
  filter: MapFilter;
  onPick?: (lon: number, lat: number) => void;
  pin?: { lon: number; lat: number };
}) {
  const bounds = useMemo(
    () => collectBounds(zones, structures, accessPoints, edges, pin),
    [zones, structures, accessPoints, edges, pin?.lon, pin?.lat],
  );

  const baseSpanLon = Math.max(bounds.maxLon - bounds.minLon, 1e-6);
  const baseSpanLat = Math.max(bounds.maxLat - bounds.minLat, 1e-6);

  // Height comes from the full extent so the frame never jumps while zooming.
  const latScale = Math.cos(((bounds.minLat + bounds.maxLat) / 2) * Math.PI / 180);
  const ratio = (baseSpanLat * latScale) / baseSpanLon;
  const HEIGHT = Math.round(WIDTH * Math.min(Math.max(ratio, 0.45), 1.4));

  const [view, setView] = useState<View>({ k: 1, cx: 0.5, cy: 0.5 });
  const svgRef = useRef<SVGSVGElement | null>(null);
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const drag = useRef<{ x: number; y: number; cx: number; cy: number; k: number } | null>(null);
  const pinch = useRef<{ dist: number; k: number } | null>(null);
  const lastPanEnd = useRef(0);
  const captured = useRef(false);
  const lastPin = useRef('');

  const k = view.k;
  const spanLon = baseSpanLon / k;
  const spanLat = baseSpanLat / k;
  const cx = clampCentre(view.cx, k);
  const cy = clampCentre(view.cy, k);
  const minLon = bounds.minLon + cx * baseSpanLon - spanLon / 2;
  const maxLat = bounds.minLat + cy * baseSpanLat + spanLat / 2;

  // A capture point that lands outside the current window refits the map.
  useEffect(() => {
    if (!pin) return;
    const key = `${pin.lon},${pin.lat}`;
    if (lastPin.current === key) return;
    lastPin.current = key;
    setView(current => {
      if (current.k === 1) return current;
      const cxn = clampCentre(current.cx, current.k);
      const cyn = clampCentre(current.cy, current.k);
      const halfLon = baseSpanLon / current.k / 2;
      const halfLat = baseSpanLat / current.k / 2;
      const centreLon = bounds.minLon + cxn * baseSpanLon;
      const centreLat = bounds.minLat + cyn * baseSpanLat;
      const inside = pin.lon >= centreLon - halfLon && pin.lon <= centreLon + halfLon
        && pin.lat >= centreLat - halfLat && pin.lat <= centreLat + halfLat;
      return inside ? current : { k: 1, cx: 0.5, cy: 0.5 };
    });
  }, [pin?.lon, pin?.lat, baseSpanLon, baseSpanLat, bounds.minLon, bounds.minLat]);

  const project = (lon: number, lat: number): [number, number] => {
    const x = PAD + ((lon - minLon) / spanLon) * (WIDTH - PAD * 2);
    const y = PAD + ((maxLat - lat) / spanLat) * (HEIGHT - PAD * 2);
    return [x, y];
  };

  const unproject = (px: number, py: number): [number, number] => {
    const lon = minLon + px * spanLon;
    const lat = maxLat - py * spanLat;
    return [lon, lat];
  };

  const ringPath = (ring: number[][]) =>
    ring.map(([lon, lat], i) => {
      const [x, y] = project(lon, lat);
      return `${i === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`;
    }).join(' ') + ' Z';

  // Zoom so the point under (px, py) — fractions of the frame — stays put.
  const zoomTo = (targetK: number, px: number, py: number) => {
    setView(current => {
      const nextK = Math.min(MAX_ZOOM, Math.max(1, targetK));
      if (Math.abs(nextK - current.k) < 1e-4) return current;
      const cxn = clampCentre(current.cx, current.k);
      const cyn = clampCentre(current.cy, current.k);
      const [lonAt, latAt] = [
        bounds.minLon + cxn * baseSpanLon - baseSpanLon / current.k / 2 + px * (baseSpanLon / current.k),
        bounds.minLat + cyn * baseSpanLat + baseSpanLat / current.k / 2 - py * (baseSpanLat / current.k),
      ];
      const nextSpanLon = baseSpanLon / nextK;
      const nextSpanLat = baseSpanLat / nextK;
      const nextCx = (lonAt + nextSpanLon / 2 - px * nextSpanLon - bounds.minLon) / baseSpanLon;
      const nextCy = (latAt - nextSpanLat / 2 + py * nextSpanLat - bounds.minLat) / baseSpanLat;
      return { k: nextK, cx: clampCentre(nextCx, nextK), cy: clampCentre(nextCy, nextK) };
    });
  };

  const zoomToRef = useRef(zoomTo);
  zoomToRef.current = zoomTo;
  const kRef = useRef(k);
  kRef.current = k;

  // Wheel must be a native non-passive listener, otherwise the page scrolls.
  useEffect(() => {
    const svg = svgRef.current;
    if (!svg) return;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      const rect = svg.getBoundingClientRect();
      const px = (event.clientX - rect.left) / rect.width;
      const py = (event.clientY - rect.top) / rect.height;
      const factor = Math.exp(-event.deltaY * 0.0016);
      zoomToRef.current(kRef.current * factor, px, py);
    };
    svg.addEventListener('wheel', onWheel, { passive: false });
    return () => svg.removeEventListener('wheel', onWheel);
  }, []);

  const handlePointerDown = (event: React.PointerEvent<SVGSVGElement>) => {
    if (event.pointerType === 'mouse' && event.button !== 0) return;
    // Do not capture here: capturing on pointerdown retargets the click to the
    // SVG, so the building under the pointer never receives it.
    pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (pointers.current.size === 1) {
      drag.current = { x: event.clientX, y: event.clientY, cx, cy, k };
      captured.current = false;
    } else if (pointers.current.size === 2) {
      const [a, b] = [...pointers.current.values()];
      pinch.current = { dist: Math.hypot(a.x - b.x, a.y - b.y) || 1, k };
      drag.current = null;
    }
  };

  const handlePointerMove = (event: React.PointerEvent<SVGSVGElement>) => {
    if (!pointers.current.has(event.pointerId)) return;
    pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY });

    if (pointers.current.size === 2 && pinch.current) {
      const [a, b] = [...pointers.current.values()];
      const dist = Math.hypot(a.x - b.x, a.y - b.y) || 1;
      const rect = event.currentTarget.getBoundingClientRect();
      const px = ((a.x + b.x) / 2 - rect.left) / rect.width;
      const py = ((a.y + b.y) / 2 - rect.top) / rect.height;
      zoomTo(pinch.current.k * (dist / pinch.current.dist), px, py);
      return;
    }

    const start = drag.current;
    if (!start) return;
    const rect = event.currentTarget.getBoundingClientRect();
    const dx = (event.clientX - start.x) / rect.width;
    const dy = (event.clientY - start.y) / rect.height;
    if (Math.abs(event.clientX - start.x) + Math.abs(event.clientY - start.y) > 4) {
      // Only now is this a drag, so it is safe to capture the pointer.
      if (!captured.current) {
        event.currentTarget.setPointerCapture(event.pointerId);
        captured.current = true;
      }
      lastPanEnd.current = performance.now();
    }
    setView({ k: start.k, cx: clampCentre(start.cx - dx / start.k, start.k), cy: clampCentre(start.cy + dy / start.k, start.k) });
  };

  const endPointer = (event: React.PointerEvent<SVGSVGElement>) => {
    pointers.current.delete(event.pointerId);
    if (pointers.current.size < 2) pinch.current = null;
    if (pointers.current.size === 0) drag.current = null;
  };

  const justPanned = () => performance.now() - lastPanEnd.current < 250;

  const handleClick = (event: ReactMouseEvent<SVGSVGElement>) => {
    if (!onPick || justPanned()) return;
    const rect = event.currentTarget.getBoundingClientRect();
    const px = (event.clientX - rect.left) / rect.width;
    const py = (event.clientY - rect.top) / rect.height;
    const [lon, lat] = unproject(px, py);
    onPick(Number(lon.toFixed(6)), Number(lat.toFixed(6)));
  };

  const visible = structures.filter(s => filter === 'all' ? s.status !== 'retired' : s.status === filter);
  const retired = structures.filter(s => s.status === 'retired');

  return (
    <>
      <svg ref={svgRef} viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label="Settlement map"
        onClick={handleClick}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={endPointer}
        onPointerCancel={endPointer}
        onDoubleClick={event => {
          const rect = event.currentTarget.getBoundingClientRect();
          zoomTo(k * 2, (event.clientX - rect.left) / rect.width, (event.clientY - rect.top) / rect.height);
        }}
        style={{ touchAction: 'none', userSelect: 'none', cursor: onPick ? 'crosshair' : 'grab' }}>
        <defs>
          <pattern id="grid" width="40" height="40" patternUnits="userSpaceOnUse">
            <path d="M40 0H0V40" fill="none" stroke="rgba(255,255,255,0.04)" strokeWidth="1" />
          </pattern>
        </defs>
        <rect width={WIDTH} height={HEIGHT} fill="url(#grid)" />

        {/* zone boundaries */}
        {zones.map(zone => (
          <g key={zone.id}>
            {zone.boundary.coordinates.map((ring, i) => (
              <path key={i} d={ringPath(ring)} fill="rgba(253,123,65,0.03)"
                stroke="rgba(253,123,65,0.35)" strokeWidth={1.5} strokeDasharray="7 6" />
            ))}
          </g>
        ))}

        {/* walking paths (published graph) */}
        {edges.map(edge => {
          const [a, b] = edge.geometry.coordinates;
          const [x1, y1] = project(a[0], a[1]);
          const [x2, y2] = project(b[0], b[1]);
          return <line key={edge.id} x1={x1} y1={y1} x2={x2} y2={y2}
            stroke="rgba(243,240,234,0.22)" strokeWidth={3} strokeLinecap="round" />;
        })}

        {/* retired buildings, faint */}
        {retired.map(s => s.footprint && (
          <g key={s.id}>
            {s.footprint.coordinates.map((ring, i) => (
              <path key={i} d={ringPath(ring)} fill={STATUS_FILL.retired} stroke={STATUS_STROKE.retired}
                strokeWidth={1} strokeDasharray="4 4" />
            ))}
          </g>
        ))}

        {/* live buildings */}
        {visible.map(s => {
          const selected = s.id === selectedId;
          const [cxScreen, cyScreen] = project(s.centroid.coordinates[0], s.centroid.coordinates[1]);
          return (
            <g key={s.id} className={`building${selected ? ' selected' : ''}`}
              onClick={event => { event.stopPropagation(); if (!justPanned()) onSelect(s); }}
              role="button" tabIndex={0} aria-label={s.landmarkName || s.code || 'Building'}
              onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onSelect(s); } }}>
              {s.footprint
                ? s.footprint.coordinates.map((ring, i) => (
                  <path key={i} d={ringPath(ring)} fill={STATUS_FILL[s.status]}
                    stroke={selected ? '#fd7b41' : STATUS_STROKE[s.status]} strokeWidth={selected ? 2.5 : 1.4} />
                ))
                : <circle cx={cxScreen} cy={cyScreen} r={7} fill={STATUS_FILL[s.status]} stroke={STATUS_STROKE[s.status]} strokeWidth={1.4} />}
              {(s.landmarkName || s.code) && (
                <text x={cxScreen} y={cyScreen} textAnchor="middle" dominantBaseline="middle"
                  fontSize={11} fontFamily="var(--mono)" fill="#f4f1ec"
                  stroke="rgba(20, 23, 26, 0.92)" strokeWidth={3.5} paintOrder="stroke"
                  pointerEvents="none" fontWeight={600}>
                  {s.code ?? ''}
                </text>
              )}
            </g>
          );
        })}

        {/* access points */}
        {accessPoints.map(ap => {
          const [x, y] = project(ap.location.coordinates[0], ap.location.coordinates[1]);
          return (
            <g key={ap.id}>
              <rect x={x - 5} y={y - 5} width={10} height={10} transform={`rotate(45 ${x} ${y})`}
                fill="#fd7b41" stroke="#14171a" strokeWidth={1.5} />
              <text x={x} y={y + 18} textAnchor="middle" fontSize={10} fontFamily="var(--mono)"
                fill="rgba(243,240,234,0.65)">{ap.label}</text>
            </g>
          );
        })}
        {/* pending capture point */}
        {pin && (() => {
          const [x, y] = project(pin.lon, pin.lat);
          return (
            <g pointerEvents="none">
              <circle cx={x} cy={y} r={11} fill="rgba(253,123,65,0.20)" />
              <line x1={x} y1={y} x2={x} y2={y - 18} stroke="#fd7b41" strokeWidth={2} />
              <circle cx={x} cy={y} r={5} fill="#fd7b41" stroke="#14171a" strokeWidth={1.5} />
            </g>
          );
        })()}
      </svg>

      <div className="map-zoom">
        <button type="button" className="chip" aria-label="Zoom out"
          onClick={() => zoomTo(k / 1.6, 0.5, 0.5)}>−</button>
        <button type="button" className="chip" aria-label="Zoom in"
          onClick={() => zoomTo(k * 1.6, 0.5, 0.5)}>+</button>
        <button type="button" className="chip" aria-label="Reset view"
          onClick={() => setView({ k: 1, cx: 0.5, cy: 0.5 })}>{k > 1 ? 'Reset' : 'Fit'}</button>
      </div>
    </>
  );
}
