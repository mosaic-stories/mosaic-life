// Test helpers: the World paths a test must mock, in one place. Keeping them
// here means a test never spells `/api/world`, and a path that leaves the
// contract fails to compile. Not exported from `index.ts`, so it stays out of
// the app bundle.
import type { components, paths } from './schema';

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
  recordingConsent: '/api/world/v1/legacies/{legacy_id}/recording-consent',
  mediaUploads: '/api/world/v1/legacies/{legacy_id}/media/uploads',
  mediaConfirm: '/api/world/v1/legacies/{legacy_id}/media/{media_id}/confirm',
  mediaContent: '/api/world/v1/legacies/{legacy_id}/media/{media_id}/content',
  media: '/api/world/v1/legacies/{legacy_id}/media/{media_id}',
  mediaDetails: '/api/world/v1/legacies/{legacy_id}/media/{media_id}/details',
  mediaPreparation: '/api/world/v1/legacies/{legacy_id}/media/{media_id}/preparation',
  mediaDescription: '/api/world/v1/legacies/{legacy_id}/media/{media_id}/description',
  storyAttachments: '/api/world/v1/legacies/{legacy_id}/stories/{story_id}/attachments',
  storyAttachment:
    '/api/world/v1/legacies/{legacy_id}/stories/{story_id}/attachments/{media_id}',
  storyAudience: '/api/world/v1/legacies/{legacy_id}/stories/{story_id}/audience',
  people: '/api/world/v1/legacies/{legacy_id}/people',
  captures: '/api/world/v1/legacies/{legacy_id}/captures',
  capture: '/api/world/v1/legacies/{legacy_id}/captures/{capture_id}',
  captureDraft: '/api/world/v1/legacies/{legacy_id}/captures/{capture_id}/draft',
  captureRetry: '/api/world/v1/legacies/{legacy_id}/captures/{capture_id}/retry',
  derivedTexts: '/api/world/v1/legacies/{legacy_id}/media/{media_id}/derived-texts',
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

type WorldMedia = components['schemas']['WorldMedia'];
type WorldMediaDetail = components['schemas']['WorldMediaDetail'];
type WorldMediaUpload = components['schemas']['WorldMediaUpload'];
type WorldAttachment = components['schemas']['WorldAttachment'];
type WorldAttachmentWithMedia = components['schemas']['WorldAttachmentWithMedia'];
type WorldStoryAudience = components['schemas']['WorldStoryAudience'];
type WorldAudienceFile = components['schemas']['WorldAudienceFile'];

/** A confirmed media item (a story-only photo unless `in_gallery` is overridden). */
export function worldMediaFixture(overrides: Partial<WorldMedia> = {}): WorldMedia {
  const id = overrides.id ?? '33333333-3333-4333-8333-333333333333';
  return {
    id,
    owner_id: '44444444-4444-4444-8444-444444444444',
    content_type: 'image/jpeg',
    filename: 'porch.jpg',
    size_bytes: 1024,
    caption: null,
    date_taken: null,
    location: null,
    era: null,
    in_gallery: false,
    preparing: false,
    content_path: `/api/world/v1/legacies/l1/media/${id}/content`,
    created_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

/** What `getMedia` and the details calls answer: the uploader's view, settled. */
export function worldMediaDetailFixture(
  overrides: Partial<WorldMediaDetail> = {},
): WorldMediaDetail {
  return {
    ...worldMediaFixture(),
    can_describe: false,
    can_remove_description: false,
    description_status: 'none',
    preparation_failed: false,
    preparing: false,
    suggestions: null,
    ...overrides,
  };
}

/** What `createMediaUpload` answers: a presigned address and its headers. */
export function worldMediaUploadFixture(
  overrides: Partial<WorldMediaUpload> = {},
): WorldMediaUpload {
  return {
    media_id: '33333333-3333-4333-8333-333333333333',
    upload_url: 'https://uploads.example.test/bucket/key?sig=abc',
    upload_headers: { 'Content-Type': 'image/jpeg' },
    expires_at: '2026-01-01T00:15:00Z',
    ...overrides,
  };
}

/** What `attachMedia` answers. */
export function worldAttachmentFixture(
  overrides: Partial<WorldAttachment> = {},
): WorldAttachment {
  return {
    media_id: '33333333-3333-4333-8333-333333333333',
    role: 'illustration',
    position: 0,
    range: null,
    ...overrides,
  };
}

/** One entry of `listStoryAttachments`. */
export function worldAttachmentWithMediaFixture(
  overrides: Partial<WorldAttachmentWithMedia> = {},
): WorldAttachmentWithMedia {
  return {
    media: worldMediaFixture(),
    role: 'illustration',
    position: 0,
    range: null,
    ...overrides,
  };
}

/** One whole file in an audience preview (a story-only photo unless overridden). */
export function worldAudienceFileFixture(
  overrides: Partial<WorldAudienceFile> = {},
): WorldAudienceFile {
  return {
    media_id: '33333333-3333-4333-8333-333333333333',
    filename: 'porch.jpg',
    content_type: 'image/jpeg',
    role: 'illustration',
    in_gallery: false,
    gallery_audiences: [],
    owned_by_other: false,
    ...overrides,
  };
}

/** What `getStoryAudience` answers: by default a private draft only the author reads. */
export function worldStoryAudienceFixture(
  overrides: Partial<WorldStoryAudience> = {},
): WorldStoryAudience {
  return {
    story_id: '22222222-2222-4222-8222-222222222222',
    visibility: 'private',
    legacy_ids: ['11111111-1111-4111-8111-111111111111'],
    draft: true,
    captured: false,
    public: false,
    only_you: true,
    audiences: [],
    files: [],
    derived_text: [],
    audience_version: 'v1',
    ...overrides,
  };
}
