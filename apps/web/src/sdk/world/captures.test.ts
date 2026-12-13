import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import {
  createCapture,
  createWorldClient,
  draftCapture,
  getCapture,
  listCaptures,
  listDerivedTexts,
  retryCapture,
  WorldApiError,
} from './index';
import { mswPath, worldPaths } from './testing';

const LEGACY = '11111111-1111-4111-8111-111111111111';
const CAPTURE = '33333333-3333-4333-8333-333333333333';
const MEDIA = '44444444-4444-4444-8444-444444444444';

const CAPTURE_BODY = {
  id: CAPTURE,
  kind: 'page',
  status: 'pending',
  can_retry: false,
  can_write_myself: false,
  created_at: '2026-12-07T10:00:00Z',
  pages: [{ media_id: MEDIA, position: 0 }],
};

/** The path the test expects a template to resolve to for this legacy. */
function resolved(template: string, params: Record<string, string>): string {
  let out = template.replace('{legacy_id}', LEGACY);
  for (const [name, value] of Object.entries(params)) {
    out = out.replace(`{${name}}`, value);
  }
  return out;
}

describe('captures', () => {
  it('listCaptures reads the legacy path and sends only the query params given', async () => {
    const seen: URL[] = [];
    server.use(
      http.get(mswPath(worldPaths.captures), ({ request }) => {
        seen.push(new URL(request.url));
        return HttpResponse.json({ captures: [CAPTURE_BODY] });
      }),
    );

    const client = createWorldClient();
    const res = await listCaptures(client, LEGACY);
    await listCaptures(client, LEGACY, { open: true });
    await listCaptures(client, LEGACY, { storyId: MEDIA });
    await listCaptures(client, LEGACY, { open: false, storyId: MEDIA });

    expect(seen[0]!.pathname).toBe(resolved(worldPaths.captures, {}));
    expect(seen[0]!.search).toBe('');
    expect(seen[1]!.search).toBe('?open=true');
    expect(seen[2]!.search).toBe(`?story_id=${MEDIA}`);
    expect(seen[3]!.searchParams.get('open')).toBe('false');
    expect(seen[3]!.searchParams.get('story_id')).toBe(MEDIA);
    expect(res).toEqual({ captures: [CAPTURE_BODY] });
  });

  it('createCapture posts the page ids in order and returns the pending capture', async () => {
    let body: unknown = null;
    server.use(
      http.post(mswPath(worldPaths.captures), async ({ request }) => {
        body = await request.json();
        return HttpResponse.json(CAPTURE_BODY, { status: 202 });
      }),
    );

    const res = await createCapture(createWorldClient(), LEGACY, {
      kind: 'page',
      media_ids: [MEDIA],
    });

    expect(body).toEqual({ kind: 'page', media_ids: [MEDIA] });
    expect(res).toEqual(CAPTURE_BODY);
  });

  it('getCapture reads one capture by id', async () => {
    let path = '';
    server.use(
      http.get(mswPath(worldPaths.capture), ({ request }) => {
        path = new URL(request.url).pathname;
        return HttpResponse.json(CAPTURE_BODY);
      }),
    );

    const res = await getCapture(createWorldClient(), LEGACY, CAPTURE);

    expect(path).toBe(resolved(worldPaths.capture, { capture_id: CAPTURE }));
    expect(res).toEqual(CAPTURE_BODY);
  });

  it('draftCapture and retryCapture post to their own paths', async () => {
    const seen: string[] = [];
    server.use(
      http.post(mswPath(worldPaths.captureDraft), ({ request }) => {
        seen.push(new URL(request.url).pathname);
        return HttpResponse.json({ ...CAPTURE_BODY, status: 'ready' });
      }),
      http.post(mswPath(worldPaths.captureRetry), ({ request }) => {
        seen.push(new URL(request.url).pathname);
        return HttpResponse.json(CAPTURE_BODY);
      }),
    );

    const drafted = await draftCapture(createWorldClient(), LEGACY, CAPTURE);
    const retried = await retryCapture(createWorldClient(), LEGACY, CAPTURE);

    expect(seen).toEqual([
      resolved(worldPaths.captureDraft, { capture_id: CAPTURE }),
      resolved(worldPaths.captureRetry, { capture_id: CAPTURE }),
    ]);
    expect(drafted.status).toBe('ready');
    expect(retried).toEqual(CAPTURE_BODY);
  });

  it('listDerivedTexts reads the texts of one media item', async () => {
    const text = {
      id: '55555555-5555-4555-8555-555555555555',
      kind: 'transcription',
      language: 'en',
      model: 'test-model',
      created_at: '2026-12-07T10:00:00Z',
      requested_by_user_id: null,
    };
    let path = '';
    server.use(
      http.get(mswPath(worldPaths.derivedTexts), ({ request }) => {
        path = new URL(request.url).pathname;
        return HttpResponse.json([text]);
      }),
    );

    const res = await listDerivedTexts(createWorldClient(), LEGACY, MEDIA);

    expect(path).toBe(resolved(worldPaths.derivedTexts, { media_id: MEDIA }));
    expect(res).toEqual([text]);
  });

  it('throws WorldApiError with the status when the capture is not the caller\'s', async () => {
    server.use(
      http.get(mswPath(worldPaths.capture), () =>
        HttpResponse.json({ detail: 'Not found' }, { status: 404 }),
      ),
    );

    await expect(getCapture(createWorldClient(), LEGACY, CAPTURE)).rejects.toMatchObject({
      status: 404,
    });
    await expect(getCapture(createWorldClient(), LEGACY, CAPTURE)).rejects.toBeInstanceOf(
      WorldApiError,
    );
  });
});
