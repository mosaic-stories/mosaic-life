// The one World API client for the app. A 401 drops the session the same way
// lib/api/client.ts does.
import { createWorldClient } from '@/sdk/world';

export const worldClient = createWorldClient({
  // Resolve `fetch` per call so a test double installed later is honored.
  fetch: (input, init) => globalThis.fetch(input, init),
  onUnauthorized: () => window.dispatchEvent(new Event('auth:expired')),
});
