// Test helpers: the World paths a test must mock, in one place. Keeping them
// here means a test never spells `/api/world`, and a path that leaves the
// contract fails to compile. Not exported from `index.ts`, so it stays out of
// the app bundle.
import type { paths } from './schema';

export const worldPaths = {
  snapshot: '/api/world/v1/legacies/{legacy_id}/world',
  waiting: '/api/world/v1/legacies/{legacy_id}/waiting',
  questions: '/api/world/v1/legacies/{legacy_id}/questions',
  questionResponse: '/api/world/v1/legacies/{legacy_id}/questions/{question_id}/response',
  questionConversation:
    '/api/world/v1/legacies/{legacy_id}/questions/{question_id}/conversation',
  events: '/api/world/v1/legacies/{legacy_id}/events',
  confirm: '/api/world/v1/legacies/{legacy_id}/claims/{claim_id}/confirm',
  dispute: '/api/world/v1/legacies/{legacy_id}/claims/{claim_id}/dispute',
  withdraw: '/api/world/v1/legacies/{legacy_id}/claims/{claim_id}/withdraw',
  myState: '/api/world/v1/legacies/{legacy_id}/apps/{app_id}/state/me/{key}',
} as const satisfies Record<string, keyof paths>;

/** MSW route pattern: `{legacy_id}` becomes `:legacy_id`. */
export function mswPath(template: string): string {
  return template.replace(/\{(\w+)\}/g, ':$1');
}

/** Playwright glob: every `{param}` becomes `*`. */
export function globPath(template: string): string {
  return `**${template.replace(/\{\w+\}/g, '*')}`;
}
