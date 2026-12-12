// Puts a story's source pages beside its text. With no sources it renders the
// children untouched. Wide screens get a resizable split (pages 40%, text 60%);
// below the `md` breakpoint the pages fold above the text behind a "Show the
// pages" control. `useIsMobile` is read only here, so a story with no sources
// never asks the browser for its width.
import { useId, useState, type ReactNode } from 'react';
import { ChevronDown } from 'lucide-react';
import {
  ResizableHandle,
  ResizablePanel,
  ResizablePanelGroup,
} from '@/components/ui/resizable';
import { useIsMobile } from '@/components/ui/use-mobile';
import type { WorldAttachmentWithMedia } from '@/sdk/world';
import { SourcesPanel } from './SourcesPanel';

export interface SourcesLayoutProps {
  legacyId: string;
  sources: WorldAttachmentWithMedia[];
  /** Offered under a recording that has no transcript. Omit on the reading page. */
  emptyAction?: ReactNode;
  children: ReactNode;
}

function FoldedSources({ legacyId, sources, emptyAction }: Omit<SourcesLayoutProps, 'children'>) {
  const [open, setOpen] = useState(false);
  const regionId = useId();
  return (
    <div className="min-w-0 space-y-3">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={regionId}
        onClick={() => setOpen((value) => !value)}
        className="inline-flex min-h-11 items-center gap-2 text-sm font-medium text-neutral-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-theme-primary focus-visible:ring-offset-2"
      >
        <ChevronDown
          aria-hidden="true"
          className={`size-4 transition-transform ${open ? 'rotate-180' : ''}`}
        />
        {sources.some(s => s.media.content_type.startsWith('audio/')) ? 'Show the recording' : 'Show the pages'}
      </button>
      <div id={regionId} hidden={!open} className="min-w-0">
        {open && <SourcesPanel legacyId={legacyId} sources={sources} emptyAction={emptyAction} />}
      </div>
    </div>
  );
}

function WithSources({ legacyId, sources, emptyAction, children }: SourcesLayoutProps) {
  const isMobile = useIsMobile();

  if (isMobile) {
    return (
      <div className="min-w-0 space-y-4">
        <FoldedSources legacyId={legacyId} sources={sources} emptyAction={emptyAction} />
        {children}
      </div>
    );
  }

  return (
    <ResizablePanelGroup
      direction="horizontal"
      className="min-h-[32rem] items-stretch"
      data-testid="sources-layout"
    >
      <ResizablePanel defaultSize={40} minSize={25} maxSize={60}>
        <div className="max-h-[80vh] overflow-y-auto pr-4">
          <SourcesPanel legacyId={legacyId} sources={sources} emptyAction={emptyAction} />
        </div>
      </ResizablePanel>
      <ResizableHandle withHandle />
      <ResizablePanel defaultSize={60} minSize={40}>
        <div className="min-w-0 pl-4">{children}</div>
      </ResizablePanel>
    </ResizablePanelGroup>
  );
}

export function SourcesLayout({ legacyId, sources, emptyAction, children }: SourcesLayoutProps) {
  if (sources.length === 0) return <>{children}</>;
  return (
    <WithSources legacyId={legacyId} sources={sources} emptyAction={emptyAction}>
      {children}
    </WithSources>
  );
}
