import { apiGet, apiPost } from './client';

export type EvolutionPhase =
  | 'elicitation'
  | 'completed'
  | 'discarded';

export type WritingStyle =
  | 'vivid'
  | 'emotional'
  | 'conversational'
  | 'concise'
  | 'documentary';

export type LengthPreference = 'similar' | 'shorter' | 'longer';

export interface EvolutionSession {
  id: string;
  story_id: string;
  base_version_number: number;
  conversation_id: string;
  persona_id: string;
  draft_version_id: string | null;
  phase: EvolutionPhase;
  created_by: string;
  created_at: string;
  updated_at: string;
}

export type EnsureSessionTrigger =
  | 'chat'
  | 'context'
  | 'rewrite'
  | 'manual_save';

export function startEvolution(
  storyId: string,
  personaId: string,
  trigger?: EnsureSessionTrigger
): Promise<EvolutionSession> {
  return apiPost(`/api/stories/${storyId}/evolution`, {
    persona_id: personaId,
    trigger,
  });
}

export function getActiveEvolution(
  storyId: string
): Promise<EvolutionSession> {
  return apiGet(`/api/stories/${storyId}/evolution/active`);
}

export interface DiscardSessionResponse extends EvolutionSession {
  story_deleted: boolean;
}

export function discardActiveEvolution(
  storyId: string
): Promise<DiscardSessionResponse | null> {
  return apiPost<DiscardSessionResponse | null>(
    `/api/stories/${storyId}/evolution/discard-active`
  );
}

export function acceptEvolution(
  storyId: string,
  sessionId: string,
  options?: { visibility?: 'public' | 'private' | 'personal' }
): Promise<EvolutionSession> {
  return apiPost(
    `/api/stories/${storyId}/evolution/${sessionId}/accept`,
    options ?? {}
  );
}

export interface SaveDraftRequest {
  title: string;
  content: string;
}

export interface SaveDraftResponse {
  id: string;
  version_number: number;
  title: string;
  content: string;
  status: string;
  source: string;
}

export function saveManualDraft(
  storyId: string,
  data: SaveDraftRequest
): Promise<SaveDraftResponse> {
  return apiPost(`/api/stories/${storyId}/evolution/save-draft`, data);
}
