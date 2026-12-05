import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import {
  createWorldClient,
  listQuestions,
  respondToQuestion,
  startQuestionConversation,
  WorldApiError,
} from './index';
import { mswPath, worldPaths } from './testing';

const LEGACY = '11111111-1111-4111-8111-111111111111';
const QUESTIONS = mswPath(worldPaths.questions);
const RESPONSE = mswPath(worldPaths.questionResponse);
const CONVERSATION = mswPath(worldPaths.questionConversation);
const QUESTION = 'q_abcdefghijklmnopqrst';
const STORY = '22222222-2222-4222-8222-222222222222';

const ANSWER = {
  viewer: { role: 'advocate', can_review: true },
  questions: [
    {
      id: 'q_abcdefghijklmnopqrst',
      lens: 'house',
      kind: 'gap',
      text: 'Where did Karen call home?',
      gap: { rule: 'no_home', node_id: null, reason: 'No home has been described yet' },
      answer_with: ['story', 'conversation'],
    },
  ],
  has_more: true,
};

describe('listQuestions', () => {
  it('asks the legacy-scoped path and returns the body', async () => {
    let url = new URL('http://x');
    server.use(
      http.get(QUESTIONS, ({ request }) => {
        url = new URL(request.url);
        return HttpResponse.json(ANSWER);
      }),
    );

    const res = await listQuestions(createWorldClient(), LEGACY);

    expect(url.pathname).toBe(worldPaths.questions.replace('{legacy_id}', LEGACY));
    expect(url.search).toBe('');
    expect(res).toEqual(ANSWER);
  });

  it('sends lens and limit when given', async () => {
    let search = '';
    server.use(
      http.get(QUESTIONS, ({ request }) => {
        search = new URL(request.url).search;
        return HttpResponse.json(ANSWER);
      }),
    );

    await listQuestions(createWorldClient(), LEGACY, { lens: 'house', limit: 5 });

    const params = new URLSearchParams(search);
    expect(params.get('lens')).toBe('house');
    expect(params.get('limit')).toBe('5');
  });

  it('throws WorldApiError carrying the status for a non-member', async () => {
    server.use(http.get(QUESTIONS, () => HttpResponse.json({ detail: 'no' }, { status: 403 })));

    const error = await listQuestions(createWorldClient(), LEGACY).catch((e: unknown) => e);

    expect(error).toBeInstanceOf(WorldApiError);
    expect((error as WorldApiError).status).toBe(403);
  });

  it('throws WorldApiError for an invalid request', async () => {
    server.use(http.get(QUESTIONS, () => HttpResponse.json({ detail: [] }, { status: 422 })));

    await expect(listQuestions(createWorldClient(), LEGACY)).rejects.toMatchObject({
      status: 422,
    });
  });
});

describe('respondToQuestion', () => {
  it('PUTs the reply and returns the recorded response', async () => {
    let seen: { path: string; method: string; body: unknown } | null = null;
    const record = {
      question_id: QUESTION,
      response: 'answered',
      story_id: STORY,
      conversation_id: null,
      updated_at: '2026-12-05T10:00:00Z',
    };
    server.use(
      http.put(RESPONSE, async ({ request }) => {
        seen = {
          path: new URL(request.url).pathname,
          method: request.method,
          body: await request.json(),
        };
        return HttpResponse.json(record);
      }),
    );

    const res = await respondToQuestion(createWorldClient(), LEGACY, QUESTION, {
      response: 'answered',
      storyId: STORY,
    });

    expect(seen).toEqual({
      path: worldPaths.questionResponse
        .replace('{legacy_id}', LEGACY)
        .replace('{question_id}', QUESTION),
      method: 'PUT',
      body: { response: 'answered', story_id: STORY },
    });
    expect(res).toEqual(record);
  });

  it('omits story_id when none is given', async () => {
    let body: unknown;
    server.use(
      http.put(RESPONSE, async ({ request }) => {
        body = await request.json();
        return HttpResponse.json({
          question_id: QUESTION,
          response: 'put_away',
          story_id: null,
          conversation_id: null,
          updated_at: '2026-12-05T10:00:00Z',
        });
      }),
    );

    await respondToQuestion(createWorldClient(), LEGACY, QUESTION, { response: 'put_away' });

    expect(body).toEqual({ response: 'put_away' });
  });

  it.each([403, 404, 422])('throws WorldApiError carrying %i', async (status) => {
    server.use(http.put(RESPONSE, () => HttpResponse.json({ detail: 'no' }, { status })));

    const error = await respondToQuestion(createWorldClient(), LEGACY, QUESTION, {
      response: 'answered',
    }).catch((e: unknown) => e);

    expect(error).toBeInstanceOf(WorldApiError);
    expect((error as WorldApiError).status).toBe(status);
  });
});

describe('startQuestionConversation', () => {
  it('POSTs and returns the conversation id', async () => {
    let seen: { path: string; method: string } | null = null;
    server.use(
      http.post(CONVERSATION, ({ request }) => {
        seen = { path: new URL(request.url).pathname, method: request.method };
        return HttpResponse.json({ conversation_id: STORY });
      }),
    );

    const res = await startQuestionConversation(createWorldClient(), LEGACY, QUESTION);

    expect(seen).toEqual({
      path: worldPaths.questionConversation
        .replace('{legacy_id}', LEGACY)
        .replace('{question_id}', QUESTION),
      method: 'POST',
    });
    expect(res).toEqual({ conversation_id: STORY });
  });

  it.each([403, 404])('throws WorldApiError carrying %i', async (status) => {
    server.use(http.post(CONVERSATION, () => HttpResponse.json({ detail: 'no' }, { status })));

    const error = await startQuestionConversation(createWorldClient(), LEGACY, QUESTION).catch(
      (e: unknown) => e,
    );

    expect(error).toBeInstanceOf(WorldApiError);
    expect((error as WorldApiError).status).toBe(status);
  });
});
