// Keeps the held snapshot current while the section is open (design D6, D9).
//
// Every stream event, and every sync the SDK asks for (the tab came back, the
// stream dropped, the stream is unavailable), refetches the snapshot, which is
// a conditional request: 304 when nothing visible changed. Nothing here is
// shown to the member. When live updates are off (503/429, no EventSource) the
// SDK falls back to syncing when the tab regains focus, and the section simply
// loads and refreshes as usual.
import { useEffect } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { subscribeWorldEvents } from '@/sdk/world';
import { invalidateQuestions } from '@/features/questions/hooks/useQuestions';
import { worldQuery } from './useWorld';

export function useWorldLive(legacyId: string, active: boolean): void {
  const queryClient = useQueryClient();

  useEffect(() => {
    if (!active) return;
    let running = false;
    let again = false;

    // One sync at a time, plus one more if something arrived meanwhile: the
    // running request may have been answered before that change.
    const sync = async (): Promise<void> => {
      if (running) {
        again = true;
        return;
      }
      running = true;
      try {
        do {
          again = false;
          await queryClient.fetchQuery({ ...worldQuery(queryClient, legacyId), staleTime: 0 });
        } while (again);
      } finally {
        running = false;
      }
    };

    // The legacy page's question card reads the same World view, so the same
    // events and syncs mark its list stale. No stream of its own is opened.
    const stale = (): void => void invalidateQuestions(queryClient, legacyId).catch(() => undefined);

    const stop = subscribeWorldEvents(legacyId, {
      includeDisputed: true,
      onEvent: () => {
        stale();
        void sync().catch(() => undefined);
      },
      onSyncNeeded: async () => {
        stale();
        await sync();
      },
    });
    // Nothing syncs when the stream first opens, so cover the gap since the load.
    void sync().catch(() => undefined);
    return stop;
  }, [queryClient, legacyId, active]);
}
