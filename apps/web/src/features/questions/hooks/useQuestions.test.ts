import { describe, it, expect } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider, focusManager } from '@tanstack/react-query';
import { createElement } from 'react';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import { mswPath, worldPaths } from '@/sdk/world/testing';
import { invalidateQuestions, questionKeys, useQuestions } from './useQuestions';
import { useRespondToQuestion, useStartQuestionConversation } from './useQuestionResponses';

const LEGACY = 'l1';
const QUESTIONS = mswPath(worldPaths.questions);
const RESPONSE = mswPath(worldPaths.questionResponse);
const CONVERSATION = mswPath(worldPaths.questionConversation);

function question(id: string, kind: 'gap' | 'starter' = 'starter') {
  return {
    id,
    lens: null,
    kind,
    text: `Question ${id}`,
    gap: kind === 'gap' ? { rule: 'no_home', node_id: null, reason: 'No home yet' } : null,
    answer_with: ['story', 'conversation', 'recording'],
  };
}

function list(ids: string[], hasMore = false) {
  return { viewer: { role: 'advocate', can_review: true }, questions: ids.map((id) => question(id)), has_more: hasMore };
}

function setup() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: React.ReactNode }) =>
    createElement(QueryClientProvider, { client: queryClient }, children);
  return { queryClient, wrapper };
}

function cachedIds(queryClient: QueryClient, limit?: number): string[] | undefined {
  return queryClient
    .getQueryData<ReturnType<typeof list>>(questionKeys.list(LEGACY, limit))
    ?.questions.map((q) => q.id);
}

describe('questionKeys', () => {
  it('sits under its own root and groups lists by legacy', () => {
    expect(questionKeys.legacy('l1')).toEqual(['world-questions', 'l1']);
    expect(questionKeys.list('l1', 3).slice(0, 2)).toEqual(questionKeys.legacy('l1'));
  });
});

describe('useQuestions', () => {
  it('asks for the limit it is given', async () => {
    let search = '';
    server.use(
      http.get(QUESTIONS, ({ request }) => {
        search = new URL(request.url).search;
        return HttpResponse.json(list(['a']));
      }),
    );
    const { wrapper } = setup();
    const { result } = renderHook(() => useQuestions(LEGACY, { limit: 5 }), { wrapper });
    await waitFor(() => expect(result.current.data?.questions).toHaveLength(1));
    expect(search).toBe('?limit=5');
  });

  it('keeps the photo a photo gap concerns and the paths it answers with', async () => {
    const photo = {
      id: 'q_photo',
      lens: 'house',
      kind: 'gap',
      text: 'What was happening in this photo?',
      gap: { rule: 'photo_untold', media_id: 'm_photo', node_id: null, reason: 'No story yet' },
      answer_with: ['story', 'recording'],
    };
    server.use(http.get(QUESTIONS, () => HttpResponse.json({ ...list([]), questions: [photo] })));
    const { wrapper } = setup();
    const { result } = renderHook(() => useQuestions(LEGACY), { wrapper });
    await waitFor(() => expect(result.current.data?.questions).toHaveLength(1));
    const [q] = result.current.data?.questions ?? [];
    expect(q?.gap?.media_id).toBe('m_photo');
    expect(q?.answer_with).toEqual(['story', 'recording']);
  });

  it('makes no request when disabled', async () => {
    let asked = 0;
    server.use(http.get(QUESTIONS, () => (asked++, HttpResponse.json(list([])))));
    const { wrapper } = setup();
    renderHook(() => useQuestions(LEGACY, { enabled: false }), { wrapper });
    await new Promise((r) => setTimeout(r, 20));
    expect(asked).toBe(0);
  });

  it('asks again when the tab regains focus', async () => {
    let asked = 0;
    server.use(http.get(QUESTIONS, () => (asked++, HttpResponse.json(list(['a'])))));
    const { wrapper } = setup();
    const { result } = renderHook(() => useQuestions(LEGACY), { wrapper });
    await waitFor(() => expect(result.current.data).toBeDefined());
    expect(asked).toBe(1);

    act(() => {
      focusManager.setFocused(false);
      focusManager.setFocused(true);
    });
    await waitFor(() => expect(asked).toBe(2));
  });

  it('asks again when invalidated', async () => {
    let asked = 0;
    server.use(http.get(QUESTIONS, () => (asked++, HttpResponse.json(list(['a'])))));
    const { wrapper, queryClient } = setup();
    const { result } = renderHook(() => useQuestions(LEGACY), { wrapper });
    await waitFor(() => expect(result.current.data).toBeDefined());

    await act(() => invalidateQuestions(queryClient, LEGACY));
    expect(asked).toBe(2);
  });
});

describe('useRespondToQuestion', () => {
  it('removes the question at once and sends the response', async () => {
    let body: unknown;
    let release: () => void = () => undefined;
    const gate = new Promise<void>((r) => (release = r));
    server.use(
      http.get(QUESTIONS, () => HttpResponse.json(list(['a', 'b'])).clone()),
      http.put(RESPONSE, async ({ request, params }) => {
        body = { ...(await request.json() as object), id: params.question_id };
        await gate;
        // The server now hides the question.
        server.use(http.get(QUESTIONS, () => HttpResponse.json(list(['b']))));
        return HttpResponse.json({
          question_id: 'a', response: 'put_away', story_id: null, conversation_id: null, updated_at: 'x',
        });
      }),
    );
    const { wrapper, queryClient } = setup();
    const questions = renderHook(() => useQuestions(LEGACY), { wrapper });
    await waitFor(() => expect(cachedIds(queryClient)).toEqual(['a', 'b']));
    const respond = renderHook(() => useRespondToQuestion(LEGACY), { wrapper });

    act(() => respond.result.current.mutate({ questionId: 'a', response: 'put_away' }));
    await waitFor(() => expect(cachedIds(queryClient)).toEqual(['b']));
    expect(respond.result.current.isSuccess).toBe(false);

    release();
    await waitFor(() => expect(respond.result.current.isSuccess).toBe(true));
    expect(body).toEqual({ response: 'put_away', id: 'a' });
    await waitFor(() => expect(questions.result.current.data?.questions.map((q) => q.id)).toEqual(['b']));
  });

  it('puts the question back when the write fails', async () => {
    server.use(
      http.get(QUESTIONS, () => HttpResponse.json(list(['a', 'b']))),
      http.put(RESPONSE, () => HttpResponse.json({ detail: 'no' }, { status: 500 })),
    );
    const { wrapper, queryClient } = setup();
    renderHook(() => useQuestions(LEGACY), { wrapper });
    await waitFor(() => expect(cachedIds(queryClient)).toEqual(['a', 'b']));
    const respond = renderHook(() => useRespondToQuestion(LEGACY), { wrapper });

    act(() => respond.result.current.mutate({ questionId: 'a', response: 'put_away' }));
    await waitFor(() => expect(respond.result.current.isError).toBe(true));
    expect(cachedIds(queryClient)).toEqual(['a', 'b']);
  });

  it('removes the question from every cached limit', async () => {
    server.use(
      http.get(QUESTIONS, () => HttpResponse.json(list(['a', 'b']))),
      http.put(RESPONSE, () => HttpResponse.json({ detail: 'no' }, { status: 500 })),
    );
    const { wrapper, queryClient } = setup();
    renderHook(() => useQuestions(LEGACY, { limit: 3 }), { wrapper });
    renderHook(() => useQuestions(LEGACY, { limit: 20 }), { wrapper });
    await waitFor(() => expect(cachedIds(queryClient, 20)).toEqual(['a', 'b']));
    await waitFor(() => expect(cachedIds(queryClient, 3)).toEqual(['a', 'b']));
    const respond = renderHook(() => useRespondToQuestion(LEGACY), { wrapper });

    act(() => respond.result.current.mutate({ questionId: 'a', response: 'put_away' }));
    await waitFor(() => expect(respond.result.current.isError).toBe(true));
    expect(cachedIds(queryClient, 3)).toEqual(['a', 'b']);
    expect(cachedIds(queryClient, 20)).toEqual(['a', 'b']);
  });
});

describe('useStartQuestionConversation', () => {
  it('removes the question and returns the conversation', async () => {
    server.use(
      http.get(QUESTIONS, () => HttpResponse.json(list(['a', 'b']))),
      http.post(CONVERSATION, () => {
        server.use(http.get(QUESTIONS, () => HttpResponse.json(list(['b']))));
        return HttpResponse.json({ conversation_id: 'c1' });
      }),
    );
    const { wrapper, queryClient } = setup();
    renderHook(() => useQuestions(LEGACY), { wrapper });
    await waitFor(() => expect(cachedIds(queryClient)).toEqual(['a', 'b']));
    const start = renderHook(() => useStartQuestionConversation(LEGACY), { wrapper });

    act(() => start.result.current.mutate({ questionId: 'a' }));
    await waitFor(() => expect(start.result.current.data).toEqual({ conversation_id: 'c1' }));
    await waitFor(() => expect(cachedIds(queryClient)).toEqual(['b']));
  });

  it('puts the question back on failure', async () => {
    server.use(
      http.get(QUESTIONS, () => HttpResponse.json(list(['a', 'b']))),
      http.post(CONVERSATION, () => HttpResponse.json({ detail: 'gone' }, { status: 404 })),
    );
    const { wrapper, queryClient } = setup();
    renderHook(() => useQuestions(LEGACY), { wrapper });
    await waitFor(() => expect(cachedIds(queryClient)).toEqual(['a', 'b']));
    const start = renderHook(() => useStartQuestionConversation(LEGACY), { wrapper });

    act(() => start.result.current.mutate({ questionId: 'a' }));
    await waitFor(() => expect(start.result.current.isError).toBe(true));
    expect(cachedIds(queryClient)).toEqual(['a', 'b']);
  });
});
