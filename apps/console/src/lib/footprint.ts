type Point = { lon: number; lat: number; accuracyM: number };
type Building = { footprint?: { coordinates: number[][][] } | null };

// Local metre projection for campus distances. Negative means inside the outline.
function signedDistance(building: Building, point: Point) {
  const scale = 111195 * Math.cos(point.lat * Math.PI / 180);
  let inside = false;
  let distance = Infinity;
  for (const ring of building.footprint?.coordinates ?? []) {
    for (let i = 1; i < ring.length; i++) {
      const x = (ring[i - 1][0] - point.lon) * scale;
      const y = (ring[i - 1][1] - point.lat) * 111195;
      const dx = (ring[i][0] - ring[i - 1][0]) * scale;
      const dy = (ring[i][1] - ring[i - 1][1]) * 111195;
      if (!dx && !dy) continue;
      if ((y > 0) !== (y + dy > 0) && x - y * dx / dy > 0) inside = !inside;
      const t = Math.max(0, Math.min(1, -(x * dx + y * dy) / (dx * dx + dy * dy)));
      distance = Math.min(distance, Math.hypot(x + t * dx, y + t * dy));
    }
  }
  return inside ? -distance : distance;
}

export function rankBuildings<T extends Building>(buildings: T[], point: Point) {
  const hits = buildings.map(building => ({ building, distance: signedDistance(building, point) }))
    .filter(hit => hit.distance <= 100).sort((a, b) => a.distance - b.distance);
  const nearest = hits[0]?.building;
  const confidence = !nearest ? 'none'
    : hits[1]?.distance <= point.accuracyM ? 'ambiguous'
    : hits[0].distance < -point.accuracyM ? 'inside' : 'nearby';
  return { nearest, confidence };
}
