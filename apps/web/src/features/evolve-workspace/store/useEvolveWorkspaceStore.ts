import { create } from 'zustand';
import type { WritingStyle, LengthPreference } from '@/lib/api/evolution';
import type { FactCategory } from '../api/storyContext';

export type ToolId = 'ai-chat' | 'context' | 'versions' | 'media' | 'rewrite' | 'settings';
export type RewriteState = 'idle' | 'streaming' | 'reviewing';
export type ViewMode = 'editor' | 'diff';
export type CompareState = 'idle' | 'loading' | 'comparing';

export interface ChatActivation {
  status: 'starting' | 'ready' | 'error';
  controller: AbortController;
  error?: string;
  summaryMessageCount?: number;
}

interface EvolveWorkspaceState {
  chatActivation: Record<string, ChatActivation>;
  setChatActivation: (personaId: string, activation: ChatActivation) => void;
  // Tool panel
  activeTool: ToolId;
  setActiveTool: (tool: ToolId) => void;

  // AI rewrite lifecycle
  rewriteState: RewriteState;
  rewriteContent: string | null;
  originalContent: string | null;
  viewMode: ViewMode;

  startRewrite: (currentContent: string) => void;
  appendRewriteChunk: (chunk: string) => void;
  completeRewrite: () => void;
  discardRewrite: () => void;
  acceptRewrite: () => void;
  setViewMode: (mode: ViewMode) => void;

  // Version comparison
  compareState: CompareState;
  compareVersionNumber: number | null;
  startCompare: (versionNumber: number, versionContent: string, currentDraftContent: string) => void;
  closeCompare: () => void;

  // Style preferences
  writingStyle: WritingStyle | null;
  lengthPreference: LengthPreference | null;
  setWritingStyle: (style: WritingStyle) => void;
  setLengthPreference: (pref: LengthPreference) => void;

  // Pinned context
  pinnedContextIds: string[];
  togglePinnedContext: (id: string) => void;

  // Context panel filter
  contextFilter: FactCategory | 'all';
  setContextFilter: (filter: FactCategory | 'all') => void;

  // Persona selection
  activePersonaId: string;
  conversationIds: Record<string, string>;
  setActivePersona: (personaId: string) => void;
  setConversationForPersona: (personaId: string, conversationId: string) => void;

  // Writer tool highlight (pulse animation after evolve seed)
  writerToolHighlighted: boolean;
  setWriterToolHighlighted: (highlighted: boolean) => void;

  // Seed mode for evolved conversations
  seedMode: 'default' | 'evolve_summary';
  setSeedMode: (mode: 'default' | 'evolve_summary') => void;

  // Reset
  reset: () => void;
}

const initialState = {
  chatActivation: {} as Record<string, ChatActivation>,
  activeTool: 'ai-chat' as ToolId,
  rewriteState: 'idle' as RewriteState,
  rewriteContent: null as string | null,
  originalContent: null as string | null,
  viewMode: 'editor' as ViewMode,
  compareState: 'idle' as CompareState,
  compareVersionNumber: null as number | null,
  writingStyle: null as WritingStyle | null,
  lengthPreference: null as LengthPreference | null,
  pinnedContextIds: [] as string[],
  contextFilter: 'all' as FactCategory | 'all',
  activePersonaId: 'biographer' as string,
  conversationIds: {} as Record<string, string>,
  writerToolHighlighted: false,
  seedMode: 'default' as 'default' | 'evolve_summary',
};

export const useEvolveWorkspaceStore = create<EvolveWorkspaceState>((set, get) => ({
  ...initialState,

  setChatActivation: (personaId, activation) => set((state) => ({
    chatActivation: { ...state.chatActivation, [personaId]: activation },
  })),

  setActiveTool: (tool) => set({ activeTool: tool }),

  startRewrite: (currentContent) =>
    set({
      rewriteState: 'streaming',
      originalContent: currentContent,
      rewriteContent: '',
      compareState: 'idle',
      compareVersionNumber: null,
    }),

  appendRewriteChunk: (chunk) =>
    set((state) => ({
      rewriteContent: (state.rewriteContent ?? '') + chunk,
    })),

  completeRewrite: () => set({ rewriteState: 'reviewing' }),

  discardRewrite: () =>
    set({
      rewriteState: 'idle',
      rewriteContent: null,
      originalContent: null,
    }),

  acceptRewrite: () =>
    set({
      rewriteState: 'idle',
      rewriteContent: null,
      originalContent: null,
    }),

  setViewMode: (mode) => set({ viewMode: mode }),

  startCompare: (versionNumber, versionContent, currentDraftContent) =>
    set((state) => {
      if (state.rewriteState !== 'idle') return state;
      return {
        compareState: 'comparing',
        compareVersionNumber: versionNumber,
        originalContent: versionContent,
        rewriteContent: currentDraftContent,
        viewMode: 'diff',
      };
    }),

  closeCompare: () =>
    set({
      compareState: 'idle',
      compareVersionNumber: null,
      originalContent: null,
      rewriteContent: null,
      viewMode: 'editor',
    }),

  setWritingStyle: (style) => set({ writingStyle: style }),
  setLengthPreference: (pref) => set({ lengthPreference: pref }),

  togglePinnedContext: (id) =>
    set((state) => ({
      pinnedContextIds: state.pinnedContextIds.includes(id)
        ? state.pinnedContextIds.filter((p) => p !== id)
        : [...state.pinnedContextIds, id],
    })),

  setContextFilter: (filter) => set({ contextFilter: filter }),

  setActivePersona: (personaId) => set({ activePersonaId: personaId }),

  setConversationForPersona: (personaId, conversationId) =>
    set((state) => ({
      conversationIds: { ...state.conversationIds, [personaId]: conversationId },
    })),

  setWriterToolHighlighted: (highlighted) => set({ writerToolHighlighted: highlighted }),
  setSeedMode: (mode) => set({ seedMode: mode }),

  reset: () => {
    Object.values(get().chatActivation).forEach(({ controller }) => controller.abort());
    set(initialState);
  },
}));
