import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import { mswPath, worldPaths } from '@/sdk/world/testing';
import { captureFixture, CAPTURE_ID, DRAFT_ID } from '../testing';
import { derivedTextKeys } from '../hooks/useDerivedTexts';
import { TranscribeAgain } from './TranscribeAgain';

const LEGACY = 'l1';
const MEDIA = 'audio-1';
const CAPTURES = mswPath(worldPaths.captures);
const CAPTURE = mswPath(worldPaths.capture);
const RETRY = mswPath(worldPaths.captureRetry);

const REASON = 'We couldn’t write down the recording. You can try again.';
const WORKING =
  'Writing down your recording. You can keep working; the transcript will appear beside it. Your own text stays as it is.';

/** A recording whose draft exists but whose transcript failed. */
function failedRecording(overrides: Parameters<typeof captureFixture>[0] = {}) {
  return captureFixture({
    kind: 'recording',
    status: 'ready',
    story_id: DRAFT_ID,
    can_retry: true,
    transcript: { status: 'failed', reason: REASON },
    ...overrides,
  });
}

function listed(...captures: ReturnType<typeof captureFixture>[]) {
  server.use(http.get(CAPTURES, () => HttpResponse.json({ captures })));
}

function renderAction() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
  const view = render(
    <QueryClientProvider client={queryClient}>
      <TranscribeAgain legacyId={LEGACY} storyId={DRAFT_ID} mediaId={MEDIA} />
    </QueryClientProvider>,
  );
  return { ...view, invalidate };
}

/** Wait until the capture lookup has been answered. */
async function lookedUp(calls: () => number) {
  await vi.waitFor(() => expect(calls()).toBeGreaterThan(0));
}

describe('TranscribeAgain', () => {
  it('asks for the capture that made this story', async () => {
    let query = '';
    server.use(
      http.get(CAPTURES, ({ request }) => {
        query = new URL(request.url).search;
        return HttpResponse.json({ captures: [] });
      }),
    );
    renderAction();
    await vi.waitFor(() => expect(query).toBe(`?story_id=${DRAFT_ID}`));
  });

  it('shows nothing when no capture made the story', async () => {
    let calls = 0;
    server.use(
      http.get(CAPTURES, () => {
        calls += 1;
        return HttpResponse.json({ captures: [] });
      }),
    );
    const { container } = renderAction();
    await lookedUp(() => calls);
    expect(container).toBeEmptyDOMElement();
  });

  it('shows nothing while the lookup is loading', () => {
    server.use(http.get(CAPTURES, () => new Promise(() => {})));
    const { container } = renderAction();
    expect(container).toBeEmptyDOMElement();
  });

  it('shows nothing for a page capture', async () => {
    let calls = 0;
    server.use(
      http.get(CAPTURES, () => {
        calls += 1;
        return HttpResponse.json({
          captures: [captureFixture({ kind: 'page', status: 'failed', can_retry: true })],
        });
      }),
    );
    const { container } = renderAction();
    await lookedUp(() => calls);
    expect(container).toBeEmptyDOMElement();
  });

  it('shows nothing when trying again is not allowed', async () => {
    let calls = 0;
    server.use(
      http.get(CAPTURES, () => {
        calls += 1;
        return HttpResponse.json({
          captures: [
            failedRecording({
              can_retry: false,
              transcript: { status: 'unavailable', reason: 'Transcription is not available here.' },
            }),
          ],
        });
      }),
    );
    const { container } = renderAction();
    await lookedUp(() => calls);
    expect(container).toBeEmptyDOMElement();
  });

  it('shows nothing when the transcript was made', async () => {
    let calls = 0;
    server.use(
      http.get(CAPTURES, () => {
        calls += 1;
        return HttpResponse.json({
          captures: [failedRecording({ can_retry: false, transcript: { status: 'made' } })],
        });
      }),
    );
    const { container } = renderAction();
    await lookedUp(() => calls);
    expect(container).toBeEmptyDOMElement();
  });

  it('offers "Transcribe again" with the reason when the transcript failed', async () => {
    listed(failedRecording());
    renderAction();
    const button = await screen.findByRole('button', { name: 'Transcribe again' });
    expect(button.className).toMatch(/\bmin-h-11\b/);
    expect(screen.getByText(REASON)).toBeInTheDocument();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('starts the retry and says it is working', async () => {
    listed(failedRecording());
    let retried = 0;
    server.use(
      http.post(RETRY, () => {
        retried += 1;
        return HttpResponse.json(
          failedRecording({
            status: 'pending',
            can_retry: false,
            transcript: { status: 'pending' },
          }),
        );
      }),
      http.get(CAPTURE, () =>
        HttpResponse.json(
          failedRecording({
            status: 'pending',
            can_retry: false,
            transcript: { status: 'pending' },
          }),
        ),
      ),
    );
    const user = userEvent.setup();
    renderAction();
    await user.click(await screen.findByRole('button', { name: 'Transcribe again' }));
    expect(await screen.findByRole('status')).toHaveTextContent(WORKING);
    expect(retried).toBe(1);
    expect(screen.queryByRole('button', { name: 'Transcribe again' })).not.toBeInTheDocument();
  });

  it('says it is working while the retry is still being sent', async () => {
    listed(failedRecording());
    server.use(http.post(RETRY, () => new Promise(() => {})));
    const user = userEvent.setup();
    renderAction();
    await user.click(await screen.findByRole('button', { name: 'Transcribe again' }));
    expect(await screen.findByRole('status')).toHaveTextContent(WORKING);
    expect(screen.queryByRole('button', { name: 'Transcribe again' })).not.toBeInTheDocument();
  });

  it('refreshes the transcript, attachments and story and then disappears when it is made', async () => {
    listed(failedRecording());
    server.use(
      http.post(RETRY, () =>
        HttpResponse.json(
          failedRecording({ status: 'pending', can_retry: false, transcript: { status: 'pending' } }),
        ),
      ),
      http.get(CAPTURE, () =>
        HttpResponse.json(
          failedRecording({ status: 'ready', can_retry: false, transcript: { status: 'made' } }),
        ),
      ),
    );
    const user = userEvent.setup();
    const { container, invalidate } = renderAction();
    await user.click(await screen.findByRole('button', { name: 'Transcribe again' }));

    await vi.waitFor(() => expect(container).toBeEmptyDOMElement());
    const keys = invalidate.mock.calls.map(([filters]) => filters?.queryKey);
    expect(keys).toContainEqual(derivedTextKeys.media(LEGACY, MEDIA));
    expect(keys).toContainEqual(['world-attachments', LEGACY, DRAFT_ID]);
    expect(keys).toContainEqual(['stories', 'detail', DRAFT_ID]);
  });

  it('shows the reason and the button again when it fails again', async () => {
    listed(failedRecording());
    server.use(
      http.post(RETRY, () =>
        HttpResponse.json(
          failedRecording({ status: 'pending', can_retry: false, transcript: { status: 'pending' } }),
        ),
      ),
      http.get(CAPTURE, () => HttpResponse.json(failedRecording())),
    );
    const user = userEvent.setup();
    renderAction();
    await user.click(await screen.findByRole('button', { name: 'Transcribe again' }));
    expect(await screen.findByRole('button', { name: 'Transcribe again' })).toBeEnabled();
    expect(screen.getByText(REASON)).toBeInTheDocument();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('uses the limit wording for a 429', async () => {
    listed(failedRecording());
    server.use(
      http.post(RETRY, () => HttpResponse.json({ detail: 'Too many' }, { status: 429 })),
    );
    const user = userEvent.setup();
    renderAction();
    await user.click(await screen.findByRole('button', { name: 'Transcribe again' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      "You've sent a lot of pages and recordings lately. Please try again in a little while.",
    );
    expect(screen.getByRole('button', { name: 'Transcribe again' })).toBeEnabled();
  });

  it('shows a plain message for any other retry error and keeps the button', async () => {
    listed(failedRecording());
    server.use(http.post(RETRY, () => HttpResponse.json({}, { status: 500 })));
    const user = userEvent.setup();
    renderAction();
    await user.click(await screen.findByRole('button', { name: 'Transcribe again' }));
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(
      "We couldn't start writing down your recording just now. Please try again.",
    );
    expect(screen.getByRole('button', { name: 'Transcribe again' })).toBeEnabled();
  });

  it('keeps the capture id in the retry request', async () => {
    listed(failedRecording());
    let id = '';
    server.use(
      http.post(RETRY, ({ params }) => {
        id = String(params.capture_id);
        return HttpResponse.json(
          failedRecording({ status: 'pending', can_retry: false, transcript: { status: 'pending' } }),
        );
      }),
      http.get(CAPTURE, () =>
        HttpResponse.json(
          failedRecording({ status: 'pending', can_retry: false, transcript: { status: 'pending' } }),
        ),
      ),
    );
    const user = userEvent.setup();
    renderAction();
    await user.click(await screen.findByRole('button', { name: 'Transcribe again' }));
    await screen.findByRole('status');
    expect(id).toBe(CAPTURE_ID);
  });
});
