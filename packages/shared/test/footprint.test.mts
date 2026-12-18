import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { rankBuildings } from '../../../apps/console/src/lib/footprint.ts';

const box = (left: number, right: number) => [
  [left, 0], [right, 0], [right, .001], [left, .001], [left, 0],
];
const hall = { footprint: { coordinates: [box(0, .001)] } };
const shed = { footprint: { coordinates: [box(.00105, .00115)] } };
const fix = { lon: .00095, lat: .0005, accuracyM: 3 };

test('RVCE point inside Gymnatorium stays there even though AIML has a closer centre', () => {
  const { structures } = JSON.parse(readFileSync(new URL('../../../fixtures/seed/rvce.json', import.meta.url), 'utf8'));
  const result = rankBuildings(structures, { lon: 77.498525, lat: 12.92205, accuracyM: 5 });
  assert.equal(result.nearest, structures.find((row: { landmarkName: string }) => row.landmarkName === 'Gymnatorium'));
  assert.equal(result.confidence, 'inside');
});

test('a large hall beats a closer centroid, but a wide GPS circle is ambiguous', () => {
  const result = rankBuildings([shed, hall], fix);
  assert.equal(result.nearest, hall);
  assert.equal(result.confidence, 'inside');
  assert.equal(rankBuildings([shed, hall], { ...fix, accuracyM: 15 }).confidence, 'ambiguous');
  assert.equal(rankBuildings([hall], { ...fix, accuracyM: 8 }).confidence, 'nearby');
});

test('exclude courtyards and avoid guessing outside the search area', () => {
  const courtyard = { footprint: { coordinates: [box(0, .001), box(.0009, .00099)] } };
  assert.equal(rankBuildings([courtyard], fix).confidence, 'nearby');
  assert.equal(rankBuildings([hall], { ...fix, lat: 1 }).nearest, undefined);
});
