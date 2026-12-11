import createClient from 'openapi-fetch';
import type { paths } from './api-types';

export function createDoorstepClient(origin: string, fetchOverride?: typeof fetch) {
  const baseUrl = origin.replace(/\/+$/, '') + '/api/v1';
  return createClient<paths>({ baseUrl, fetch: fetchOverride });
}
