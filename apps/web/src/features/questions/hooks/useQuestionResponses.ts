// The two writes behind a question card. Both take the question out of the
// cached lists at once, put it back if the write fails, and ask again when the
// write settles so the lists match the server.
import { useMutation, useQueryClient, type QueryClient } from '@tanstack/react-query';
import {
  respondToQuestion,
  startQuestionConversation,
  type RespondToQuestionBody,
  type WorldQuestionConversation,
  type WorldQuestionResponseRecord,
  type WorldQuestions,
} from '@/sdk/world';
import { worldClient } from '@/features/knowledge/worldClient';
import { invalidateQuestions, questionKeys } from './useQuestions';

type Held = [readonly unknown[], WorldQuestions | undefined][];

interface Rollback {
  held: Held;
}

/** Take a question out of every cached list for the legacy; return what was held. */
async function removeFromCache(
  queryClient: QueryClient,
  legacyId: string,
  questionId: string,
): Promise<Rollback> {
  const key = questionKeys.legacy(legacyId);
  // A read that lands after the removal would put the question back.
  await queryClient.cancelQueries({ queryKey: key });
  const held = queryClient.getQueriesData<WorldQuestions>({ queryKey: key });
  queryClient.setQueriesData<WorldQuestions>({ queryKey: key }, (list) =>
    list ? { ...list, questions: list.questions.filter((q) => q.id !== questionId) } : list,
  );
  return { held };
}

function restore(queryClient: QueryClient, context: Rollback | undefined): void {
  context?.held.forEach(([key, data]) => queryClient.setQueryData(key, data));
}

export interface RespondVariables extends RespondToQuestionBody {
  questionId: string;
}

export function useRespondToQuestion(legacyId: string) {
  const queryClient = useQueryClient();
  return useMutation<WorldQuestionResponseRecord, Error, RespondVariables, Rollback>({
    mutationFn: ({ questionId, ...body }) =>
      respondToQuestion(worldClient, legacyId, questionId, body),
    onMutate: ({ questionId }) => removeFromCache(queryClient, legacyId, questionId),
    onError: (_error, _vars, context) => restore(queryClient, context),
    onSettled: () => invalidateQuestions(queryClient, legacyId),
  });
}

export interface StartConversationVariables {
  questionId: string;
}

export function useStartQuestionConversation(legacyId: string) {
  const queryClient = useQueryClient();
  return useMutation<WorldQuestionConversation, Error, StartConversationVariables, Rollback>({
    mutationFn: ({ questionId }) => startQuestionConversation(worldClient, legacyId, questionId),
    onMutate: ({ questionId }) => removeFromCache(queryClient, legacyId, questionId),
    onError: (_error, _vars, context) => restore(queryClient, context),
    onSettled: () => invalidateQuestions(queryClient, legacyId),
  });
}
