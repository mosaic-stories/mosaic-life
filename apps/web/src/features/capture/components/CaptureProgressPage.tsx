// Where a capture has got to. Polls through `useCapture`, says plainly what is
// happening, and offers the two ways out when reading is not going to finish:
// "Write it myself" and "Try again". When the draft exists the route is
// replaced with its edit page, so Back does not return to this page.
import { useQueryClient } from '@tanstack/react-query';
import { invalidateQuestions } from '@/features/questions/hooks/useQuestions';
import { useEffect } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { ArrowLeft, Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { WorldApiError } from '@/sdk/world';
import { useCapture, useDraftCapture, useRetryCapture } from '../hooks/useCaptures';

export interface CaptureProgressPageProps {
  legacyId: string;
  captureId: string;
}

export function storyEditPath(legacyId: string, storyId: string): string {
  return `/legacy/${legacyId}/story/${storyId}/edit`;
}

export default function CaptureProgressPage({ legacyId, captureId }: CaptureProgressPageProps) {
  const navigate = useNavigate();
  const { data: capture, error, isLoading } = useCapture(legacyId, captureId);
  const draft = useDraftCapture(legacyId);
  const retry = useRetryCapture(legacyId);

  const queryClient = useQueryClient();
  const recording = capture?.kind === 'recording';
  const reason = capture?.transcript?.reason;
  const storyId = capture?.status === 'ready' ? capture.story_id : null;
  useEffect(() => {
    if (storyId && capture?.question_id) void invalidateQuestions(queryClient, legacyId);
    if (storyId && !reason) navigate(storyEditPath(legacyId, storyId), { replace: true });
  }, [storyId, legacyId, navigate, reason, queryClient, capture?.question_id]);

  const writeMyself = async () => {
    try {
      const made = await draft.mutateAsync(captureId);
      if (made.story_id) navigate(storyEditPath(legacyId, made.story_id), { replace: true });
    } catch {
      // The message below says so; the member can press the button again.
    }
  };

  const notFound = error instanceof WorldApiError && (error.status === 404 || error.status === 403);

  let body: React.ReactNode;
  if (isLoading) {
    body = (
      <p role="status" className="text-neutral-600">
        Loading…
      </p>
    );
  } else if (notFound) {
    body = (
      <>
        <p role="status" className="text-neutral-700">
          {"We couldn't find these pages."}
        </p>
        <p className="mt-2 text-sm text-neutral-600">
          They may have been turned into a story already, or they belong to someone else.
        </p>
      </>
    );
  } else if (error || !capture) {
    body = (
      <p role="status" className="text-neutral-700">
        {"We couldn't check on your pages just now. Please try again in a moment."}
      </p>
    );
  } else if (recording && reason && storyId) {
    body = (
      <div className="space-y-4">
        <p role="status">{reason} Your recording is saved.</p>
        <Link className="inline-block underline" to={storyEditPath(legacyId, storyId)}>
          Open your draft
        </Link>
      </div>
    );
  } else if (recording && !storyId) {
    body = (
      <p role="status">
        {capture.status === 'failed'
          ? 'We couldn’t prepare your draft. Your recording is saved.'
          : 'Your draft is being prepared. You can leave this page.'}
      </p>
    );
  } else if (capture.status === 'ready') {
    body = (
      <p role="status" className="flex items-center gap-2 text-neutral-700">
        <Loader2 className="size-4 animate-spin" aria-hidden="true" />
        Opening your draft…
      </p>
    );
  } else if (capture.status === 'waiting') {
    body = (
      <p role="status" className="text-neutral-700">
        {"Reading isn't available right now. Your pages are saved."}
      </p>
    );
  } else if (capture.status === 'failed') {
    body = (
      <p role="status" className="text-neutral-700">
        {"We couldn't read these pages."}
      </p>
    );
  } else {
    body = (
      <p role="status" className="flex items-center gap-2 text-neutral-700">
        <Loader2 className="size-4 animate-spin" aria-hidden="true" />
        {"Reading your pages. You can leave; we'll keep them safe."}
      </p>
    );
  }

  const actionError = draft.isError
    ? "We couldn't make a draft just now. Please try again."
    : retry.isError
      ? "We couldn't start reading again just now. Please try again."
      : null;

  return (
    <main className="mx-auto max-w-2xl px-4 py-8 sm:px-6">
      <Link
        to={`/legacy/${legacyId}`}
        className="mb-6 inline-flex items-center gap-2 text-sm text-neutral-500 hover:text-neutral-800"
      >
        <ArrowLeft className="size-4" aria-hidden="true" />
        Back to the legacy
      </Link>
      <h1 className="font-serif text-2xl font-semibold text-neutral-900">
        {recording ? 'Your recording' : 'Your pages'}
      </h1>
      <div className="mt-4">{body}</div>

      {capture && (capture.can_retry || capture.can_write_myself) && (
        <div className="mt-6 flex flex-wrap gap-3">
          {capture.can_retry && (
            <Button
              type="button"
              className="min-h-11"
              disabled={retry.isPending || draft.isPending}
              onClick={() => retry.mutate(captureId)}
            >
              Try again
            </Button>
          )}
          {capture.can_write_myself && (
            <Button
              type="button"
              variant="outline"
              className="min-h-11"
              disabled={retry.isPending || draft.isPending}
              onClick={() => void writeMyself()}
            >
              Write it myself
            </Button>
          )}
        </div>
      )}

      {actionError && (
        <p role="alert" className="mt-3 text-sm text-destructive">
          {actionError}
        </p>
      )}
    </main>
  );
}
