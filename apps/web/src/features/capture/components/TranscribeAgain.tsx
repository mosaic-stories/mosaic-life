// "Transcribe again" for a recording draft whose transcript is missing. Shown in
// the recording panel on the edit screen only. Finds the capture behind the
// story, offers the existing retry when the server says the member may, says it
// is working while the job runs, and refreshes the transcript (and any text the
// job wrote into the draft) when it is made. Renders nothing in every other case.
import { useEffect } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Button } from '@/components/ui/button';
import { invalidateAttachments } from '@/features/attachments/hooks/useStoryAttachments';
import { storyKeys } from '@/features/story/hooks/useStories';
import { WorldApiError, type WorldCapture } from '@/sdk/world';
import { captureKeys, useCapture, useRetryCapture, useStoryCapture } from '../hooks/useCaptures';
import { derivedTextKeys } from '../hooks/useDerivedTexts';

export interface TranscribeAgainProps {
  legacyId: string;
  storyId: string;
  /** The recording's media id: its derived texts refresh when the transcript is made. */
  mediaId: string;
}

const FAILED_REASON = 'We couldn’t write down the recording. You can try again.';

function retryErrorMessage(error: unknown): string {
  if (error instanceof WorldApiError && error.status === 429) {
    return "You've sent a lot of pages and recordings lately. Please try again in a little while.";
  }
  return "We couldn't start writing down your recording just now. Please try again.";
}

/** A capture that has been asked to write the recording down and has not finished. */
function isWorking(capture: WorldCapture): boolean {
  return (
    capture.status === 'pending' ||
    capture.status === 'working' ||
    capture.transcript?.status === 'pending'
  );
}

export function TranscribeAgain({ legacyId, storyId, mediaId }: TranscribeAgainProps) {
  const queryClient = useQueryClient();
  const lookup = useStoryCapture(legacyId, storyId);
  const listed = lookup.data ?? null;
  const retry = useRetryCapture(legacyId);

  // Read the capture itself (it polls while pending) only once the retry has been
  // accepted: a read started earlier could land after it and show the old state.
  const live = useCapture(legacyId, listed && retry.isSuccess ? listed.id : '');
  const settledByRetry = retry.isSuccess ? live.data : undefined;
  const current = settledByRetry ?? listed;

  const working = retry.isPending || (retry.isSuccess && (!live.data || isWorking(live.data)));
  const made = retry.isSuccess && live.data?.transcript?.status === 'made';

  useEffect(() => {
    if (!made) return;
    void queryClient.invalidateQueries({ queryKey: derivedTextKeys.media(legacyId, mediaId) });
    void invalidateAttachments(queryClient, legacyId, storyId);
    // The job fills the draft's body when it is still empty.
    void queryClient.invalidateQueries({ queryKey: storyKeys.detail(storyId) });
    void queryClient.invalidateQueries({ queryKey: captureKeys.forStory(legacyId, storyId) });
  }, [made, queryClient, legacyId, mediaId, storyId]);

  if (!listed || listed.kind !== 'recording' || made) return null;

  if (working) {
    return (
      <p role="status" className="text-sm text-neutral-700">
        Writing down your recording. You can keep working; the transcript will appear beside it.
        Your own text stays as it is.
      </p>
    );
  }

  if (!current?.can_retry) return null;

  return (
    <div className="space-y-3">
      <p className="text-sm text-neutral-700">{current.transcript?.reason ?? FAILED_REASON}</p>
      <Button
        type="button"
        className="min-h-11"
        disabled={retry.isPending}
        onClick={() => retry.mutate(listed.id)}
      >
        Transcribe again
      </Button>
      {retry.isError && (
        <p role="alert" className="text-sm text-destructive">
          {retryErrorMessage(retry.error)}
        </p>
      )}
    </div>
  );
}
