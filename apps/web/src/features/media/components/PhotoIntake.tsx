// The parts of a photo's panel that come from the World API: what the uploader
// sees while the photo is prepared (and the date and place read from the file),
// and the photo's automatic description for everyone who can read it.
import { Loader2, Sparkles } from 'lucide-react';
import { WorldApiError, type WorldMediaDetail } from '@/sdk/world';
import DetailSection from './DetailSection';
import { usePhotoActions } from '@/features/media/hooks/usePhotoDetails';

/** "2018-07-14" -> "14 July 2018", the app's day-month-year wording. */
export function formatSuggestedDate(isoDate: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(isoDate);
  if (!match) return isoDate;
  const date = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3])));
  if (Number.isNaN(date.getTime())) return isoDate;
  return date.toLocaleDateString('en-GB', {
    day: 'numeric',
    month: 'long',
    year: 'numeric',
    timeZone: 'UTC',
  });
}

type Actions = ReturnType<typeof usePhotoActions>;

const buttonClass =
  'text-xs text-neutral-700 hover:text-neutral-900 bg-white border border-stone-300 rounded-md px-2.5 py-1 transition-colors disabled:opacity-50';
const quietButtonClass =
  'text-xs text-neutral-500 hover:text-neutral-700 px-1.5 py-1 transition-colors disabled:opacity-50';

interface PhotoPreparationProps {
  detail: WorldMediaDetail;
  actions: Actions;
  onRemove?: () => void;
}

/** Uploader only: preparing, failed, and the suggestions read from the file. */
export function PhotoPreparation({ detail, actions, onRemove }: PhotoPreparationProps) {
  const { updateDetails, retryPreparation } = actions;
  const suggestions = detail.suggestions;
  const takenOn = suggestions?.taken_on ?? null;
  const place = suggestions?.place ?? null;
  const formattedDate = takenOn ? formatSuggestedDate(takenOn) : null;
  const busy = updateDetails.isPending;

  if (!detail.preparing && !detail.preparation_failed && !takenOn && !place) return null;

  return (
    <div className="mb-4 space-y-2">
      {detail.preparing && !detail.preparation_failed && (
        <p role="status" className="flex items-center gap-2 text-sm text-neutral-500">
          <Loader2 size={14} className="animate-spin" aria-hidden="true" />
          Preparing
        </p>
      )}

      {detail.preparation_failed && (
        <div role="alert" className="rounded-lg border border-amber-200 bg-amber-50 p-3 space-y-2">
          <p className="text-sm text-amber-900">We couldn&apos;t prepare this photo</p>
          <p className="text-xs text-amber-800">
            Only you can see it until it is ready. You can try again or remove it.
          </p>
          <div className="flex items-center gap-2">
            <button
              type="button"
              className={buttonClass}
              disabled={retryPreparation.isPending}
              onClick={() => retryPreparation.mutate()}
            >
              Try again
            </button>
            {onRemove && (
              <button type="button" className={buttonClass} onClick={onRemove}>
                Remove
              </button>
            )}
          </div>
          {retryPreparation.isError && (
            <p className="text-xs text-amber-800">We couldn&apos;t try again just now. Please try in a moment.</p>
          )}
        </div>
      )}

      {formattedDate && (
        <div className="rounded-lg bg-stone-50 border border-stone-200 p-3 space-y-1.5">
          <p className="text-sm text-neutral-700">
            The photo&apos;s file says it was taken on {formattedDate}.
          </p>
          <div className="flex items-center gap-1">
            <button
              type="button"
              className={buttonClass}
              disabled={busy}
              aria-label={`Use ${formattedDate}`}
              onClick={() =>
                updateDetails.mutate({ date_taken: formattedDate, dismiss: ['taken_on'] })
              }
            >
              Use {formattedDate}
            </button>
            <button
              type="button"
              className={quietButtonClass}
              disabled={busy}
              aria-label="Dismiss date suggestion"
              onClick={() => updateDetails.mutate({ dismiss: ['taken_on'] })}
            >
              Dismiss
            </button>
          </div>
        </div>
      )}

      {place && (
        <div className="rounded-lg bg-stone-50 border border-stone-200 p-3 space-y-1.5">
          <p className="text-sm text-neutral-700">The photo&apos;s file places it {place}.</p>
          <div className="flex items-center gap-1">
            <button
              type="button"
              className={buttonClass}
              disabled={busy}
              aria-label={`Use ${place}`}
              onClick={() => updateDetails.mutate({ location: place, dismiss: ['place'] })}
            >
              Use {place}
            </button>
            <button
              type="button"
              className={quietButtonClass}
              disabled={busy}
              aria-label="Dismiss place suggestion"
              onClick={() => updateDetails.mutate({ dismiss: ['place'] })}
            >
              Dismiss
            </button>
          </div>
        </div>
      )}

      {updateDetails.isError && (
        <p className="text-xs text-neutral-500">We couldn&apos;t save that just now. Please try again.</p>
      )}
    </div>
  );
}

function describeError(error: unknown): string {
  if (error instanceof WorldApiError && error.status === 429) {
    return "That's a lot of descriptions for now. Please try again in a little while.";
  }
  return "We couldn't ask for a description just now. Please try again.";
}

interface PhotoDescriptionProps {
  detail: WorldMediaDetail;
  /** The description text once read; null while loading or when there is none. */
  text: string | null;
  actions: Actions;
}

/** Everyone who can read the photo: the automatic description and its actions. */
export function PhotoDescription({ detail, text, actions }: PhotoDescriptionProps) {
  const { requestDescription, removeDescription } = actions;
  const status = detail.description_status;

  if (status === 'none' && !detail.can_describe) return null;

  return (
    <DetailSection icon={Sparkles} title="Described automatically">
      <div className="space-y-2">
        {status === 'ready' && text && (
          <p className="text-sm text-neutral-800 leading-relaxed whitespace-pre-line">{text}</p>
        )}

        {status === 'queued' && (
          <p role="status" className="text-sm text-neutral-500">A description is on its way.</p>
        )}

        {status === 'waiting' && (
          <p role="status" className="text-sm text-neutral-500">
            A description will be written when this is available.
          </p>
        )}

        {status === 'failed' && (
          <p className="text-sm text-neutral-500">We couldn&apos;t write a description this time.</p>
        )}

        <div className="flex items-center gap-1">
          {detail.can_describe && (
            <button
              type="button"
              className={buttonClass}
              disabled={requestDescription.isPending}
              onClick={() => requestDescription.mutate()}
            >
              {status === 'failed' ? 'Try again' : 'Describe this photo'}
            </button>
          )}
          {detail.can_remove_description && (
            <button
              type="button"
              className={quietButtonClass}
              disabled={removeDescription.isPending}
              onClick={() => removeDescription.mutate()}
            >
              Remove
            </button>
          )}
        </div>

        {requestDescription.isError && (
          <p role="status" className="text-xs text-neutral-500">
            {describeError(requestDescription.error)}
          </p>
        )}
        {removeDescription.isError && (
          <p role="status" className="text-xs text-neutral-500">
            We couldn&apos;t remove the description just now. Please try again.
          </p>
        )}
      </div>
    </DetailSection>
  );
}
