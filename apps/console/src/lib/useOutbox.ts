import { useCallback, useEffect, useRef, useState } from 'react';
import { pendingCount } from './outbox';
import { flushField } from './fieldSync';

/**
 * Keeps the outbox moving: flush on mount, whenever the browser reports it is
 * back online, and when the screen asks for a retry. The count is what the
 * mapper sees, so it refreshes after every attempt rather than on a timer.
 */
export function useOutbox(origin: string, token: string, accountId: string, onSent?: () => void) {
  const [waiting, setWaiting] = useState(0);
  const [sending, setSending] = useState(false);
  const sentRef = useRef(onSent);
  sentRef.current = onSent;

  const refresh = useCallback(() => {
    void pendingCount().then(setWaiting).catch(() => setWaiting(0));
  }, []);

  const flushNow = useCallback(async () => {
    setSending(true);
    try {
      const result = await flushField(origin, token, accountId);
      if (result.sent > 0) sentRef.current?.();
      return result;
    } finally {
      setSending(false);
      refresh();
    }
  }, [origin, token, accountId, refresh]);

  useEffect(() => { refresh(); }, [refresh]);

  useEffect(() => {
    const online = () => { void flushNow(); };
    window.addEventListener('online', online);
    return () => window.removeEventListener('online', online);
  }, [flushNow]);

  return { waiting, sending, flushNow, refresh };
}
