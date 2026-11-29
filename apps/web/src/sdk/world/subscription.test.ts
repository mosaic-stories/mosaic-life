import { vi } from 'vitest';
import { WorldApiError } from './client';
import {
  subscribeWorldEvents,
  type EventSourceLike,
  type WorldEvent,
  type WorldSubscriptionOptions,
} from './index';

const LEGACY = '11111111-1111-4111-8111-111111111111';

class FakeEventSource implements EventSourceLike {
  static all: FakeEventSource[] = [];
  readyState = 0;
  closed = false;
  onopen: ((ev: Event) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  private listeners = new Map<string, Array<(ev: MessageEvent) => void>>();
  constructor(
    public url: string,
    public init: { withCredentials: boolean },
  ) {
    FakeEventSource.all.push(this);
  }
  addEventListener(type: string, listener: (ev: MessageEvent) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), listener]);
  }
  close() {
    this.closed = true;
    this.readyState = 2;
  }
  emit(type: string, data: string, id: string) {
    for (const l of this.listeners.get(type) ?? [])
      l(new MessageEvent(type, { data, lastEventId: id }));
  }
  fail(readyState: 0 | 2) {
    this.readyState = readyState;
    this.onerror?.(new Event('error'));
  }
}

let visibility: 'visible' | 'hidden' = 'visible';
function setVisibility(v: 'visible' | 'hidden') {
  visibility = v;
  document.dispatchEvent(new Event('visibilitychange'));
}
const lastSource = () => FakeEventSource.all[FakeEventSource.all.length - 1]!;
const flush = async () => {
  for (let i = 0; i < 5; i += 1) await Promise.resolve();
};

const active: Array<() => void> = [];

function setup(over: Partial<WorldSubscriptionOptions> = {}) {
  const events: WorldEvent[] = [];
  const onSyncNeeded = vi.fn<() => void | Promise<void>>(() => undefined);
  const fetchMock = vi.fn<typeof fetch>(async () => new Response(null, { status: 200 }));
  const unsubscribe = subscribeWorldEvents(LEGACY, {
    onEvent: (e) => events.push(e),
    onSyncNeeded,
    baseUrl: 'http://api.test',
    fetch: fetchMock,
    eventSource: (url, init) => new FakeEventSource(url, init),
    ...over,
  });
  active.push(unsubscribe);
  return { events, onSyncNeeded, fetchMock, unsubscribe };
}

beforeEach(() => {
  FakeEventSource.all = [];
  visibility = 'visible';
  vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visibility);
  vi.useFakeTimers();
});
afterEach(() => {
  for (const stop of active.splice(0)) stop();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('subscribeWorldEvents', () => {
  it('opens with credentials on the API URL and reports every event', () => {
    const { events } = setup();
    const es = lastSource();
    expect(es.url).toBe(`http://api.test/api/world/v1/legacies/${LEGACY}/events`);
    expect(es.init).toEqual({ withCredentials: true });
    es.emit('claim.confirmed', JSON.stringify({ ref: { kind: 'claim', id: 'k1' } }), 'cur1');
    es.emit('sync', '', 'cur2');
    expect(events).toEqual([
      { type: 'claim.confirmed', id: 'cur1', ref: { kind: 'claim', id: 'k1' } },
      { type: 'sync', id: 'cur2', ref: null },
    ]);
  });

  it('follows the disputed view when asked to', () => {
    setup({ includeDisputed: true });
    expect(lastSource().url).toBe(
      `http://api.test/api/world/v1/legacies/${LEGACY}/events?include=disputed`,
    );
  });

  it('closes while hidden and reopens with a sync when visible again', () => {
    const { onSyncNeeded } = setup();
    const first = lastSource();
    setVisibility('hidden');
    expect(first.closed).toBe(true);
    expect(onSyncNeeded).not.toHaveBeenCalled();
    setVisibility('visible');
    expect(onSyncNeeded).toHaveBeenCalledTimes(1);
    expect(FakeEventSource.all).toHaveLength(2);
    expect(lastSource().closed).toBe(false);
  });

  it('does not open while the tab starts hidden', () => {
    visibility = 'hidden';
    setup();
    expect(FakeEventSource.all).toHaveLength(0);
    setVisibility('visible');
    expect(FakeEventSource.all).toHaveLength(1);
  });

  it('on a network error syncs once and lets the browser retry', async () => {
    const { onSyncNeeded, fetchMock } = setup();
    const es = lastSource();
    es.fail(0);
    es.fail(0);
    await flush();
    expect(onSyncNeeded).toHaveBeenCalledTimes(1);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(es.closed).toBe(false);
    es.onopen?.(new Event('open'));
    es.fail(0);
    await flush();
    expect(onSyncNeeded).toHaveBeenCalledTimes(2);
  });

  it('stops for good when the sync call answers 401', async () => {
    const onError = vi.fn();
    const { onSyncNeeded } = setup({ onError });
    onSyncNeeded.mockRejectedValue(new WorldApiError(401, undefined));
    const es = lastSource();
    es.fail(2);
    await flush();
    expect(es.closed).toBe(true);
    expect(onError).toHaveBeenCalled();
    setVisibility('hidden');
    setVisibility('visible');
    window.dispatchEvent(new Event('focus'));
    expect(FakeEventSource.all).toHaveLength(1);
    expect(onSyncNeeded).toHaveBeenCalledTimes(1);
  });

  it('stops for good when the probe answers 403', async () => {
    const { onSyncNeeded, fetchMock } = setup();
    fetchMock.mockResolvedValue(new Response(null, { status: 403 }));
    lastSource().fail(2);
    await flush();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    window.dispatchEvent(new Event('focus'));
    expect(FakeEventSource.all).toHaveLength(1);
    expect(onSyncNeeded).toHaveBeenCalledTimes(1);
  });
});

describe.each([503, 429])('when the stream answers %i', (status) => {
  async function refused() {
    const ctx = setup({ retryCooldownMs: 60_000 });
    ctx.fetchMock.mockResolvedValue(new Response(null, { status }));
    lastSource().fail(2);
    await flush();
    ctx.onSyncNeeded.mockClear();
    return ctx;
  }

  it('syncs on focus and on becoming visible, with no error shown', async () => {
    const { onSyncNeeded, fetchMock } = await refused();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    window.dispatchEvent(new Event('focus'));
    expect(onSyncNeeded).toHaveBeenCalledTimes(1);
    await flush();
    setVisibility('hidden');
    setVisibility('visible');
    expect(onSyncNeeded).toHaveBeenCalledTimes(2);
  });

  it('retries the stream only on a focus after the cooldown', async () => {
    await refused();
    window.dispatchEvent(new Event('focus'));
    await flush();
    expect(FakeEventSource.all).toHaveLength(1);
    vi.advanceTimersByTime(61_000);
    window.dispatchEvent(new Event('focus'));
    expect(FakeEventSource.all).toHaveLength(2);
    vi.advanceTimersByTime(10 * 60_000);
    expect(FakeEventSource.all).toHaveLength(2);
  });
});

it('falls back to focus syncs when the environment has no EventSource', () => {
  vi.stubGlobal('EventSource', undefined);
  const { onSyncNeeded } = setup({ eventSource: undefined });
  window.dispatchEvent(new Event('focus'));
  expect(onSyncNeeded).toHaveBeenCalledTimes(1);
  expect(FakeEventSource.all).toHaveLength(0);
  vi.unstubAllGlobals();
});

it('unsubscribe closes the stream and removes the listeners', () => {
  const { onSyncNeeded, unsubscribe } = setup();
  const es = lastSource();
  unsubscribe();
  expect(es.closed).toBe(true);
  window.dispatchEvent(new Event('focus'));
  setVisibility('hidden');
  setVisibility('visible');
  expect(onSyncNeeded).not.toHaveBeenCalled();
  expect(FakeEventSource.all).toHaveLength(1);
});
