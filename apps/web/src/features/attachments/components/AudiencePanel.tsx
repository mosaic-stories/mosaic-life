// Who can see a story, shown under the photos on the edit page. It says so
// plainly when only the author can ("Only you can see this"), names any gallery
// a photo already sits in (a personal story does not hide that), and, when the
// chosen visibility would reach other people, lists the legacies and the whole
// files they could open. For a captured story whose audience changed after the
// author looked, it shows the refreshed list and asks again.
import { Lock, Users } from 'lucide-react';
import { Button } from '@/components/ui/button';
import type {
  WorldAudienceFile,
  WorldAudienceGalleryLegacy,
  WorldAudienceLegacy,
  WorldStoryAudience,
} from '@/sdk/world';

export interface AudiencePanelProps {
  /** The preview for the visibility now chosen; undefined while it loads. */
  audience: WorldStoryAudience | undefined;
  isLoading: boolean;
  isError: boolean;
  /** The visibility chosen on the page (the preview is for this one). */
  visibility: WorldStoryAudience['visibility'];
  /** Set when the server said the audience changed; shown until confirmed. */
  conflict: WorldStoryAudience | null;
  onConfirm: () => void;
}

function listNames(names: string[]): string {
  if (names.length <= 1) return names[0] ?? '';
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
}

function galleryLine(audiences: WorldAudienceGalleryLegacy[]): string {
  if (audiences.length === 0) return 'This photo is already in a gallery, so that gallery’s members can see it.';
  if (audiences.length === 1) {
    return `This photo is already in ${audiences[0]!.legacy_name}’s gallery, so its members can see it.`;
  }
  return `This photo is already in the galleries of ${listNames(
    audiences.map((a) => a.legacy_name),
  )}, so their members can see it.`;
}

// A photo from another member's gallery: attaching it grants nothing, so only
// the members of the gallery (or galleries) that hold it can see it here.
function otherOwnerLine(audiences: WorldAudienceGalleryLegacy[]): string {
  if (audiences.length === 0) return 'Only members of the gallery that holds it can see this photo.';
  return `Only members of ${listNames(audiences.map((a) => a.legacy_name))} can see this photo.`;
}

function viaText(entry: WorldAudienceLegacy, all: WorldAudienceLegacy[]): string {
  if (entry.via !== 'link') return '';
  const from = all.find((a) => a.legacy_id === entry.via_legacy_id)?.legacy_name;
  return from ? `through a link from ${from}` : 'through a link';
}

function memberText(count: number): string {
  return count === 1 ? '1 member' : `${count} members`;
}

function SharingSummary({ audience }: { audience: WorldStoryAudience }) {
  const { audiences, files, derived_text: derived, public: isPublic } = audience;
  return (
    <div className="space-y-3" data-testid="audience-summary">
      <p className="flex items-start gap-2 text-sm font-medium text-neutral-700">
        <Users className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <span>When you share it this way, these people can see it</span>
      </p>
      {isPublic && <p className="text-sm text-neutral-600">Anyone can read it, signed in or not.</p>}
      {audiences.length > 0 && (
        <ul className="space-y-1.5" aria-label="Who can see this story">
          {audiences.map((entry) => (
            <li
              key={`${entry.legacy_id}-${entry.via}`}
              className="min-w-0 break-words text-sm text-neutral-600"
            >
              <span className="font-medium text-neutral-800">{entry.legacy_name}</span>
              {' · '}
              {memberText(entry.member_count)}
              {entry.via === 'link' && (
                <span className="text-neutral-500"> ({viaText(entry, audiences)})</span>
              )}
            </li>
          ))}
        </ul>
      )}
      {files.length > 0 && (
        <div className="space-y-1.5">
          <p className="text-sm text-neutral-600">They could open these whole files:</p>
          <ul className="space-y-1" aria-label="Files they could open">
            {files.map((file: WorldAudienceFile) => (
              <li key={file.media_id} className="min-w-0 break-words text-sm text-neutral-600">
                <span className="break-all font-medium text-neutral-800">{file.filename}</span>
                {` (${file.role})`}
              </li>
            ))}
          </ul>
        </div>
      )}
      {derived.length > 0 && (
        <div className="space-y-1.5">
          <p className="text-sm text-neutral-600">And the text made from them:</p>
          <ul className="space-y-1" aria-label="Text made from the files">
            {derived.map((item, index) => (
              <li key={`${item.kind}-${item.media_id ?? index}`} className="text-sm text-neutral-600">
                {item.kind}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

export function AudiencePanel({
  audience,
  isLoading,
  isError,
  visibility,
  conflict,
  onConfirm,
}: AudiencePanelProps) {
  const shown = conflict ?? audience;
  const galleryFiles = shown?.files.filter((file) => file.in_gallery || file.owned_by_other) ?? [];
  const reachesOthers =
    shown !== undefined &&
    visibility !== 'personal' &&
    (shown.public || shown.audiences.length > 0);

  return (
    <section
      aria-label="Who can see this"
      className="min-w-0 space-y-4 rounded-lg border border-neutral-200 bg-white p-4"
      data-testid="audience-panel"
    >
      {conflict && (
        <div
          role="alert"
          className="space-y-3 rounded-md border border-amber-300 bg-amber-50 p-3"
          data-testid="audience-changed"
        >
          <p className="text-sm font-medium text-neutral-800">
            The audience changed. Please look again before sharing.
          </p>
          <Button type="button" className="min-h-11 min-w-11" onClick={onConfirm}>
            Confirm and share
          </Button>
        </div>
      )}

      {!shown && isLoading && (
        <p aria-live="polite" className="text-sm text-neutral-500">
          Checking who can see this…
        </p>
      )}
      {!shown && isError && !isLoading && (
        <p aria-live="polite" className="text-sm text-neutral-500">
          We couldn’t check who can see this just now.
        </p>
      )}

      {shown && (
        <>
          {shown.only_you && (
            <div className="space-y-1">
              <p className="flex items-center gap-2 text-sm font-medium text-neutral-800">
                <Lock className="size-4 shrink-0" aria-hidden="true" />
                <span>Only you can see this</span>
              </p>
              {shown.draft && visibility !== 'personal' && (
                <p className="text-sm text-neutral-500">
                  It is a draft, so it stays with you until you share it.
                </p>
              )}
            </div>
          )}

          {galleryFiles.length > 0 && (
            <ul className="space-y-2" aria-label="Photos already shared" data-testid="gallery-audiences">
              {galleryFiles.map((file) => (
                <li key={file.media_id} className="min-w-0 break-words text-sm text-neutral-600">
                  <span className="break-all font-medium text-neutral-800">{file.filename}</span>
                  {': '}
                  {file.owned_by_other
                    ? otherOwnerLine(file.gallery_audiences)
                    : galleryLine(file.gallery_audiences)}
                </li>
              ))}
            </ul>
          )}

          {reachesOthers && <SharingSummary audience={shown} />}
        </>
      )}
    </section>
  );
}
