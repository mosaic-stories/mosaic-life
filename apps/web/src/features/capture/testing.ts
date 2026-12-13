// Test fixtures for the capture feature. Not exported from `index.ts`.
import type { WorldCapture } from '@/sdk/world';

export const CAPTURE_ID = '33333333-3333-4333-8333-333333333333';
export const DRAFT_ID = '55555555-5555-4555-8555-555555555555';

/** A capture as the World API answers it; `pending` with two pages unless overridden. */
export function captureFixture(overrides: Partial<WorldCapture> = {}): WorldCapture {
  return {
    id: CAPTURE_ID,
    kind: 'page',
    status: 'pending',
    can_retry: false,
    can_write_myself: false,
    question_id: null,
    story_id: null,
    waiting_reason: null,
    pages: [
      { media_id: 'm1', position: 0 },
      { media_id: 'm2', position: 1 },
    ],
    created_at: '2026-12-07T10:00:00Z',
    updated_at: '2026-12-07T10:00:00Z',
    ...overrides,
  };
}
