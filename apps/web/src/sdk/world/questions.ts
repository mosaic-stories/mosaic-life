// Open questions for the caller in one legacy (written questions and gaps the
// caller's own view shows), and the two writes behind a question: record a
// reply, or talk it through with the biographer.
import { unwrap, type WorldClient } from './client';
import type { components } from './schema';

/** The caller's open questions for one legacy, and whether they may contribute. */
export type WorldQuestions = components['schemas']['WorldQuestions'];
/** One open question: a gap found in the caller's view, or a written starter. */
export type WorldQuestion = components['schemas']['WorldQuestion'];
/** Why a gap question was asked: the rule, the entity (if any) and a reason. */
export type WorldQuestionGap = components['schemas']['WorldQuestionGap'];

/** The reply that is now recorded for a question. */
export type WorldQuestionResponseRecord = components['schemas']['WorldQuestionResponseRecord'];
/** The biographer conversation started from a question. */
export type WorldQuestionConversation = components['schemas']['WorldQuestionConversation'];

export interface ListQuestionsOptions {
  /** `house` returns only house questions; omit for house questions and every starter. */
  lens?: 'house';
  /** Most questions to return, 1 to 20. The server default is 3. */
  limit?: number;
  signal?: AbortSignal;
}

/**
 * Read the caller's open questions for a legacy. Members below `advocate` get an
 * empty list with `viewer.can_review` false. Throws `WorldApiError`: 403 when
 * the caller is not a member (or the legacy does not exist), 422 for an unknown
 * lens or a limit outside 1 to 20.
 */
export async function listQuestions(
  client: WorldClient,
  legacyId: string,
  options: ListQuestionsOptions = {},
): Promise<WorldQuestions> {
  const query = {
    ...(options.lens ? { lens: options.lens } : {}),
    ...(options.limit !== undefined ? { limit: options.limit } : {}),
  };
  const res = unwrap(
    await client.GET('/api/world/v1/legacies/{legacy_id}/questions', {
      params: { path: { legacy_id: legacyId }, query },
      ...(options.signal ? { signal: options.signal } : {}),
    }),
  );
  if (res.notModified || !res.data) throw new Error('World API answered without a body');
  return res.data;
}

export interface RespondToQuestionBody {
  /** `answered` hides the question for good; `put_away` hides it for 30 days. */
  response: 'answered' | 'put_away';
  /** The caller's own story in this legacy that answers the question. */
  storyId?: string;
}

/**
 * Record the caller's reply to one of their open questions; the latest reply
 * wins. Throws `WorldApiError`: 403 below `advocate` or for a non-member, 404
 * when the question is not among the caller's open questions, 422 when
 * `storyId` is not the caller's own story in this legacy.
 */
export async function respondToQuestion(
  client: WorldClient,
  legacyId: string,
  questionId: string,
  body: RespondToQuestionBody,
  signal?: AbortSignal,
): Promise<WorldQuestionResponseRecord> {
  const res = unwrap(
    await client.PUT('/api/world/v1/legacies/{legacy_id}/questions/{question_id}/response', {
      params: { path: { legacy_id: legacyId, question_id: questionId } },
      body: {
        response: body.response,
        ...(body.storyId ? { story_id: body.storyId } : {}),
      },
      ...(signal ? { signal } : {}),
    }),
  );
  if (res.notModified || !res.data) throw new Error('World API answered without a body');
  return res.data;
}

/**
 * Start a biographer conversation from an open question. The conversation
 * belongs to the legacy, begins with the question as the caller's first
 * message, and the question is recorded as answered with it. Open the AI chat
 * with seed mode `question` to stream the opening. Throws `WorldApiError`: 403
 * below `advocate` or for a non-member, 404 when the question is not open (and
 * then no conversation exists).
 */
export async function startQuestionConversation(
  client: WorldClient,
  legacyId: string,
  questionId: string,
  signal?: AbortSignal,
): Promise<WorldQuestionConversation> {
  const res = unwrap(
    await client.POST('/api/world/v1/legacies/{legacy_id}/questions/{question_id}/conversation', {
      params: { path: { legacy_id: legacyId, question_id: questionId } },
      ...(signal ? { signal } : {}),
    }),
  );
  if (res.notModified || !res.data) throw new Error('World API answered without a body');
  return res.data;
}
