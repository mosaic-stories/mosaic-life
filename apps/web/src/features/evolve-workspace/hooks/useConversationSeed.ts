import { useCallback } from 'react';
import { getMessages } from '@/features/ai-chat/api/ai';
import { useAIChatStore } from '@/features/ai-chat/store/aiChatStore';
import { streamSeed } from '../api/seed';
import { useEnsureEvolveSession } from './useEnsureEvolveSession';
import { useEvolveWorkspaceStore } from '../store/useEvolveWorkspaceStore';

/** Explicit, workspace-owned initialization; mounting a chat never generates text. */
export function useConversationSeed(
  conversationId: string | null,
  storyId: string,
  legacyId: string,
) {
  const ensureSession = useEnsureEvolveSession(storyId, legacyId);

  return useCallback(async () => {
    const workspace = useEvolveWorkspaceStore.getState();
    const personaId = workspace.activePersonaId;
    const previous = workspace.chatActivation[personaId];
    if (previous?.status === 'starting' || previous?.status === 'ready') return;

    const controller = new AbortController();
    const { signal } = controller;
    let summaryMessageCount = previous?.summaryMessageCount;
    const setActivation = (status: 'starting' | 'ready' | 'error', error?: string) => {
      if (!signal.aborted) {
        useEvolveWorkspaceStore.getState().setChatActivation(personaId, {
          status, controller, error, summaryMessageCount,
        });
      }
    };
    setActivation('starting');

    try {
      const id = conversationId ?? (await ensureSession('chat', signal)).conversationId;
      signal.throwIfAborted();
      const chat = useAIChatStore.getState();
      chat.setConversationLoading(id, true);
      chat.setActiveConversation(id);
      let { messages } = await getMessages(id);
      signal.throwIfAborted();
      chat.setMessages(id, messages);
      chat.setConversationLoading(id, false);

      const summary = workspace.seedMode === 'evolve_summary';
      // Retain the pre-summary count on failure so a lost done event can be
      // retried by reading the saved summary instead of generating it twice.
      const summaryAlreadySaved = summaryMessageCount !== undefined && messages.length > summaryMessageCount;
      if (summary && summaryMessageCount === undefined) summaryMessageCount = messages.length;
      if ((!messages.length || summary) && !summaryAlreadySaved) {
        setActivation('starting');
        await new Promise<void>((resolve, reject) => {
          const stream = streamSeed(id, storyId, () => {}, () => resolve(),
            (message) => reject(new Error(message)), workspace.seedMode);
          signal.addEventListener('abort', () => {
            stream.abort();
            reject(new DOMException('Chat start cancelled', 'AbortError'));
          }, { once: true });
        });
        signal.throwIfAborted();
        ({ messages } = await getMessages(id));
        signal.throwIfAborted();
      }
      if (!messages.some((message) => message.content.trim())) {
        throw new Error('The opening response was empty. Please try again.');
      }
      chat.setMessages(id, messages);
      if (summary) {
        useEvolveWorkspaceStore.getState().setSeedMode('default');
        useEvolveWorkspaceStore.getState().setWriterToolHighlighted(true);
      }
      setActivation('ready');
    } catch (error) {
      setActivation('error', error instanceof Error ? error.message : 'Unable to start chat. Please try again.');
    }
  }, [conversationId, storyId, ensureSession]);
}
