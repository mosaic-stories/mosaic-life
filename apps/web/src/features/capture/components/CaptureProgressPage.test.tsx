import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import { mswPath, worldPaths } from '@/sdk/world/testing';
import { captureFixture, CAPTURE_ID, DRAFT_ID } from '../testing';
import CaptureProgressPage from './CaptureProgressPage';

const LEGACY = 'l1';
const CAPTURE = mswPath(worldPaths.capture);
const DRAFT = mswPath(worldPaths.captureDraft);
const RETRY = mswPath(worldPaths.captureRetry);

function Where() {
  const location = useLocation();
  return <p data-testid="where">{location.pathname}</p>;
}

function renderPage() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[`/legacy/${LEGACY}/capture/${CAPTURE_ID}`]}>
        <Routes>
          <Route
            path="/legacy/:legacyId/capture/:captureId"
            element={<CaptureProgressPage legacyId={LEGACY} captureId={CAPTURE_ID} />}
          />
          <Route path="*" element={<Where />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function answer(capture: ReturnType<typeof captureFixture>) {
  server.use(http.get(CAPTURE, () => HttpResponse.json(capture)));
}

describe('CaptureProgressPage', () => {
  it.each(['pending', 'working'] as const)('says it is reading while %s', async (status) => {
    answer(captureFixture({ status }));
    renderPage();
    expect(
      await screen.findByText("Reading your pages. You can leave; we'll keep them safe."),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('says reading is unavailable when waiting and offers only "Write it myself"', async () => {
    answer(
      captureFixture({
        status: 'waiting',
        waiting_reason: 'no_provider',
        can_write_myself: true,
      }),
    );
    renderPage();
    expect(
      await screen.findByText("Reading isn't available right now. Your pages are saved."),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Write it myself' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument();
  });

  it('says it could not read a failed capture and offers both ways out', async () => {
    answer(captureFixture({ status: 'failed', can_retry: true, can_write_myself: true }));
    renderPage();
    expect(await screen.findByText("We couldn't read these pages.")).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Write it myself' })).toBeInTheDocument();
  });

  it('"Write it myself" makes the draft and replaces the route with its edit page', async () => {
    answer(captureFixture({ status: 'failed', can_retry: true, can_write_myself: true }));
    let drafted = 0;
    server.use(
      http.post(DRAFT, () => {
        drafted += 1;
        return HttpResponse.json(captureFixture({ status: 'ready', story_id: DRAFT_ID }));
      }),
    );
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'Write it myself' }));
    expect(await screen.findByTestId('where')).toHaveTextContent(
      `/legacy/${LEGACY}/story/${DRAFT_ID}/edit`,
    );
    expect(drafted).toBe(1);
  });

  it('"Try again" starts a fresh reading and shows it again', async () => {
    let status: 'failed' | 'pending' = 'failed';
    server.use(
      http.get(CAPTURE, () =>
        HttpResponse.json(
          captureFixture(
            status === 'failed' ? { status, can_retry: true, can_write_myself: true } : { status },
          ),
        ),
      ),
      http.post(RETRY, () => {
        status = 'pending';
        return HttpResponse.json(captureFixture({ status: 'pending' }));
      }),
    );
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: 'Try again' }));
    expect(
      await screen.findByText("Reading your pages. You can leave; we'll keep them safe."),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument();
  });

  it('replaces the route with the draft edit page when ready', async () => {
    answer(captureFixture({ status: 'ready', story_id: DRAFT_ID }));
    renderPage();
    expect(await screen.findByTestId('where')).toHaveTextContent(
      `/legacy/${LEGACY}/story/${DRAFT_ID}/edit`,
    );
  });

  it('shows a friendly not-found for a 404', async () => {
    server.use(
      http.get(CAPTURE, () => HttpResponse.json({ detail: 'Not found' }, { status: 404 })),
    );
    renderPage();
    expect(await screen.findByText("We couldn't find these pages.")).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /back to the legacy/i })).toHaveAttribute(
      'href',
      `/legacy/${LEGACY}`,
    );
  });

  it('shows a plain line when the check itself fails', async () => {
    server.use(http.get(CAPTURE, () => HttpResponse.json({}, { status: 500 })));
    renderPage();
    // The hook retries a failed read twice (1 s, then 2 s) before giving up.
    expect(
      await screen.findByText(/couldn't check on your pages/i, {}, { timeout: 6000 }),
    ).toBeInTheDocument();
  }, 10000);
});

it('shows the recording preparation message while polling', async () => {
  answer(captureFixture({ kind: 'recording', status: 'working', pages: [] }));
  renderPage();
  expect(
    await screen.findByText('Your draft is being prepared. You can leave this page.'),
  ).toBeVisible();
});

it.each(['failed', 'unavailable'] as const)(
  'offers the saved draft when transcription is %s',
  async (status) => {
    answer(
      captureFixture({
        kind: 'recording',
        status: 'ready',
        pages: [],
        story_id: DRAFT_ID,
        transcript: { status, reason: 'No transcript.' },
        can_retry: status === 'failed',
      }),
    );
    renderPage();
    expect(await screen.findByText(/No transcript. Your recording is saved/)).toBeVisible();
    expect(screen.getByText('Open your draft')).toHaveAttribute(
      'href',
      `/legacy/${LEGACY}/story/${DRAFT_ID}/edit`,
    );
    expect(Boolean(screen.queryByText('Try again'))).toBe(status === 'failed');
  },
);
