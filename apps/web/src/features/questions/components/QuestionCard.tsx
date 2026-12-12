// One open question for a legacy, with the ways to answer it. Shows no counts,
// progress or badges (question-cards spec: calm cards). Nothing is written on
// "Write about it" (the edit page records the answer on first input) or on
// "Another question"; only "Not now" and "Talk it through" write.
import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ChevronDown, MessageSquare, PenLine } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { useQuestions } from '../hooks/useQuestions';
import { useRespondToQuestion, useStartQuestionConversation } from '../hooks/useQuestionResponses';

/** Questions asked for first; "Another question" asks for up to `MORE_LIMIT` at the end. */
const FIRST_LIMIT = 3;
const MORE_LIMIT = 20;

export interface QuestionCardProps {
  legacyId: string;
  legacyName: string;
}

/** Router state the story edit page reads to seed the question and record the answer. */
export interface QuestionSeedState {
  seedQuote: string;
  questionId: string;
}

export default function QuestionCard({ legacyId, legacyName }: QuestionCardProps) {
  const navigate = useNavigate();
  const [limit, setLimit] = useState(FIRST_LIMIT);
  const [index, setIndex] = useState(0);
  const [whyOpen, setWhyOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const { data, isPlaceholderData } = useQuestions(legacyId, { limit });
  const respond = useRespondToQuestion(legacyId);
  const start = useStartQuestionConversation(legacyId);

  const questions = data?.questions ?? [];
  if (questions.length === 0) return null;

  // Past the end means a larger list is on its way (the smaller one stays up
  // meanwhile) or the list shrank: wrap to the first.
  const shownIndex = index < questions.length ? index : isPlaceholderData ? questions.length - 1 : 0;
  const question = questions[shownIndex];
  if (!question) return null;

  const reason = question.kind === 'gap' ? (question.gap?.reason ?? null) : null;
  const canCycle = questions.length > 1 || data?.has_more === true;
  const busy = respond.isPending || start.isPending;

  const showQuestion = (next: number) => {
    setIndex(next);
    setWhyOpen(false);
    setNotice(null);
  };

  const handleWrite = () => {
    const state: QuestionSeedState = { seedQuote: question.text, questionId: question.id };
    navigate(`/legacy/${legacyId}/story/new`, { state });
  };

  const handleTalk = () => {
    setNotice(null);
    start.mutate(
      { questionId: question.id },
      {
        onSuccess: ({ conversation_id }) =>
          navigate(`/legacy/${legacyId}?tab=ai&conversation=${conversation_id}&seed=question`),
        onError: () => setNotice('That did not start just now. Please try again.'),
      },
    );
  };

  const handleAnother = () => {
    if (shownIndex + 1 < questions.length) {
      showQuestion(shownIndex + 1);
    } else if (data?.has_more && limit < MORE_LIMIT) {
      setLimit(MORE_LIMIT);
      showQuestion(questions.length);
    } else {
      showQuestion(0);
    }
  };

  const handleNotNow = () => {
    setWhyOpen(false);
    setNotice(null);
    // The cache drops the question at once, so the next one slides into this index.
    respond.mutate(
      { questionId: question.id, response: 'put_away' },
      { onError: () => setNotice('That did not save just now. Please try again.') },
    );
  };

  return (
    <Card
      role="region"
      aria-label={`A question about ${legacyName}`}
      className="gap-0 p-5 bg-gradient-to-br from-theme-background to-theme-surface border-neutral-200"
    >
      <p className="text-xs text-muted-foreground mb-2">For {legacyName}</p>
      <p className="text-base italic leading-relaxed mb-3">&ldquo;{question.text}&rdquo;</p>

      {reason && (
        <div className="mb-3">
          <button
            type="button"
            className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
            aria-expanded={whyOpen}
            aria-controls={`question-why-${question.id}`}
            onClick={() => setWhyOpen((open) => !open)}
          >
            Why this question?
            <ChevronDown className={`h-3.5 w-3.5 ${whyOpen ? 'rotate-180' : ''}`} aria-hidden="true" />
          </button>
          {whyOpen && (
            <p id={`question-why-${question.id}`} className="mt-1.5 text-sm text-muted-foreground">
              {reason}
            </p>
          )}
        </div>
      )}

      <div className="flex flex-wrap gap-2">
        <Button size="sm" onClick={handleWrite} disabled={busy}>
          <PenLine className="h-4 w-4" aria-hidden="true" />
          Write about it
        </Button>
        <Button variant="outline" size="sm" onClick={handleTalk} disabled={busy}>
          <MessageSquare className="h-4 w-4" aria-hidden="true" />
          Talk it through
        </Button>
        {question.answer_with?.includes('recording') && (
          <Button variant="outline" size="sm" disabled={busy}
            onClick={() => navigate(`/legacy/${legacyId}/capture/recording`, {
              state: { question: { id: question.id, text: question.text } },
            })}>
            Say it out loud
          </Button>
        )}
      </div>
      <div className="mt-2 flex flex-wrap gap-1">
        {canCycle && (
          <Button variant="ghost" size="sm" onClick={handleAnother} disabled={busy}>
            Another question
          </Button>
        )}
        <Button variant="ghost" size="sm" onClick={handleNotNow} disabled={busy}>
          Not now
        </Button>
      </div>

      {notice && (
        <p role="status" className="mt-2 text-sm text-muted-foreground">
          {notice}
        </p>
      )}
    </Card>
  );
}
