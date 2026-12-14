// One open question for a legacy, with the ways to answer it. Shows no counts,
// progress or badges (question-cards spec: calm cards). Nothing is written on
// "Write about it" (the edit page records the answer on first input) or on
// "Another question"; only "Not now" and "Talk it through" write.
import { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { ChevronDown, MessageSquare, PenLine } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { worldClient } from '@/features/knowledge/worldClient';
import { WorldApiError, getMedia } from '@/sdk/world';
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
  /** A photo question's photo, shown on the edit page and attached with the first input. */
  attachMediaIds?: string[];
}

/**
 * The photo a photo question asks about, with the little the photo says about
 * itself. Quiet while it loads or when it cannot be read; when the photo is
 * gone (404) it tells the card, which moves on to the next question.
 */
function QuestionPhoto({
  legacyId,
  mediaId,
  onGone,
}: {
  legacyId: string;
  mediaId: string;
  onGone: (mediaId: string) => void;
}) {
  const photo = useQuery({
    queryKey: ['question-photo', legacyId, mediaId],
    queryFn: ({ signal }) => getMedia(worldClient, legacyId, mediaId, signal),
    retry: false,
  });
  const [broken, setBroken] = useState(false);
  const gone = photo.error instanceof WorldApiError && photo.error.status === 404;
  useEffect(() => {
    if (gone) onGone(mediaId);
  }, [gone, mediaId, onGone]);

  if (!photo.data || broken) return null;
  const { caption, date_taken: dateTaken, location, content_path: src } = photo.data;
  const details = [dateTaken, location].filter(Boolean).join(' · ');
  return (
    <figure className="mb-3">
      <img
        src={src}
        alt={caption || 'Photo'}
        className="max-h-48 w-auto max-w-full rounded-md border bg-neutral-50 object-contain"
        onError={() => setBroken(true)}
      />
      {(caption || details) && (
        <figcaption className="mt-1.5 text-xs text-muted-foreground">
          {caption && <span className="block">{caption}</span>}
          {details && <span className="block">{details}</span>}
        </figcaption>
      )}
    </figure>
  );
}

export default function QuestionCard({ legacyId, legacyName }: QuestionCardProps) {
  const navigate = useNavigate();
  const [limit, setLimit] = useState(FIRST_LIMIT);
  const [index, setIndex] = useState(0);
  const [whyOpen, setWhyOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  // Photos found gone: their questions are skipped without a word.
  const [gonePhotos, setGonePhotos] = useState<ReadonlySet<string>>(new Set());
  const markGone = useCallback(
    (mediaId: string) => setGonePhotos((seen) => (seen.has(mediaId) ? seen : new Set(seen).add(mediaId))),
    [],
  );

  const { data, isPlaceholderData } = useQuestions(legacyId, { limit });
  const respond = useRespondToQuestion(legacyId);
  const start = useStartQuestionConversation(legacyId);

  const questions = (data?.questions ?? []).filter(
    (q) => !(q.gap?.media_id && gonePhotos.has(q.gap.media_id)),
  );
  if (questions.length === 0) return null;

  // Past the end means a larger list is on its way (the smaller one stays up
  // meanwhile) or the list shrank: wrap to the first.
  const shownIndex = index < questions.length ? index : isPlaceholderData ? questions.length - 1 : 0;
  const question = questions[shownIndex];
  if (!question) return null;

  const photoId = question.gap?.media_id ?? null;
  const reason = question.kind === 'gap' ? (question.gap?.reason ?? null) : null;
  const canCycle = questions.length > 1 || data?.has_more === true;
  const busy = respond.isPending || start.isPending;

  const showQuestion = (next: number) => {
    setIndex(next);
    setWhyOpen(false);
    setNotice(null);
  };

  const handleWrite = () => {
    const state: QuestionSeedState = {
      seedQuote: question.text,
      questionId: question.id,
      ...(photoId && { attachMediaIds: [photoId] }),
    };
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

      {photoId && <QuestionPhoto legacyId={legacyId} mediaId={photoId} onGone={markGone} />}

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
          {photoId ? 'Tell the story of this photo' : 'Write about it'}
        </Button>
        {question.answer_with?.includes('conversation') && (
          <Button variant="outline" size="sm" onClick={handleTalk} disabled={busy}>
            <MessageSquare className="h-4 w-4" aria-hidden="true" />
            Talk it through
          </Button>
        )}
        {question.answer_with?.includes('recording') && (
          <Button variant="outline" size="sm" disabled={busy}
            onClick={() => navigate(`/legacy/${legacyId}/capture/recording`, {
              state: {
                question: { id: question.id, text: question.text },
                ...(photoId && { photo: { media_id: photoId } }),
              },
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
