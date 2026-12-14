import { useCallback, useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useLocation, useNavigate } from 'react-router-dom';
import { ArrowLeft, Loader2, Sparkles } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { StoryEditor } from '@/features/editor';
import { useStory, useCreateStory, useUpdateStory } from '@/features/story/hooks/useStories';
import { SEOHead } from '@/components/seo';
import { useRespondToQuestion } from '@/features/questions';
import {
  audienceFromConflict,
  audienceKeys,
  AttachmentStrip,
  AudiencePanel,
  invalidateAudience,
  useAddPhotos,
  useSeededPhotos,
  useStoryAttachments,
  useStoryAudience,
} from '@/features/attachments';
import { SourcesLayout } from '@/features/capture/components/SourcesLayout';
import { TranscribeAgain } from '@/features/capture/components/TranscribeAgain';
import { sourcePages } from '@/features/capture/sourcePages';
import type { WorldStoryAudience } from '@/sdk/world';
import { ApiError } from '@/lib/api/client';
import type { TellerChoice, UpdateStoryInput } from '@/features/story/api/stories';
import { usePeople } from '@/features/story/hooks/usePeople';
import TellerControl from './TellerControl';

type Visibility = 'public' | 'private' | 'personal';

const VISIBILITY_OPTIONS: { value: Visibility; label: string }[] = [
  { value: 'private', label: 'Members Only' },
  { value: 'public', label: 'Public' },
  { value: 'personal', label: 'Personal' },
];

const AUTOSAVE_DELAY_MS = 1200;

interface StoryEditPageProps {
  legacyId: string;
  storyId?: string;
}

interface EditPageLocationState {
  seedQuote?: string;
  /**
   * The question the quote came from, when opened from a question card.
   * The answer is recorded once, when the draft is created on first input.
   */
  questionId?: string;
  /**
   * Raw response body to seed the new story's content with, verbatim (no
   * `> ` blockquote wrap, unlike `seedQuote`). Set when navigating here via
   * a response's "make it a story" offer (see openspec/changes/response-to-story).
   */
  seedBody?: string;
  /** The response this story is being converted from, when seeded via `seedBody`. */
  sourceResponseId?: string;
  /**
   * Gallery photos to show among the story's photos, as "Not attached yet".
   * Set by a photo question. They are attached as illustrations when the draft
   * is created on first input, and never before.
   */
  attachMediaIds?: string[];
}

type SaveState = 'idle' | 'saving' | 'saved' | 'error';

/** The reason the server gave for refusing a request (`detail` as text or `{message}`). */
function refusalMessage(err: unknown): string | null {
  if (!(err instanceof ApiError)) return null;
  const data = err.data;
  if (typeof data !== 'object' || data === null || !('detail' in data)) return null;
  const detail = (data as { detail: unknown }).detail;
  if (typeof detail === 'string') return detail;
  if (typeof detail === 'object' && detail !== null && 'message' in detail) {
    const message = (detail as { message: unknown }).message;
    if (typeof message === 'string') return message;
  }
  return null;
}

export default function StoryEditPage({ legacyId, storyId }: StoryEditPageProps) {
  const navigate = useNavigate();
  const location = useLocation();
  const editLocationState = location.state as EditPageLocationState | null;
  const seedQuote = editLocationState?.seedQuote;
  const questionId = editLocationState?.questionId;
  const seedBody = editLocationState?.seedBody;
  const sourceResponseId = editLocationState?.sourceResponseId;
  // A response-conversion seed always wins over a story-prompt seed if both
  // are somehow present (shouldn't normally happen — different entry points).
  const seedContent = seedBody ?? (seedQuote ? `> ${seedQuote}\n\n` : '');
  const attachMediaIds = editLocationState?.attachMediaIds;
  const isSeededFromResponse = !!(seedBody || sourceResponseId);

  const isNew = !storyId;
  const { data: existingStory, isLoading: storyLoading } = useStory(storyId);
  const createStory = useCreateStory();
  const updateStory = useUpdateStory();
  const queryClient = useQueryClient();
  const { mutateAsync: recordQuestionResponse } = useRespondToQuestion(legacyId);
  const seeded = useSeededPhotos(legacyId, isNew ? attachMediaIds : undefined);
  const seededRef = useRef(seeded);
  seededRef.current = seeded;

  const [title, setTitle] = useState('');
  const [content, setContent] = useState(() => seedContent);
  const [visibility, setVisibility] = useState<Visibility>('private');
  const [saveState, setSaveState] = useState<SaveState>('idle');

  // Who told the story. `pendingTellerRef` is the author's choice not yet saved:
  // undefined leaves the teller unchanged, null clears it. `tellerName` is what
  // the control shows; `savedTellerNameRef` is what the server holds, to go back
  // to when a choice is refused.
  const pendingTellerRef = useRef<TellerChoice | null | undefined>(undefined);
  const savedTellerNameRef = useRef<string | null>(null);
  const [tellerName, setTellerName] = useState<string | null>(null);
  const [tellerError, setTellerError] = useState<string | null>(null);
  const peopleQuery = usePeople(legacyId);

  // Tracks the effective story id across the create-on-first-input transition,
  // before the route navigation to /edit remounts this component with it.
  const effectiveIdRef = useRef<string | undefined>(storyId);
  const hasCreatedRef = useRef(!isNew);
  const creatingRef = useRef(false);
  // The in-flight (or finished) create, so a photo added while the first
  // keystroke is still creating the draft joins it instead of making a second.
  const createPromiseRef = useRef<Promise<string | undefined> | null>(null);
  // Set when photos are being added to a new story: the route change that
  // follows creation waits until the photos settle, because the page remounts
  // on it and would lose their progress and any failure line.
  const holdNavigationRef = useRef(false);
  const [createdId, setCreatedId] = useState<string | undefined>(undefined);
  const questionRecordedRef = useRef(false);
  const saveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const isSavingRef = useRef(false);
  const pendingSaveRef = useRef(false);
  const tellerNameRef = useRef<string | null>(null);
  tellerNameRef.current = tellerName;
  const fieldsRef = useRef({ title, content, visibility });
  fieldsRef.current = { title, content, visibility };

  // Sharing a captured story: the preview the author is looking at gives the
  // version to confirm. `savedVisibilityRef` is the visibility the server holds,
  // so only a real change is sent with a confirmation.
  const savedVisibilityRef = useRef<Visibility>('private');
  const capturedRef = useRef(false);
  const previewRef = useRef<{ visibility: Visibility; version: string } | null>(null);
  const confirmOverrideRef = useRef<string | null>(null);
  const awaitingPreviewRef = useRef(false);
  const conflictRef = useRef<WorldStoryAudience | null>(null);
  const [conflict, setConflict] = useState<WorldStoryAudience | null>(null);
  const [captured, setCaptured] = useState(false);
  const runAutosaveRef = useRef<() => Promise<void>>(() => Promise.resolve());

  // Populate fields from the loaded story, but never once the user has
  // started editing — otherwise a slow initial fetch racing the user's
  // first keystrokes (or a background refetch after autosave invalidates
  // the query) would silently clobber locally-typed content with stale
  // server data.
  const hasEditedRef = useRef(false);
  useEffect(() => {
    if (existingStory && existingStory.id === storyId && !hasEditedRef.current) {
      setTitle(existingStory.title);
      setContent(existingStory.content);
      setVisibility(existingStory.visibility);
      savedVisibilityRef.current = existingStory.visibility;
      savedTellerNameRef.current = existingStory.teller?.name ?? null;
      setTellerName(existingStory.teller?.name ?? null);
    }
  }, [existingStory, storyId]);

  // Synchronize component state and refs when storyId changes (e.g. when navigating between different edit routes)
  useEffect(() => {
    // Only reset if the storyId physically changed from what we have in effectiveIdRef.current.
    // This allows us to transition seamlessly from '/new' (storyId=undefined) to the newly created UUID
    // edit route after the first keystroke causes runCreate to update effectiveIdRef.current.
    if (storyId !== effectiveIdRef.current) {
      if (saveTimerRef.current) {
        clearTimeout(saveTimerRef.current);
        saveTimerRef.current = null;
      }

      effectiveIdRef.current = storyId;
      hasCreatedRef.current = !isNew;
      creatingRef.current = false;
      hasEditedRef.current = false;
      isSavingRef.current = false;
      pendingSaveRef.current = false;

      // Reset states. If the newly loaded story's query cache data is already available
      // and matches the new storyId, we can sync immediately; otherwise reset to empty
      // and let the existingStory-synchronizing effect handle hydration when data arrives.
      if (existingStory && existingStory.id === storyId && !isNew) {
        setTitle(existingStory.title);
        setContent(existingStory.content);
        setVisibility(existingStory.visibility);
        savedVisibilityRef.current = existingStory.visibility;
        savedTellerNameRef.current = existingStory.teller?.name ?? null;
        setTellerName(existingStory.teller?.name ?? null);
      } else {
        setTitle('');
        setContent(seedContent);
        setVisibility('private');
        savedVisibilityRef.current = 'private';
        savedTellerNameRef.current = null;
        setTellerName(null);
      }
      pendingTellerRef.current = undefined;
      setTellerError(null);
      conflictRef.current = null;
      setConflict(null);
      setCaptured(false);
      capturedRef.current = false;
      previewRef.current = null;
      setSaveState('idle');
    }
  }, [storyId, isNew, seedContent, existingStory]);

  // Best-effort signal that the editing session is over, so the server can
  // mint a version for it without waiting on the idle timeout. Gated on
  // `hasEditedRef` (nothing to close if it never flipped true) and on a
  // story existing to close a session for (not the pre-first-keystroke
  // /new route). Note `hasEditedRef` can also flip true from programmatic
  // editor hydration, not just a real keystroke — a pre-existing condition
  // of that ref, unrelated to this signal. Safe to lose — the server has
  // its own idle-based fallback — so this never surfaces an error to the
  // author.
  const closeEditSession = useCallback(() => {
    if (!hasEditedRef.current || !effectiveIdRef.current) return;
    try {
      fetch(`/api/stories/${effectiveIdRef.current}/edit-session/close`, {
        method: 'POST',
        credentials: 'include',
        keepalive: true,
      }).catch(() => {
        // Best-effort; the server's idle-based fallback covers a lost signal.
      });
    } catch {
      // Swallow synchronous throws too (e.g. sandboxed test environments).
    }
  }, []);

  useEffect(() => {
    return () => {
      if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
      // Covers in-SPA navigation away from the edit page (back button,
      // opening Evolve, routing elsewhere) where the component unmounts.
      closeEditSession();
    };
  }, [closeEditSession]);

  // Covers a real tab close or browser-level navigation, which React's
  // unmount cleanup above does not catch. `pagehide` is preferred over
  // `beforeunload`: it doesn't defeat the back-forward cache and is the
  // modern equivalent, still firing on tab close / hard navigation.
  useEffect(() => {
    const handlePageHide = (event: PageTransitionEvent) => {
      // `persisted` means the page is going into the back-forward cache,
      // not actually closing — the author is likely to resume this exact
      // session via Back/Forward, so don't mint a version prematurely.
      if (event.persisted) return;
      closeEditSession();
    };
    window.addEventListener('pagehide', handlePageHide);
    return () => {
      window.removeEventListener('pagehide', handlePageHide);
    };
  }, [closeEditSession]);

  const runAutosave = useCallback(async () => {
    const id = effectiveIdRef.current;
    if (!id) return;
    if (isSavingRef.current) {
      // A save is already in flight. Don't fire an overlapping request —
      // saves are slow enough (see backend issue on update_story latency)
      // that two in-flight PUTs can resolve out of order and let an
      // older snapshot silently overwrite newer content. Queue instead:
      // the in-flight save's `finally` below will pick up the latest
      // fields once it completes.
      pendingSaveRef.current = true;
      return;
    }

    // What goes up. A visibility change to a captured story carries the version
    // of the audience the author was shown; with none yet, wait for the preview
    // rather than save without it. While a conflict waits for an answer, the
    // visibility change is held back and only the words are saved.
    const data: UpdateStoryInput = { ...fieldsRef.current };
    const visibilityChanged = data.visibility !== savedVisibilityRef.current;
    const confirmation = confirmOverrideRef.current;
    let sendsVisibility = true;
    if (visibilityChanged && conflictRef.current) {
      delete data.visibility;
      sendsVisibility = false;
    } else if (visibilityChanged && capturedRef.current) {
      const preview = previewRef.current;
      const version =
        confirmation ?? (preview && preview.visibility === data.visibility ? preview.version : null);
      if (!version) {
        awaitingPreviewRef.current = true;
        return;
      }
      data.confirmed_audience = version;
    }
    confirmOverrideRef.current = null;
    // The teller goes up only when the author changed it; omitted means unchanged.
    const sentTeller = pendingTellerRef.current;
    if (sentTeller !== undefined) data.teller = sentTeller;

    isSavingRef.current = true;
    setSaveState('saving');
    try {
      await updateStory.mutateAsync({ storyId: id, data });
      if (sendsVisibility) savedVisibilityRef.current = fieldsRef.current.visibility;
      if (sentTeller !== undefined && pendingTellerRef.current === sentTeller) {
        pendingTellerRef.current = undefined;
        savedTellerNameRef.current = tellerNameRef.current;
      }
      setSaveState('saved');
      void invalidateAudience(queryClient, legacyId, id);
    } catch (err) {
      const refreshed = audienceFromConflict(err);
      if (refreshed) {
        // The audience moved since the author looked. Nothing was saved: show
        // the refreshed list and ask again.
        conflictRef.current = refreshed;
        setConflict(refreshed);
        queryClient.setQueryData(audienceKeys.preview(legacyId, id, { visibility: refreshed.visibility }), refreshed);
        setSaveState('idle');
      } else if (sentTeller !== undefined && err instanceof ApiError && err.status === 422) {
        // The server refused who was named (a member who removed their name, a
        // person the author cannot see...). Say why, go back to the saved teller
        // and save the words again without it.
        setTellerError(refusalMessage(err) ?? 'That person cannot be named as the teller.');
        if (pendingTellerRef.current === sentTeller) {
          pendingTellerRef.current = undefined;
          tellerNameRef.current = savedTellerNameRef.current;
          setTellerName(savedTellerNameRef.current);
        }
        pendingSaveRef.current = true;
        setSaveState('idle');
      } else {
        console.error('Failed to autosave story:', err);
        setSaveState('error');
      }
    } finally {
      isSavingRef.current = false;
      if (pendingSaveRef.current) {
        pendingSaveRef.current = false;
        void runAutosave();
      }
    }
  }, [updateStory, queryClient, legacyId]);
  runAutosaveRef.current = runAutosave;

  const scheduleAutosave = useCallback(() => {
    if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    saveTimerRef.current = setTimeout(() => {
      void runAutosave();
    }, AUTOSAVE_DELAY_MS);
  }, [runAutosave]);

  const runCreate = useCallback((): Promise<string | undefined> => {
    if (creatingRef.current) return createPromiseRef.current ?? Promise.resolve(undefined);
    creatingRef.current = true;
    setSaveState('saving');
    const snapshot = { ...fieldsRef.current };
    const trimmedTitle = snapshot.title.trim();
    // A teller chosen before the first input rides along on the create.
    const snapshotTeller = pendingTellerRef.current;
    // Photos shown before the draft existed are attached to it below, and the
    // route change waits for them for the same reason it waits for uploads.
    if (seededRef.current.hasPending()) holdNavigationRef.current = true;
    const run = async (): Promise<string | undefined> => {
      try {
        const newStory = await createStory.mutateAsync({
          title: trimmedTitle || undefined,
          content: snapshot.content,
          visibility: snapshot.visibility,
          status: 'draft',
          legacies: [{ legacy_id: legacyId, role: 'primary', position: 0 }],
          source_response_id: sourceResponseId,
          ...(snapshotTeller ? { teller: snapshotTeller } : {}),
        });
        hasCreatedRef.current = true;
        savedVisibilityRef.current = snapshot.visibility;
        if (pendingTellerRef.current === snapshotTeller) {
          pendingTellerRef.current = undefined;
          savedTellerNameRef.current = snapshotTeller ? tellerNameRef.current : null;
        }
        effectiveIdRef.current = newStory.id;
        setCreatedId(newStory.id);
        setSaveState('saved');

        // Photos shown before the first input go on the draft now. A failure
        // leaves the draft and its text as they are and shows a retry line.
        await seededRef.current.attachAll(newStory.id);

        // The one write a question card causes, and only now that the member
        // has typed. Not repeated by later autosaves or a retried create, and
        // a failure here never gets in the way of writing.
        if (questionId && !questionRecordedRef.current) {
          questionRecordedRef.current = true;
          recordQuestionResponse({ questionId, response: 'answered', storyId: newStory.id }).catch(
            (err: unknown) => console.warn('Could not record the answered question:', err),
          );
        }
        if (!holdNavigationRef.current) {
          navigate(`/legacy/${legacyId}/story/${newStory.id}/edit`, { replace: true });
        }

        const current = fieldsRef.current;
        if (
          current.title !== snapshot.title ||
          current.content !== snapshot.content ||
          current.visibility !== snapshot.visibility ||
          pendingTellerRef.current !== undefined
        ) {
          setSaveState('saving');
          void runAutosave();
        }
        return newStory.id;
      } catch (err) {
        creatingRef.current = false;
        createPromiseRef.current = null;
        if (snapshotTeller && err instanceof ApiError && err.status === 422) {
          // The named teller was refused: say why, drop the choice, and let the
          // next input create the draft without it.
          setTellerError(refusalMessage(err) ?? 'That person cannot be named as the teller.');
          if (pendingTellerRef.current === snapshotTeller) {
            pendingTellerRef.current = undefined;
            tellerNameRef.current = null;
            setTellerName(null);
          }
          setSaveState('idle');
          return undefined;
        }
        console.error('Failed to create story:', err);
        setSaveState('error');
        return undefined;
      }
    };
    const promise = run();
    createPromiseRef.current = promise;
    return promise;
  }, [createStory, legacyId, navigate, questionId, recordQuestionResponse, runAutosave, sourceResponseId]);

  // Adding a photo is a story's first input, so it creates the draft the same
  // way typing does (and shares that create if typing already started it).
  const ensureStory = useCallback(async (): Promise<string> => {
    if (effectiveIdRef.current) return effectiveIdRef.current;
    holdNavigationRef.current = true;
    const id = await runCreate();
    if (!id) {
      holdNavigationRef.current = false;
      throw new Error('The story could not be created');
    }
    return id;
  }, [runCreate]);

  const handleChange = useCallback(
    (next: Partial<{ title: string; content: string; visibility: Visibility }>) => {
      hasEditedRef.current = true;
      if (next.title !== undefined) setTitle(next.title);
      if (next.content !== undefined) setContent(next.content);
      if (next.visibility !== undefined) {
        setVisibility(next.visibility);
        // A new choice is a new question: the old conflict and confirmation go.
        if (next.visibility !== fieldsRef.current.visibility) {
          conflictRef.current = null;
          setConflict(null);
          confirmOverrideRef.current = null;
        }
      }
      fieldsRef.current = { ...fieldsRef.current, ...next };

      if (!hasCreatedRef.current) {
        void runCreate();
        return;
      }

      scheduleAutosave();
    },
    [runCreate, scheduleAutosave],
  );

  const handleTellerChoose = useCallback(
    (choice: TellerChoice | null, name: string | null) => {
      setTellerError(null);
      // Choosing "Told by you" on a story with no teller changes nothing.
      if (choice === null && savedTellerNameRef.current === null && pendingTellerRef.current === undefined) {
        return;
      }
      hasEditedRef.current = true;
      pendingTellerRef.current = choice;
      tellerNameRef.current = name;
      setTellerName(name);
      // The first input creates the draft, with this choice on it. Choosing is
      // not itself first input, so a story not yet created waits for one.
      if (hasCreatedRef.current) scheduleAutosave();
    },
    [scheduleAutosave],
  );

  const handleRetry = useCallback(() => {
    if (!hasCreatedRef.current) {
      creatingRef.current = false;
      void runCreate();
    } else {
      if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
      void runAutosave();
    }
  }, [runCreate, runAutosave]);

  const activeStoryId = storyId ?? createdId;
  const audienceQuery = useStoryAudience(legacyId, activeStoryId, { visibility });
  const audience = audienceQuery.data;
  // Source pages (a story made from a capture) show beside the text. The query
  // is the same one the photo strip reads, so it costs no extra request.
  const sources = sourcePages(useStoryAttachments(legacyId, activeStoryId).data?.attachments);
  const recordingSource = sources.find((source) => source.media.content_type.startsWith('audio/'));
  useEffect(() => {
    if (!audience) return;
    setCaptured(audience.captured);
    capturedRef.current = audience.captured;
    previewRef.current = { visibility: audience.visibility, version: audience.audience_version };
    if (awaitingPreviewRef.current && audience.visibility === fieldsRef.current.visibility) {
      awaitingPreviewRef.current = false;
      void runAutosaveRef.current();
    }
  }, [audience]);

  // The author has looked at the refreshed audience and chosen to go ahead.
  const handleConfirmAudience = useCallback(() => {
    const refreshed = conflictRef.current;
    if (!refreshed) return;
    confirmOverrideRef.current = refreshed.audience_version;
    conflictRef.current = null;
    setConflict(null);
    void runAutosaveRef.current();
  }, []);

  const uploads = useAddPhotos(legacyId, activeStoryId ?? ensureStory);

  // Photos were added before the route had a story id: go to the real edit
  // route once none are still going up or waiting on a retry.
  const photosSettled =
    !seeded.unsettled &&
    !uploads.items.some((item) => item.status === 'uploading' || item.status === 'failed');
  useEffect(() => {
    if (!isNew || !createdId || !holdNavigationRef.current || !photosSettled) return;
    holdNavigationRef.current = false;
    navigate(`/legacy/${legacyId}/story/${createdId}/edit`, { replace: true });
  }, [isNew, createdId, photosSettled, legacyId, navigate]);

  const handleBack = () => {
    if (effectiveIdRef.current) {
      navigate(`/legacy/${legacyId}/story/${effectiveIdRef.current}`);
    } else {
      navigate(`/legacy/${legacyId}`);
    }
  };

  const handleOpenEvolve = () => {
    if (!effectiveIdRef.current) return;
    navigate(`/legacy/${legacyId}/story/${effectiveIdRef.current}/evolve`);
  };

  if (!isNew && storyLoading) {
    return (
      <div className="min-h-screen bg-theme-background flex items-center justify-center">
        <Loader2 className="size-8 animate-spin text-theme-primary" />
      </div>
    );
  }

  const statusText =
    saveState === 'saving' ? 'Saving…'
      : saveState === 'saved' ? 'Saved'
        : saveState === 'error' ? "Couldn't save"
          : '';

  // Story creation is lazy (first edit triggers runCreate), so a seeded
  // draft that hasn't been touched yet isn't persisted anywhere. Surface
  // that so the author knows to make a modification before navigating away.
  const showNotSavedYetBadge = isSeededFromResponse && isNew && !hasCreatedRef.current;

  return (
    <div className="min-h-screen bg-theme-background transition-colors duration-300">
      <SEOHead title={title || 'Write a story'} description="Write a story" noIndex={true} />

      <div className="border-b bg-white">
        <div className="max-w-3xl mx-auto px-4 sm:px-6 py-2 flex items-center justify-between gap-4">
          <Button variant="ghost" size="sm" className="gap-2" onClick={handleBack}>
            <ArrowLeft className="size-4" />
            Back
          </Button>
          <div className="flex items-center gap-3 shrink-0">
            {showNotSavedYetBadge && (
              <span
                className="text-xs text-neutral-400 border border-neutral-200 rounded-full px-2 py-0.5"
                title="Make an edit to save this as a new story."
                data-testid="not-saved-yet-indicator"
              >
                Not saved yet
              </span>
            )}
            <span
              className={`text-xs ${saveState === 'error' ? 'text-destructive' : 'text-neutral-400'}`}
              role="status"
            >
              {statusText}
            </span>
            {saveState === 'error' && (
              <Button variant="ghost" size="sm" onClick={handleRetry}>
                Retry
              </Button>
            )}
            {effectiveIdRef.current && (
              <Button variant="ghost" size="sm" className="gap-2 text-neutral-500" onClick={handleOpenEvolve}>
                <Sparkles className="size-4" />
                AI workspace
              </Button>
            )}
          </div>
        </div>
      </div>

      <main
        className={`${sources.length > 0 ? 'max-w-6xl' : 'max-w-3xl'} mx-auto px-4 sm:px-6 py-10 space-y-6`}
      >
        <Input
          value={title}
          onChange={(e) => handleChange({ title: e.target.value })}
          placeholder="Give your story a title (optional)"
          className="h-auto border-none px-0 font-serif text-3xl font-semibold shadow-none focus-visible:ring-0 bg-transparent"
          aria-label="Story title"
        />

        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm text-neutral-500">Visibility:</span>
            <div className="flex flex-wrap gap-1.5">
              {VISIBILITY_OPTIONS.map((opt) => {
                const blocked = opt.value === 'public' && captured;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    disabled={blocked}
                    aria-describedby={blocked ? 'public-blocked-note' : undefined}
                    onClick={() => handleChange({ visibility: opt.value })}
                    className={`inline-flex min-h-11 min-w-11 items-center justify-center text-xs rounded-full px-4 py-1 border transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
                      visibility === opt.value
                        ? 'bg-theme-primary text-white border-theme-primary'
                        : 'border-neutral-200 text-neutral-600 hover:bg-neutral-50'
                    }`}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
          </div>
          {captured && (
            <p id="public-blocked-note" className="text-sm text-neutral-500">
              A story made from a photo or file can be shared with a legacy, but not made public.
            </p>
          )}
        </div>

        <TellerControl
          legacyId={legacyId}
          people={peopleQuery.data ?? []}
          loading={peopleQuery.isLoading}
          currentName={tellerName}
          onChoose={handleTellerChoose}
          error={tellerError}
        />

        <SourcesLayout
          legacyId={legacyId}
          sources={sources}
          emptyAction={
            recordingSource && storyId ? (
              <TranscribeAgain
                legacyId={legacyId}
                storyId={storyId}
                mediaId={recordingSource.media.id}
              />
            ) : undefined
          }
        >
          <StoryEditor
            content={content}
            onChange={(markdown) => handleChange({ content: markdown })}
            legacyId={legacyId}
            placeholder="Start writing your story here..."
          />
        </SourcesLayout>

        <AttachmentStrip legacyId={legacyId} storyId={activeStoryId} uploads={uploads} seeded={seeded} />

        {activeStoryId && (
          <AudiencePanel
            audience={audience}
            isLoading={audienceQuery.isLoading}
            isError={audienceQuery.isError}
            visibility={visibility}
            conflict={conflict}
            onConfirm={handleConfirmAudience}
          />
        )}
      </main>
    </div>
  );
}
