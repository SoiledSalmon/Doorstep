import assert from 'node:assert/strict';
import { test } from 'node:test';
import { zoneContains } from '../../../apps/mobile/src/zone-boundary.ts';
import { applyZoneChanges } from '../../../apps/mobile/src/zone-changes.ts';
import type { components } from '../src/api-types.ts';

test('GP-05 accepts pins on a zone edge and rejects pins outside or in an interior exclusion', () => {
  const boundary = {
    type: 'Polygon' as const,
    coordinates: [
      [[1, 1], [4, 1], [4, 4], [1, 4], [1, 1]],
      [[2, 2], [3, 2], [3, 3], [2, 3], [2, 2]],
    ],
  };
  assert.equal(zoneContains(boundary, { lon: 1, lat: 3 }), true);
  assert.equal(zoneContains(boundary, { lon: 1.5, lat: 2.5 }), true);
  assert.equal(zoneContains(boundary, { lon: 2.5, lat: 2.5 }), false);
  assert.equal(zoneContains(boundary, { lon: 4.25, lat: 1 }), false);
});

test('SY-13 paginated zone changes preserve children and safely apply a repeated page', () => {
  const timestamp = '2026-01-01T00:00:00Z';
  const point = { type: 'Point' as const, coordinates: [1, 1] };
  const snapshot: components['schemas']['ZonePackage'] = {
    zone: {
      id: 'zone', name: 'Synthetic zone', codePrefix: 'RV', createdAt: timestamp, updatedAt: timestamp,
      boundary: { type: 'Polygon', coordinates: [[[0, 0], [2, 0], [0, 2], [0, 0]]] },
    },
    accessPoints: [], structures: [], tasks: [], cursor: '1', generatedAt: timestamp,
  };
  const structure: components['schemas']['Structure'] = {
    id: 'building', zoneId: 'zone', status: 'pending_review', code: null, centroid: point,
    source: 'mapper', version: 2, needsVerification: false, createdAt: timestamp, updatedAt: timestamp,
  };
  const first = applyZoneChanges(snapshot, [
    { cursor: '2', entityType: 'structure', entityId: 'building', action: 'upsert', data: structure },
    { cursor: '3', entityType: 'entrance', entityId: 'door', action: 'upsert',
      data: { id: 'door', structureId: 'building', label: 'Side door', isPrimary: true, location: point, routable: false, version: 3 } },
  ], '3');
  const repeated = applyZoneChanges(first, [
    { cursor: '4', entityType: 'structure', entityId: 'building', action: 'upsert', data: { ...structure, version: 4 } },
    { cursor: '5', entityType: 'structure', entityId: 'foreign', action: 'upsert', data: { ...structure, id: 'foreign', zoneId: 'other' } },
  ], '5');
  assert.equal(repeated.cursor, '5');
  assert.deepEqual(repeated.structures.map(item => [item.id, item.version, item.entrances.map(entrance => entrance.id)]),
    [['building', 4, ['door']]]);
});
