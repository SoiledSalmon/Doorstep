import type { components } from '@doorstep/shared/api-types';

type Polygon = components['schemas']['Polygon'];
type Fix = components['schemas']['Fix'];

function inRing(lon: number, lat: number, ring: number[][]): 'inside' | 'outside' | 'boundary' {
  let inside = false;
  for (let i = 0, previous = ring.length - 1; i < ring.length; previous = i++) {
    const [x1, y1] = ring[previous];
    const [x2, y2] = ring[i];
    if (lon >= Math.min(x1, x2) && lon <= Math.max(x1, x2) && lat >= Math.min(y1, y2) &&
        lat <= Math.max(y1, y2) && Math.abs((lon - x1) * (y2 - y1) - (lat - y1) * (x2 - x1)) <= 1e-12) {
      return 'boundary';
    }
    if ((y1 > lat) !== (y2 > lat) && lon < x1 + (x2 - x1) * (lat - y1) / (y2 - y1)) inside = !inside;
  }
  return inside ? 'inside' : 'outside';
}

export function zoneContains(boundary: Polygon, fix: Pick<Fix, 'lon' | 'lat'>): boolean {
  const [outer, ...holes] = boundary.coordinates;
  return !!outer && inRing(fix.lon, fix.lat, outer) !== 'outside' &&
    holes.every(ring => inRing(fix.lon, fix.lat, ring) !== 'inside');
}
