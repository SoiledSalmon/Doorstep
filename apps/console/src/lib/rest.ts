/**
 * Plain fetch helper for routes that are newer than the generated OpenAPI types.
 * Keeps the same origin + /api/v1 convention as the typed client.
 */
export type RestResult<T = unknown> = {
  ok: boolean;
  status: number;
  data: T | null;
  errorCode?: string;
};

export async function send<T = unknown>(
  origin: string,
  token: string,
  method: 'GET' | 'POST' | 'PATCH' | 'DELETE',
  path: string,
  body?: unknown,
  extraHeaders?: Record<string, string>,
): Promise<RestResult<T>> {
  const headers: Record<string, string> = {
    Authorization: 'Bearer ' + token,
    'Idempotency-Key': crypto.randomUUID(),
    ...extraHeaders,
  };
  if (body !== undefined) headers['Content-Type'] = 'application/json';

  const response = await fetch(origin.replace(/\/+$/, '') + '/api/v1' + path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });

  const text = await response.text();
  let data: unknown = null;
  if (text) {
    try { data = JSON.parse(text); } catch { data = null; }
  }
  const errorCode = (data as { error?: { code?: string } } | null)?.error?.code;
  return { ok: response.ok, status: response.status, data: (data as T) ?? null, errorCode };
}
