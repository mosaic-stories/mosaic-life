import { useState, useCallback, useMemo, useEffect } from 'react';
import { useParams, useNavigate, useSearchParams } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { TooltipProvider } from '@/components/ui/tooltip';
import {
  ResizablePanelGroup,
  ResizablePanel,
  ResizableHandle,
} from '@/components/ui/resizable';
import { useStory, storyKeys, useUpdateStory } from '@/features/story/hooks/useStories';
import { useIsMobile } from '@/components/ui/use-mobile';
import {
  evolutionKeys,
  useActiveEvolution,
  useSaveManualDraft,
} from '@/lib/hooks/useEvolution';
import { discardActiveEvolution, acceptEvolution } from '@/lib/api/evolution';
import { WorkspaceHeader } from './components/WorkspaceHeader';
import { EditorPanel } from './components/EditorPanel';
import { ToolStrip } from './components/ToolStrip';
import { ToolPanel } from './components/ToolPanel';
import { MobileToolSheet } from './components/MobileToolSheet';
import { MobileBottomBar } from './components/MobileBottomBar';
import { useAIRewrite } from './hooks/useAIRewrite';
import { useEnsureEvolveSession } from './hooks/useEnsureEvolveSession';
import { storyContextKeys } from './hooks/useStoryContext';
import type { StoryContextResponse } from './api/storyContext';
import { type ToolId, useEvolveWorkspaceStore } from './store/useEvolveWorkspaceStore';
import { useAIChatStore } from '@/features/ai-chat/store/aiChatStore';

/** Reset both workspace stores (no React hook needed). */
function resetAllStores() {
  useEvolveWorkspaceStore.getState().reset();
  useAIChatStore.getState().reset();
}

interface EvolveWorkspaceProps {
  storyId?: string;
  legacyId?: string;
}

export default function EvolveWorkspace({ storyId: propStoryId, legacyId: propLegacyId }: EvolveWorkspaceProps) {
  const params = useParams<{ storyId: string; legacyId: string }>();
  const [searchParams] = useSearchParams();
  const evolveConversationId = searchParams.get('conversation_id');
  const storyId = propStoryId ?? params.storyId ?? '';
  const legacyId = propLegacyId ?? params.legacyId ?? '';

  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const isMobile = useIsMobile();
  const [mobileSheetOpen, setMobileSheetOpen] = useState(false);
  const [content, setContent] = useState('');
  const [isDirty, setIsDirty] = useState(false);
  const [isDiscarding, setIsDiscarding] = useState(false);
  const [isFinishing, setIsFinishing] = useState(false);
  const [title, setTitle] = useState('Untitled');

  const { data: story, isLoading } = useStory(storyId);
  const updateStory = useUpdateStory();
  const { data: activeEvolution } = useActiveEvolution(storyId);
  const saveDraft = useSaveManualDraft(storyId);
  const { triggerRewrite, abort: abortRewrite } = useAIRewrite(storyId);
  const ensureSession = useEnsureEvolveSession(storyId, legacyId);

  const hasDraft = !!activeEvolution?.draft_version_id;
  const sessionId = activeEvolution?.id;

  const writingStyle = useEvolveWorkspaceStore((s) => s.writingStyle);
  const lengthPreference = useEvolveWorkspaceStore((s) => s.lengthPreference);
  const pinnedContextIds = useEvolveWorkspaceStore((s) => s.pinnedContextIds);
  const setActiveTool = useEvolveWorkspaceStore((s) => s.setActiveTool);
  const activePersonaId = useEvolveWorkspaceStore((s) => s.activePersonaId);
  const conversationIds = useEvolveWorkspaceStore((s) => s.conversationIds);
  const setConversationForPersona = useEvolveWorkspaceStore((s) => s.setConversationForPersona);

  const setSeedMode = useEvolveWorkspaceStore((s) => s.setSeedMode);

  const conversationId = conversationIds[activePersonaId] ?? null;

  // Detect evolved conversations and set seed mode
  useEffect(() => {
    if (story?.source_conversation_id && evolveConversationId) {
      setSeedMode('evolve_summary');
    } else {
      setSeedMode('default');
    }
  }, [story?.source_conversation_id, evolveConversationId, setSeedMode]);

  // If a conversation_id was passed via the URL (from a deliberate "Discuss"
  // action elsewhere), wire it up directly — this reads an existing
  // conversation, it never creates one.
  useEffect(() => {
    if (evolveConversationId && !conversationIds[activePersonaId]) {
      setConversationForPersona(activePersonaId, evolveConversationId);
    }
  }, [evolveConversationId, activePersonaId, conversationIds, setConversationForPersona]);

  // Opening Evolve never creates a session (it's lazy), but when one already
  // exists (page refresh, returning to the story) hydrate the persona's
  // conversation from it so the chat shows the existing history on load,
  // instead of looking empty until the first send resolves the conversation.
  // Reads only — never creates anything.
  useEffect(() => {
    if (
      activeEvolution &&
      activeEvolution.persona_id === activePersonaId &&
      !conversationIds[activePersonaId]
    ) {
      setConversationForPersona(activePersonaId, activeEvolution.conversation_id);
    }
  }, [activeEvolution, activePersonaId, conversationIds, setConversationForPersona]);

  // Reset stores on unmount so navigation away starts clean.
  useEffect(() => {
    return () => {
      resetAllStores();
    };
  }, []);

  // Initialize content from story data
  useEffect(() => {
    if (story?.content && !isDirty) {
      setContent(story.content);
    }
  }, [story?.content, isDirty]);

  useEffect(() => {
    if (story?.title) {
      setTitle(story.title);
    }
  }, [story?.title]);

  const handleContentChange = useCallback((markdown: string) => {
    setContent(markdown);
    setIsDirty(true);
  }, []);

  const handleSaveDraft = useCallback(async () => {
    if (!story) return;
    if (!sessionId) {
      await ensureSession('manual_save');
    }
    await saveDraft.mutateAsync({
      title,
      content,
    });
    setIsDirty(false);
  }, [story, sessionId, ensureSession, title, content, saveDraft]);

  const handleFinish = useCallback(async (visibility?: 'public' | 'private' | 'personal') => {
    if (!story) return;
    setIsFinishing(true);
    try {
      let activeSessionId = sessionId;
      if (!activeSessionId) {
        const ensured = await ensureSession('manual_save');
        activeSessionId = ensured.session.id;
      }
      // Auto-save draft if there are unsaved changes
      if (isDirty) {
        await saveDraft.mutateAsync({
          title,
          content,
        });
        setIsDirty(false);
      }
      // Accept the session (promotes draft to active, completes session)
      await acceptEvolution(storyId, activeSessionId, { visibility });
      // Clear caches
      queryClient.removeQueries({ queryKey: evolutionKeys.all });
      await queryClient.invalidateQueries({ queryKey: storyKeys.detail(storyId) });
      resetAllStores();
      navigate(`/legacy/${legacyId}/story/${storyId}`);
    } catch (err) {
      console.error('Failed to finish evolution session:', err);
    } finally {
      setIsFinishing(false);
    }
  }, [sessionId, story, ensureSession, isDirty, title, content, storyId, legacyId, saveDraft, queryClient, navigate]);

  const handleUpdateTitle = useCallback(
    async (nextTitle: string) => {
      const trimmedTitle = nextTitle.trim();
      if (!trimmedTitle || !storyId) return;

      const previousTitle = title;
      setTitle(trimmedTitle);
      try {
        await updateStory.mutateAsync({
          storyId,
          data: { title: trimmedTitle },
        });
      } catch (err) {
        setTitle(previousTitle);
        throw err;
      }
    },
    [storyId, title, updateStory],
  );

  const handleRewrite = useCallback(async () => {
    const { conversationId: ensuredConversationId } = await ensureSession('rewrite');

    // Gather pinned facts from context panel
    const context = queryClient.getQueryData<StoryContextResponse | null>(
      storyContextKeys.detail(storyId),
    );
    const pinnedFacts = context?.facts
      ?.filter((f) => f.status === 'pinned')
      .map(({ category, content: factContent, detail }) => ({ category, content: factContent, detail }));

    triggerRewrite(content, {
      conversation_id: ensuredConversationId,
      pinned_context_ids: pinnedContextIds,
      writing_style: writingStyle,
      length_preference: lengthPreference,
      context_summary: context?.summary ?? undefined,
      pinned_facts: pinnedFacts,
    });
  }, [content, ensureSession, pinnedContextIds, writingStyle, lengthPreference, triggerRewrite, queryClient, storyId]);

  const handleAcceptRewrite = useCallback(
    (rewrittenContent: string) => {
      setContent(rewrittenContent);
      setIsDirty(true);
    },
    [],
  );

  const handleRestore = useCallback(
    (restoredContent: string) => {
      setContent(restoredContent);
      setIsDirty(true);
    },
    [],
  );

  const handleDiscard = useCallback(async () => {
    setIsDiscarding(true);
    Object.values(useEvolveWorkspaceStore.getState().chatActivation)
      .forEach(({ controller }) => controller.abort());
    useEvolveWorkspaceStore.setState({ chatActivation: {} });

    // Abort any in-flight AI rewrite and clear its Zustand state immediately
    // so the EditorPanel stops showing the rewrite preview.
    abortRewrite();

    let result: Awaited<ReturnType<typeof discardActiveEvolution>> = null;

    try {
      result = await discardActiveEvolution(storyId);
    } catch (err) {
      console.error('Failed to discard active evolution session:', err);
    } finally {
      // Clear TanStack Query caches so the story page doesn't show stale data.
      queryClient.setQueryData(evolutionKeys.active(storyId), null);
      queryClient.removeQueries({ queryKey: evolutionKeys.active(storyId) });
      await queryClient.invalidateQueries({ queryKey: storyKeys.detail(storyId) });

      // Reset the entire workspace store (tool selections, pinned context,
      // style prefs, etc.) so a future visit starts clean.
      resetAllStores();

      setIsDiscarding(false);

      // If the story was deleted (draft stories are deleted on discard),
      // navigate back to the legacy page; otherwise to the story page.
      if (result?.story_deleted) {
        navigate(`/legacy/${legacyId}`);
      } else {
        navigate(`/legacy/${legacyId}/story/${storyId}`);
      }
    }
  }, [queryClient, storyId, legacyId, navigate, abortRewrite]);

  const wordCount = useMemo(
    () => content.split(/\s+/).filter(Boolean).length,
    [content],
  );

  const handleMobileToolSelect = useCallback(
    (toolId: string) => {
      setActiveTool(toolId as ToolId);
      setMobileSheetOpen(true);
    },
    [setActiveTool],
  );

  if (isLoading) {
    return (
      <div className="h-[calc(100dvh-3.5rem)] flex items-center justify-center">
        <span className="text-neutral-400">Loading workspace...</span>
      </div>
    );
  }

  return (
    <TooltipProvider>
      <div className="h-[calc(100dvh-3.5rem)] flex flex-col overflow-hidden bg-theme-background">
        <WorkspaceHeader
          legacyId={legacyId}
          storyId={storyId}
          title={title}
          currentVisibility={story?.visibility}
          isSaving={saveDraft.isPending}
          isDirty={isDirty}
          isDiscarding={isDiscarding}
          isFinishing={isFinishing}
          isUpdatingTitle={updateStory.isPending}
          hasDraft={hasDraft}
          isDraftStory={story?.status === 'draft'}
          onSaveDraft={handleSaveDraft}
          onFinish={handleFinish}
          onDiscard={handleDiscard}
          onUpdateTitle={handleUpdateTitle}
        />

        {isMobile ? (
          /* Mobile layout: full editor + bottom bar + sheet */
          <>
            <div className="flex-1 overflow-y-auto">
              <EditorPanel
                content={content}
                onChange={handleContentChange}
                legacyId={legacyId}
                onAcceptRewrite={handleAcceptRewrite}
                onRegenerate={handleRewrite}
                onRestore={handleRestore}
              />
            </div>
            <MobileBottomBar
              wordCount={wordCount}
              onToolSelect={handleMobileToolSelect}
            />
            <MobileToolSheet
              open={mobileSheetOpen}
              onOpenChange={setMobileSheetOpen}
              legacyId={legacyId}
              storyId={storyId}
              conversationId={conversationId}
              currentContent={content}
              onRewrite={handleRewrite}
              onCancelRewrite={abortRewrite}
            />
          </>
        ) : (
          /* Desktop layout: resizable panels */
          <>
            <div className="flex-1 flex min-h-0">
              <ResizablePanelGroup direction="horizontal">
                <ResizablePanel defaultSize={65} minSize={40} maxSize={80}>
                  <EditorPanel
                    content={content}
                    onChange={handleContentChange}
                    legacyId={legacyId}
                    onAcceptRewrite={handleAcceptRewrite}
                    onRegenerate={handleRewrite}
                    onRestore={handleRestore}
                  />
                </ResizablePanel>
                <ToolStrip hasContent={content.trim().length > 0} />
                <ResizableHandle />
                <ResizablePanel defaultSize={35} minSize={20}>
                  <ToolPanel
                    legacyId={legacyId}
                    storyId={storyId}
                    conversationId={conversationId}
                    currentContent={content}
                    onRewrite={handleRewrite}
                    onCancelRewrite={abortRewrite}
                  />
                </ResizablePanel>
              </ResizablePanelGroup>
            </div>
          </>
        )}
      </div>
    </TooltipProvider>
  );
}
