import { describe, it, expect } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import { mswPath, worldPaths } from '@/sdk/world/testing';
import QuestionCard from './QuestionCard';

const QUESTIONS = mswPath(worldPaths.questions);
const RESPONSE = mswPath(worldPaths.questionResponse);
const CONVERSATION = mswPath(worldPaths.questionConversation);

const GAP = {
  id: 'q_gap',
  lens: 'house',
  kind: 'gap',
  text: 'Where did Karen call home?',
  gap: { rule: 'no_home', node_id: null, reason: 'No home has been described yet' },
  answer_with: ['story', 'conversation'],
};
const STARTER = {
  id: 'q_starter',
  lens: null,
  kind: 'starter',
  text: 'What made Karen laugh?',
  gap: null,
  answer_with: ['story', 'conversation'],
};
const THIRD = { ...STARTER, id: 'q_third', text: 'What did Karen cook?' };

function answer(questions: object[], hasMore = false) {
  return { viewer: { role: 'advocate', can_review: true }, questions, has_more: hasMore };
}

function Where() {
  const location = useLocation();
  return (
    <div data-testid="where">
      {location.pathname}
      {location.search}
      <span data-testid="state">{JSON.stringify(location.state)}</span>
    </div>
  );
}

function renderCard() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={['/home']}>
        <Routes>
          <Route path="/home" element={<QuestionCard legacyId="l1" legacyName="Karen Hewitt" />} />
          <Route path="*" element={<Where />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function listing(questions: object[], hasMore = false) {
  const asked: string[] = [];
  server.use(
    http.get(QUESTIONS, ({ request }) => {
      asked.push(new URL(request.url).search);
      return HttpResponse.json(answer(questions, hasMore));
    }),
  );
  return asked;
}

describe('QuestionCard', () => {
  it('shows the legacy name and the question', async () => {
    listing([GAP, STARTER]);
    renderCard();
    expect(await screen.findByText(/Where did Karen call home\?/)).toBeInTheDocument();
    expect(screen.getByText(/Karen Hewitt/)).toBeInTheDocument();
  });

  it('shows no counts, progress or badges', async () => {
    listing([GAP, STARTER, THIRD], true);
    const { container } = renderCard();
    await screen.findByText(/Where did Karen call home\?/);
    expect(container.textContent).not.toMatch(/\d/);
    expect(screen.queryByRole('progressbar')).toBeNull();
  });

  it('renders nothing for an empty list', async () => {
    const asked = listing([]);
    const { container } = renderCard();
    await waitFor(() => expect(asked).toHaveLength(1));
    await new Promise((r) => setTimeout(r, 20));
    expect(container).toBeEmptyDOMElement();
  });

  it('renders nothing while loading and when the read fails', async () => {
    server.use(http.get(QUESTIONS, () => HttpResponse.json({ detail: 'no' }, { status: 403 })));
    const { container } = renderCard();
    expect(container).toBeEmptyDOMElement();
    await new Promise((r) => setTimeout(r, 30));
    expect(container).toBeEmptyDOMElement();
  });

  it('discloses the reason for a gap question', async () => {
    listing([GAP]);
    renderCard();
    const why = await screen.findByRole('button', { name: /why this question/i });
    expect(why).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByText('No home has been described yet')).toBeNull();

    await userEvent.click(why);
    expect(why).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText('No home has been described yet')).toBeInTheDocument();
  });

  it('offers no reason for a starter question', async () => {
    listing([STARTER]);
    renderCard();
    await screen.findByText(/What made Karen laugh\?/);
    expect(screen.queryByRole('button', { name: /why this question/i })).toBeNull();
  });

  it('"Write about it" navigates with the question seeded and writes nothing', async () => {
    listing([GAP]);
    let writes = 0;
    server.use(
      http.put(RESPONSE, () => (writes++, HttpResponse.json({}))),
      http.post(CONVERSATION, () => (writes++, HttpResponse.json({}))),
    );
    renderCard();
    await userEvent.click(await screen.findByRole('button', { name: 'Write about it' }));

    expect(await screen.findByTestId('where')).toHaveTextContent('/legacy/l1/story/new');
    expect(JSON.parse(screen.getByTestId('state').textContent ?? '')).toEqual({
      seedQuote: 'Where did Karen call home?',
      questionId: 'q_gap',
    });
    expect(writes).toBe(0);
  });

  it('"Talk it through" starts the conversation and opens the AI chat on it', async () => {
    listing([GAP]);
    const started: string[] = [];
    server.use(
      http.post(CONVERSATION, ({ params }) => {
        started.push(String(params.question_id));
        return HttpResponse.json({ conversation_id: 'conv-9' });
      }),
    );
    renderCard();
    await userEvent.click(await screen.findByRole('button', { name: 'Talk it through' }));

    await waitFor(() =>
      expect(screen.getByTestId('where')).toHaveTextContent(
        '/legacy/l1?tab=ai&conversation=conv-9&seed=question',
      ),
    );
    expect(started).toEqual(['q_gap']);
  });

  it('stays put and says so when the conversation cannot start', async () => {
    listing([GAP]);
    server.use(http.post(CONVERSATION, () => HttpResponse.json({ detail: 'gone' }, { status: 404 })));
    renderCard();
    await userEvent.click(await screen.findByRole('button', { name: 'Talk it through' }));

    expect(await screen.findByRole('status')).toBeInTheDocument();
    expect(screen.getByText(/Where did Karen call home\?/)).toBeInTheDocument();
  });

  it('"Another question" cycles through the list without writing', async () => {
    listing([GAP, STARTER]);
    let writes = 0;
    server.use(http.put(RESPONSE, () => (writes++, HttpResponse.json({}))));
    renderCard();
    await screen.findByText(/Where did Karen call home\?/);
    const another = screen.getByRole('button', { name: 'Another question' });

    await userEvent.click(another);
    expect(screen.getByText(/What made Karen laugh\?/)).toBeInTheDocument();
    await userEvent.click(another);
    expect(screen.getByText(/Where did Karen call home\?/)).toBeInTheDocument();
    expect(writes).toBe(0);
  });

  it('"Another question" asks for a larger list at the end, then shows the next', async () => {
    const asked = listing([GAP, STARTER], true);
    server.use(
      http.get(QUESTIONS, ({ request }) => {
        const limit = new URL(request.url).searchParams.get('limit');
        asked.push(limit ?? '');
        return HttpResponse.json(
          limit === '20' ? answer([GAP, STARTER, THIRD]) : answer([GAP, STARTER], true),
        );
      }),
    );
    renderCard();
    await screen.findByText(/Where did Karen call home\?/);
    await userEvent.click(screen.getByRole('button', { name: 'Another question' }));
    await userEvent.click(screen.getByRole('button', { name: 'Another question' }));

    expect(await screen.findByText(/What did Karen cook\?/)).toBeInTheDocument();
    expect(asked).toContain('20');
  });

  it('hides "Another question" when there is only one', async () => {
    listing([GAP]);
    renderCard();
    await screen.findByText(/Where did Karen call home\?/);
    expect(screen.queryByRole('button', { name: 'Another question' })).toBeNull();
  });

  it('"Not now" puts the question away and shows the next one', async () => {
    const bodies: unknown[] = [];
    server.use(
      http.get(QUESTIONS, () => HttpResponse.json(answer([GAP, STARTER]))),
      http.put(RESPONSE, async ({ request, params }) => {
        bodies.push({ id: params.question_id, ...(await request.json() as object) });
        server.use(http.get(QUESTIONS, () => HttpResponse.json(answer([STARTER]))));
        return HttpResponse.json({
          question_id: 'q_gap', response: 'put_away', story_id: null, conversation_id: null, updated_at: 'x',
        });
      }),
    );
    renderCard();
    await userEvent.click(await screen.findByRole('button', { name: 'Not now' }));

    expect(await screen.findByText(/What made Karen laugh\?/)).toBeInTheDocument();
    expect(bodies).toEqual([{ id: 'q_gap', response: 'put_away' }]);
  });

  it('disappears when the last question is put away', async () => {
    server.use(
      http.get(QUESTIONS, () => HttpResponse.json(answer([GAP]))),
      http.put(RESPONSE, () => {
        server.use(http.get(QUESTIONS, () => HttpResponse.json(answer([]))));
        return HttpResponse.json({
          question_id: 'q_gap', response: 'put_away', story_id: null, conversation_id: null, updated_at: 'x',
        });
      }),
    );
    const { container } = renderCard();
    await userEvent.click(await screen.findByRole('button', { name: 'Not now' }));
    await waitFor(() => expect(container).toBeEmptyDOMElement());
  });
});
