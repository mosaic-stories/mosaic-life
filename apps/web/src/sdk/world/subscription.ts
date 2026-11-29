// Live updates over the browser's `EventSource` (design D6, D8).
//
// Lifecycle
// - Opens when subscribed and the tab is visible; closes when the tab is hidden.
// - Coming back (visibilitychange to visible) calls `onSyncNeeded` and reopens.
// - An error calls `onSyncNeeded` once per outage (the next `open` re-arms it).
//   A 401 or 403 from that call stops the subscription for good. If the browser
//   has given up on the stream (readyState CLOSED, which is what any non-200
//   answer does), one probe request reads the status: 401/403 stops for good;
//   anything else enters fallback. If the browser is still retrying (a dropped
//   connection or the server's end-of-lifetime close) nothing more is done.
// - Fallback (stream refused with 503/429, or no `EventSource` in this
//   environment): every focus or visible-again calls `onSyncNeeded`, and the
//   stream is retried on such a focus at most once per `retryCooldownMs`
//   (5 minutes). Never on a timer. The section keeps working and shows no error.
//
// Last-Event-ID: the browser sends it by itself when it reconnects. A manual
// reopen after the tab was hidden cannot set the header (`EventSource` has no
// way to), and the backend reads only the header, no query parameter. So the
// reopen is always paired with a sync, which covers whatever was missed.
import { WorldApiError } from './client';

export const WORLD_EVENT_TYPES = [
  'story.created',
  'story.updated',
  'claim.proposed',
  'claim.confirmed',
  'claim.disputed',
  'state.updated',
  'sync',
] as const;
export type WorldEventType = (typeof WORLD_EVENT_TYPES)[number];

export interface WorldEvent {
  type: WorldEventType;
  /** The event's cursor (`lastEventId`). */
  id: string;
  /** The `ref` from the event data; null for `sync` or an unreadable body. */
  ref: Record<string, unknown> | null;
}

/** The part of `EventSource` this module uses. */
export interface EventSourceLike {
  readonly readyState: number;
  onopen: ((ev: Event) => void) | null;
  onerror: ((ev: Event) => void) | null;
  addEventListener(type: string, listener: (ev: MessageEvent) => void): void;
  close(): void;
}

export interface WorldSubscriptionOptions {
  /** Called for every event. A caller that only wants to stay current syncs here. */
  onEvent: (event: WorldEvent) => void;
  /**
   * Sync the snapshot. A rejection with `WorldApiError` 401 or 403 stops the
   * subscription. Concurrent calls are shared, so a slow sync is not doubled.
   */
  onSyncNeeded: () => void | Promise<void>;
  /** Errors from `onSyncNeeded`. Optional; never shown to the member. */
  onError?: (error: unknown) => void;
  baseUrl?: string;
  /** Used for the status probe. Defaults to the global `fetch`. */
  fetch?: typeof globalThis.fetch;
  /** Defaults to `new EventSource(url, init)`. */
  eventSource?: (url: string, init: { withCredentials: boolean }) => EventSourceLike;
  /** Minimum time between stream retries in fallback. Default 5 minutes. */
  retryCooldownMs?: number;
  /** Follow the view of a snapshot requested with `include=disputed` (reviewers). */
  includeDisputed?: boolean;
}

const CLOSED = 2;
const DEFAULT_COOLDOWN_MS = 5 * 60_000;

function isAuthError(error: unknown): boolean {
  return error instanceof WorldApiError && (error.status === 401 || error.status === 403);
}

function parseRef(data: unknown): WorldEvent['ref'] {
  if (typeof data !== 'string' || data === '') return null;
  try {
    const parsed: unknown = JSON.parse(data);
    const ref = (parsed as { ref?: unknown } | null)?.ref;
    return ref && typeof ref === 'object' ? (ref as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

/** Subscribe to one legacy's events. Returns the function that ends it. */
export function subscribeWorldEvents(
  legacyId: string,
  options: WorldSubscriptionOptions,
): () => void {
  const origin = typeof globalThis.location === 'object' ? globalThis.location.origin : '';
  const url = `${options.baseUrl ?? origin}/api/world/v1/legacies/${encodeURIComponent(legacyId)}/events${options.includeDisputed ? '?include=disputed' : ''}`;
  const cooldown = options.retryCooldownMs ?? DEFAULT_COOLDOWN_MS;
  const create =
    options.eventSource ??
    (typeof globalThis.EventSource === 'function'
      ? (u: string, init: { withCredentials: boolean }): EventSourceLike =>
          new globalThis.EventSource(u, init)
      : null);

  let source: EventSourceLike | null = null;
  let mode: 'stream' | 'fallback' | 'stopped' = create ? 'stream' : 'fallback';
  let lastAttempt = Number.NEGATIVE_INFINITY;
  let errorSynced = false;
  let inflight: Promise<void> | null = null;

  const hidden = () => document.visibilityState === 'hidden';

  function close() {
    if (!source) return;
    source.onopen = null;
    source.onerror = null;
    source.close();
    source = null;
  }

  function stop() {
    mode = 'stopped';
    close();
  }

  function sync(): Promise<void> {
    inflight ??= (async () => {
      try {
        await options.onSyncNeeded();
      } catch (error) {
        if (isAuthError(error)) stop();
        options.onError?.(error);
      } finally {
        inflight = null;
      }
    })();
    return inflight;
  }

  /** Status of the stream endpoint, read without keeping the stream open. */
  async function probe(): Promise<number | null> {
    const controller = new AbortController();
    try {
      const res = await (options.fetch ?? globalThis.fetch)(url, {
        credentials: 'include',
        headers: { Accept: 'text/event-stream' },
        signal: controller.signal,
      });
      return res.status;
    } catch {
      return null;
    } finally {
      controller.abort();
    }
  }

  async function handleError(es: EventSourceLike) {
    if (errorSynced) return;
    errorSynced = true;
    await sync();
    if (source !== es) return; // stopped, hidden or replaced meanwhile
    if (es.readyState !== CLOSED) return; // the browser is retrying by itself
    close();
    mode = 'fallback';
    const status = await probe();
    if (status === 401 || status === 403) stop();
  }

  function open() {
    if (source || mode === 'stopped' || !create) return;
    mode = 'stream';
    lastAttempt = Date.now();
    errorSynced = false;
    const es = create(url, { withCredentials: true });
    source = es;
    es.onopen = () => {
      if (source === es) errorSynced = false;
    };
    es.onerror = () => {
      if (source === es) void handleError(es);
    };
    for (const type of WORLD_EVENT_TYPES) {
      es.addEventListener(type, (ev) => {
        if (source !== es) return;
        options.onEvent({
          type,
          id: ev.lastEventId ?? '',
          ref: parseRef(ev.data),
        });
      });
    }
  }

  /** The tab is visible and no stream is open: catch up, then reopen if due. */
  function resume() {
    if (mode === 'stopped' || hidden() || source) return;
    void sync();
    if (mode === 'stream' || Date.now() - lastAttempt >= cooldown) open();
  }

  const onVisibility = () => {
    if (mode === 'stopped') return;
    if (hidden()) close();
    else resume();
  };
  document.addEventListener('visibilitychange', onVisibility);
  window.addEventListener('focus', resume);

  if (!hidden()) open();

  return () => {
    stop();
    document.removeEventListener('visibilitychange', onVisibility);
    window.removeEventListener('focus', resume);
  };
}
