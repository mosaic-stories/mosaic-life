// "New" labels (spec: Newly gathered details are marked quietly).
//
// One private document per member and legacy (app `web`, scope `me`, key
// `details.last-seen`) holds the time the member last opened the section. On
// opening, the threshold is read once and kept for the visit; then the current
// time is written, which does not move the threshold. A first visit (no
// document) labels nothing.
//
// Time: the written value is the client's clock, corrected to the server's
// `updated_at` when the two differ by more than a few seconds, so it compares
// fairly with entities' server-set `created_at` even on a skewed clock.
import { useEffect, useRef, useState } from 'react';
import { createAppState, WorldApiError, type AppStateRef } from '@/sdk/world';
import { worldClient } from '@/features/knowledge/worldClient';

const appState = createAppState(worldClient);
const SKEW_MS = 5_000;

async function openVisit(legacyId: string): Promise<number | null> {
  const ref: AppStateRef = { legacyId, appId: 'web', scope: 'me', key: 'details.last-seen' };
  let entry: Awaited<ReturnType<typeof appState.read<string>>> | null = null;
  try {
    entry = await appState.read<string>(ref);
  } catch (error) {
    // Missing: a first visit. Anything else: show no labels and leave the document alone.
    if (!(error instanceof WorldApiError && error.status === 404)) return null;
  }
  const parsed = entry ? Date.parse(entry.value) : Number.NaN;
  const since = Number.isNaN(parsed) ? null : parsed;

  try {
    const now = new Date();
    const saved = entry
      ? await appState.write(entry, now.toISOString())
      : await appState.create(ref, now.toISOString());
    const server = Date.parse(saved.updatedAt);
    if (!Number.isNaN(server) && Math.abs(server - now.getTime()) > SKEW_MS) {
      await appState.overwrite(ref, saved.updatedAt);
    }
  } catch {
    // Another tab wrote first, or the write failed: the next visit uses what is stored.
  }
  return since;
}

/** Milliseconds since epoch before which details are not new this visit; null labels nothing. */
export function useNewSince(legacyId: string): number | null {
  const [visit, setVisit] = useState<{ legacyId: string; since: number | null } | null>(null);
  // Runs once per legacy even when React remounts effects: a second read would
  // see the time just written and label nothing.
  const started = useRef<string | null>(null);

  useEffect(() => {
    if (started.current === legacyId) return;
    started.current = legacyId;
    void openVisit(legacyId).then((since) => setVisit({ legacyId, since }));
  }, [legacyId]);

  return visit?.legacyId === legacyId ? visit.since : null;
}
