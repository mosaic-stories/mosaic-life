// Render the original recording or pages alongside the story.
import { AudioWithTranscript } from '@/features/recording/AudioWithTranscript';
import type { WorldAttachmentWithMedia } from '@/sdk/world';
import { TranscriptionToggle } from './TranscriptionToggle';

export interface SourceItemProps {
  legacyId: string;
  source: WorldAttachmentWithMedia;
  /** Zero-based place in the story's pages. */
  index: number;
}

function SourceMedia({ source, index }: { source: WorldAttachmentWithMedia; index: number }) {
  const { media } = source;
  if (media.content_type.startsWith('image/')) {
    return (
      <img
        src={media.content_path}
        alt={`Page ${index + 1}`}
        loading="lazy"
        className="mx-auto max-h-[32rem] w-auto max-w-full rounded-md border border-neutral-200 bg-neutral-50 object-contain"
      />
    );
  }
  return <p className="text-sm text-neutral-500">This file can&apos;t be shown here.</p>;
}

export function SourceItem({ legacyId, source, index }: SourceItemProps) {
  if (source.media.content_type.startsWith('audio/')) {
    return <li><AudioWithTranscript legacyId={legacyId} mediaId={source.media.id} /></li>;
  }
  return (
    <li data-testid="source-item" className="min-w-0 space-y-2">
      <div data-slot="source-media">
        <SourceMedia source={source} index={index} />
      </div>
      <div data-slot="source-transcription">
        <TranscriptionToggle legacyId={legacyId} mediaId={source.media.id} />
      </div>
    </li>
  );
}

export interface SourcesPanelProps {
  legacyId: string;
  /** Source attachments, already in order (see `sourcePages`). */
  sources: WorldAttachmentWithMedia[];
}

export function SourcesPanel({ legacyId, sources }: SourcesPanelProps) {
  if (sources.length === 0) return null;
  return (
    <section aria-label={sources.some(s => s.media.content_type.startsWith('audio/')) ? 'Source recording' : 'Source pages'} className="min-w-0">
      <ol className="space-y-6">
        {sources.map((source, index) => (
          <SourceItem key={source.media.id} legacyId={legacyId} source={source} index={index} />
        ))}
      </ol>
    </section>
  );
}
