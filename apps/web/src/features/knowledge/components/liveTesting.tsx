// Shared by the live-update and "New" label tests: a fake EventSource and a
// section renderer.
import { render } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import KnowledgeSection from './KnowledgeSection';

export class FakeEventSource {
  static all: FakeEventSource[] = [];
  static last = () => FakeEventSource.all[FakeEventSource.all.length - 1]!;
  readyState = 1;
  onopen: ((ev: Event) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  private listeners = new Map<string, Array<(ev: MessageEvent) => void>>();
  constructor(
    public url: string,
    public init?: { withCredentials: boolean },
  ) {
    FakeEventSource.all.push(this);
  }
  addEventListener(type: string, listener: (ev: MessageEvent) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), listener]);
  }
  close() {
    this.readyState = 2;
  }
  emit(type: string, ref: object = {}, id = 'cursor-x') {
    for (const l of this.listeners.get(type) ?? [])
      l(new MessageEvent(type, { data: JSON.stringify({ ref }), lastEventId: id }));
  }
  /** The browser gave up on the stream (any non-200 answer does this). */
  refuse() {
    this.readyState = 2;
    this.onerror?.(new Event('error'));
  }
}

export function renderSection() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <KnowledgeSection legacyId="legacy-1" />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...view, queryClient };
}
