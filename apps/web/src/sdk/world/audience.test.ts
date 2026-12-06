import { http, HttpResponse } from 'msw';
import source from './audience.ts?raw';
import { server } from '@/test/mocks/server';
import { createWorldClient, getStoryAudience } from './index';
import { mswPath, worldAudienceFileFixture, worldPaths, worldStoryAudienceFixture } from './testing';

const LEGACY = '11111111-1111-4111-8111-111111111111';
const STORY = '22222222-2222-4222-8222-222222222222';
const OTHER = '55555555-5555-4555-8555-555555555555';

describe('getStoryAudience', () => {
  it('reads the preview from the typed path with no query by default', async () => {
    let url: URL | null = null;
    const body = worldStoryAudienceFixture({
      files: [worldAudienceFileFixture({ in_gallery: true })],
    });
    server.use(
      http.get(mswPath(worldPaths.storyAudience), ({ request }) => {
        url = new URL(request.url);
        return HttpResponse.json(body);
      }),
    );

    const res = await getStoryAudience(createWorldClient(), LEGACY, STORY);

    expect(url!.pathname).toBe(
      worldPaths.storyAudience.replace('{legacy_id}', LEGACY).replace('{story_id}', STORY),
    );
    expect(url!.search).toBe('');
    expect(res).toEqual(body);
  });

  it('sends visibility and each legacy id to preview a change', async () => {
    let url: URL | null = null;
    server.use(
      http.get(mswPath(worldPaths.storyAudience), ({ request }) => {
        url = new URL(request.url);
        return HttpResponse.json(worldStoryAudienceFixture({ visibility: 'public' }));
      }),
    );

    await getStoryAudience(createWorldClient(), LEGACY, STORY, {
      visibility: 'public',
      legacyIds: [LEGACY, OTHER],
    });

    expect(url!.searchParams.get('visibility')).toBe('public');
    expect(url!.searchParams.getAll('legacy_ids')).toEqual([LEGACY, OTHER]);
  });

  it('throws WorldApiError for someone who is not the author', async () => {
    server.use(
      http.get(mswPath(worldPaths.storyAudience), () => new HttpResponse(null, { status: 403 })),
    );

    await expect(getStoryAudience(createWorldClient(), LEGACY, STORY)).rejects.toMatchObject({
      status: 403,
    });
  });
});

describe('the audience module', () => {
  it('names World paths only as typed client arguments, never a hand-built URL', () => {
    const mentions = source.match(/'\/api\/world[^']*'/g) ?? [];
    const calls = source.match(/client\.(GET|PUT|POST|DELETE)\(\s*'\/api\/world[^']*'/g) ?? [];
    expect(mentions.length).toBeGreaterThan(0);
    expect(mentions).toHaveLength(calls.length);
    expect(source).not.toMatch(/`[^`\n]*\/api\/world/);
  });
});
