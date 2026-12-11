import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { parse } from 'yaml';

const read = path => readFile(new URL('../' + path, import.meta.url), 'utf8');
const spec = parse(await read('api/openapi.yaml'));
const seed = JSON.parse(await read('fixtures/seed/registry.json'));
const { numbers } = JSON.parse(await read('fixtures/emergency-numbers.json'));
const createdAt = '2026-01-01T00:00:00Z';
const timestamps = { createdAt, updatedAt: createdAt };
const mapper = seed.accounts.find(account => account.role === 'mapper');

const response = (path, method) =>
  spec.paths[path][method].responses['200'].content['application/json'];

response('/config', 'get').example = {
  testDispatchNumber: '', emergencyNumberDenyList: numbers,
  gpsAccuracyThresholdM: 20, snapThresholdM: 20, photoMaxBytes: 5242880,
  sosEscalateAfterSeconds: 60, lockTtlSeconds: 120,
};
response('/zones', 'get').example = seed.zones.map(zone => ({ ...zone, ...timestamps }));
response('/auth/login', 'post').example = {
  accessToken: 'doorstep-prism-mapper', refreshToken: 'doorstep-prism-refresh',
  accessExpiresAt: '2030-01-01T00:00:00Z', refreshExpiresAt: '2030-02-01T00:00:00Z',
  account: { ...mapper, ...timestamps, status: 'active', zoneIds: seed.zones.map(zone => zone.id) },
};

// Prism serves operation paths directly. Match the public API base path locally.
spec.paths = Object.fromEntries(
  Object.entries(spec.paths).map(([path, operation]) => ['/api/v1' + path, operation]),
);
spec.servers = [{ url: 'http://localhost:4010' }];
await mkdir(new URL('../build/', import.meta.url), { recursive: true });
await writeFile(new URL('../build/mock-openapi.json', import.meta.url), JSON.stringify(spec));
