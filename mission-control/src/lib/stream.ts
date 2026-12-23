import { useEffect, useRef, useState } from 'react';
import { get } from './api';
import type { ChatRow, Health, LiveMsg, RunEvent, RunSummary } from './types';

export interface StreamHandlers {
  onEvents: (ev: RunEvent[]) => void;
  onLive: (m: LiveMsg) => void;
  onState: (s: RunSummary) => void;
  onHealth: (h: Health) => void;
  onChat: (rows: ChatRow[], busy: boolean) => void;
}

const MAX_KEPT = 6000;

/** SSE per run. EventSource reconnects by itself and sends Last-Event-ID (= last events.jsonl line), so the server resumes
 *  exactly there. Lines we already have are dropped (duplicates); a jump in line numbers is filled via /events (gap). */
export function useRunStream(run: string | null, h: StreamHandlers) {
  const [connected, setConnected] = useState<'connecting' | 'live' | 'reconnecting'>('connecting');
  const last = useRef(0);
  const handlers = useRef(h);
  handlers.current = h;

  useEffect(() => {
    if (!run) return;
    last.current = 0; setConnected('connecting');
    let closed=false;
    const es = new EventSource(`/v2/runs/${run}/stream`, { withCredentials: true });
    const take = async (events: RunEvent[]) => {
      const fresh = events.filter((e) => e._line > last.current);
      if (!fresh.length) return;
      if (last.current && fresh[0]._line > last.current + 1) {           // gap: fetch what is missing first
        try {
          const miss = await get<{ events: RunEvent[] }>(`/v2/runs/${run}/events?after=${last.current}`);
          if(closed)return;
          const extra = miss.events.filter((e) => e._line > last.current && e._line < fresh[0]._line);
          if (extra.length) handlers.current.onEvents(extra);
        } catch { /* the next batch will try again */ }
      }
      if(closed)return;
      last.current = fresh[fresh.length - 1]._line;
      handlers.current.onEvents(fresh);
    };
    es.addEventListener('open', () => setConnected('live'));
    es.addEventListener('error', () => setConnected('reconnecting'));
    es.addEventListener('events', (m) => { void take(JSON.parse((m as MessageEvent).data).events); });
    es.addEventListener('live', (m) => handlers.current.onLive(JSON.parse((m as MessageEvent).data)));
    es.addEventListener('state', (m) => handlers.current.onState(JSON.parse((m as MessageEvent).data)));
    es.addEventListener('health', (m) => handlers.current.onHealth(JSON.parse((m as MessageEvent).data)));
    es.addEventListener('chat', (m) => { const d = JSON.parse((m as MessageEvent).data); handlers.current.onChat(d.rows, d.busy); });
    return () => {closed=true;es.close();};
  }, [run]);

  return connected;
}

export function appendCapped<T>(prev: T[], add: T[]): T[] {
  const next = prev.concat(add);
  return next.length > MAX_KEPT ? next.slice(next.length - MAX_KEPT) : next;
}
