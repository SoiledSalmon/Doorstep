import { createDoorstepClient } from '@doorstep/shared/api';
import type { components } from '@doorstep/shared/api-types';

type LiveEvent = components['schemas']['LiveEvent'];
type LiveMessage = components['schemas']['LiveServerMessage'];

export function subscribeToEvents(
  origin: string,
  token: string,
  onEvent: (event: LiveEvent) => void,
  onStatus: (status: 'connecting' | 'connected' | 'reconnecting' | 'sign-in-required' | 'no-feed') => void,
): () => void {
  const api = createDoorstepClient(origin);
  const abort = new AbortController();
  const auth = { Authorization: 'Bearer ' + token };
  let socket: WebSocket | undefined;
  let retry: ReturnType<typeof setTimeout> | undefined;
  let cursor: number | undefined;
  let delay = 1000;

  function reconnect() {
    if (abort.signal.aborted) return;
    onStatus('reconnecting');
    retry = setTimeout(() => void open(), delay);
    delay = Math.min(delay * 2, 15000);
  }

  function apply(event: LiveEvent) {
    if (cursor !== undefined && event.cursor <= cursor) return;
    onEvent(event);
    cursor = event.cursor;
  }

  async function open() {
    try {
      const ticket = await api.POST('/live/tickets', { headers: auth, signal: abort.signal });
      if (abort.signal.aborted) return;
      if (!ticket.data) {
        // 401 means the session is gone. 403 means this role simply has no live
        // feed (mappers), which is not a reason to sign the user out.
        if (ticket.response.status === 401) onStatus('sign-in-required');
        else if (ticket.response.status === 403) onStatus('no-feed');
        else reconnect();
        return;
      }
      const url = new URL('/api/v1/live', origin);
      url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
      url.searchParams.set('ticket', ticket.data.ticket);
      if (cursor !== undefined) url.searchParams.set('cursor', String(cursor));
      const connection = new WebSocket(url.toString());
      socket = connection;
      connection.onmessage = ({ data }) => {
        let message: LiveMessage;
        try {
          message = JSON.parse(data);
        } catch {
          connection.close();
          return;
        }
        if (message.type === 'hello') {
          cursor ??= message.replayFrom;
          delay = 1000;
          onStatus('connected');
        } else if (message.type === 'event') {
          apply(message.event);
        } else if (message.type === 'ping') {
          connection.send(JSON.stringify({ type: 'pong' }));
        }
      };
      connection.onclose = async ({ code }) => {
        if (abort.signal.aborted) return;
        if (code === 4401) {
          onStatus('sign-in-required');
          return;
        }
        if (code === 4409) {
          // The server has reset its cursor. Replay the available stream from zero.
          cursor = 0;
          try {
            for (;;) {
              const { data } = await api.GET('/events', {
                headers: auth, params: { query: { after: cursor, limit: 100 } }, signal: abort.signal,
              });
              if (!data || abort.signal.aborted) break;
              data.events.forEach(apply);
              if (data.events.length < 100) break;
            }
          } catch {
            if (abort.signal.aborted) return;
          }
        }
        reconnect();
      };
    } catch {
      reconnect();
    }
  }

  onStatus('connecting');
  void open();
  return () => {
    abort.abort();
    clearTimeout(retry);
    socket?.close();
  };
}
