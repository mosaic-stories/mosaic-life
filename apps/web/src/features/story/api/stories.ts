// Stories API functions
import { apiGet, apiPost, apiPut, apiDelete } from '@/lib/api/client';

export interface LegacyAssociation {
  legacy_id: string;
  legacy_name: string;
  role: 'primary' | 'secondary';
  position: number;
}

export interface LegacyAssociationInput {
  legacy_id: string;
  role?: 'primary' | 'secondary';
  position?: number;
}

/** How a teller relates to a story (see story-told-by). */
export type TellerKind = 'subject' | 'member' | 'person';

/** The author's confirmation for a teller without an account. */
export type TellerConfirmation = 'knows' | 'deceased';

/** Who told a story, when it was not the author. `null` on a story means the author told it. */
export interface StoryTeller {
  person_id: string;
  kind: TellerKind;
  name: string;
  /** Set when the teller is a member with an account. */
  user_id?: string | null;
  /**
   * Profile handle of a teller who has an account (a member, or a subject linked
   * to one), used to link the byline. Null for a person without an account.
   */
  username?: string | null;
  /** Returned only to the story's author. */
  confirmation?: TellerConfirmation | null;
  confirmed_by?: string | null;
  confirmed_at?: string | null;
}

/**
 * The author's teller choice on story create and update. `null` clears the
 * teller; omitting the field leaves it unchanged.
 */
export type TellerChoice =
  | { kind: 'subject'; legacy_id: string; confirmation?: TellerConfirmation }
  | { kind: 'member'; user_id: string }
  | { kind: 'person'; person_id: string; confirmation?: TellerConfirmation }
  | { kind: 'new'; name: string; confirmation: TellerConfirmation };

export interface StorySummary {
  id: string;
  legacies: LegacyAssociation[];
  title: string;
  content_preview: string;
  author_id: string;
  author_name: string;
  author_username: string;
  author_avatar_url: string | null;
  /** Who told the story when it was not the author; null/absent means the author. */
  teller?: StoryTeller | null;
  visibility: 'public' | 'private' | 'personal';
  status: 'draft' | 'published';
  shared_from: string | null;
  created_at: string;
  updated_at: string;
  favorite_count: number;
  response_count: number;
  reaction_heart_count: number;
  reaction_candle_count: number;
  reaction_smile_count: number;
}

/** Summary of a related story used for source/grown-from backlinks (see response-to-story). */
export interface StoryBacklinkSummary {
  id: string;
  title: string;
  legacy_id: string | null;
}

export interface StoryDetail {
  id: string;
  legacies: LegacyAssociation[];
  author_id: string;
  author_name: string;
  author_username: string;
  author_avatar_url: string | null;
  author_email: string;
  /** Who told the story when it was not the author; null/absent means the author. */
  teller?: StoryTeller | null;
  title: string;
  content: string;
  visibility: 'public' | 'private' | 'personal';
  status: 'draft' | 'published';
  version_count: number | null;  // null if not author
  has_draft: boolean | null;     // null if not author
  source_conversation_id: string | null;
  /** This story's backlink to the story it grew out of, when it was created from a response on another story. */
  source_story: StoryBacklinkSummary | null;
  /** Other stories that grew out of a response left on this story (viewer-readable subset). */
  grown_from_responses: StoryBacklinkSummary[];
  created_at: string;
  updated_at: string;
  favorite_count: number;
  response_count: number;
  reaction_heart_count: number;
  reaction_candle_count: number;
  reaction_smile_count: number;
  /** Reaction types the requesting user has already made on this story. */
  my_reactions: ('heart' | 'candle' | 'smile')[];
}

export interface CreateStoryInput {
  legacies: LegacyAssociationInput[];
  title?: string;
  content: string;
  visibility?: 'public' | 'private' | 'personal';
  status?: 'draft' | 'published';
  /** The response this story is converted from, if any (see response-to-story). */
  source_response_id?: string;
  /** Who told the story. Omit or `null` for the author. */
  teller?: TellerChoice | null;
}

export interface UpdateStoryInput {
  title?: string;
  content?: string;
  visibility?: 'public' | 'private' | 'personal';
  legacies?: LegacyAssociationInput[];
  /**
   * The `audience_version` of the preview the author confirmed. For a captured
   * story the server answers 409 `audience_changed` if the audience moved since.
   */
  confirmed_audience?: string;
  /** Set (or with `null`, clear) the teller. Omit to leave it unchanged. */
  teller?: TellerChoice | null;
}

export interface StoryResponse {
  id: string;
  legacies: LegacyAssociation[];
  title: string;
  visibility: string;
  created_at: string;
  updated_at: string;
  teller?: StoryTeller | null;
}

export type StoryScope = 'all' | 'mine' | 'shared' | 'favorites' | 'drafts';

export interface StoryScopeCounts {
  all: number;
  mine: number;
  shared: number;
}

export interface StoryScopedResponse {
  items: StorySummary[];
  counts: StoryScopeCounts;
}

export interface StoryStatsResponse {
  my_stories_count: number;
  favorites_given_count: number;
  stories_evolved_count: number;
  legacies_written_for_count: number;
}

export interface TopLegacy {
  legacy_id: string;
  legacy_name: string;
  profile_image_url: string | null;
  story_count: number;
}

export async function getStories(
  legacyId?: string,
  orphaned?: boolean,
): Promise<StorySummary[]> {
  const params = new URLSearchParams();
  if (legacyId) params.append('legacy_id', legacyId);
  if (orphaned !== undefined) params.append('orphaned', String(orphaned));
  const queryString = params.toString();
  return apiGet<StorySummary[]>(`/api/stories/${queryString ? `?${queryString}` : ''}`);
}

export async function getScopedStories(scope: StoryScope): Promise<StoryScopedResponse> {
  return apiGet<StoryScopedResponse>(`/api/stories/?scope=${scope}`);
}

export async function getStoryStats(): Promise<StoryStatsResponse> {
  return apiGet<StoryStatsResponse>('/api/stories/stats');
}

export async function getTopLegacies(limit: number = 6): Promise<TopLegacy[]> {
  return apiGet<TopLegacy[]>(`/api/stories/top-legacies?limit=${limit}`);
}

export async function getStory(storyId: string): Promise<StoryDetail> {
  return apiGet<StoryDetail>(`/api/stories/${storyId}`);
}

export async function createStory(data: CreateStoryInput): Promise<StoryResponse> {
  return apiPost<StoryResponse>('/api/stories/', data);
}

export async function updateStory(storyId: string, data: UpdateStoryInput): Promise<StoryResponse> {
  return apiPut<StoryResponse>(`/api/stories/${storyId}`, data);
}

export async function deleteStory(storyId: string): Promise<void> {
  return apiDelete(`/api/stories/${storyId}`);
}

/**
 * Clear the caller's own name from a story someone else added them to. The
 * story stays; it just no longer says the caller told it.
 */
export async function removeMyTellerName(storyId: string): Promise<void> {
  return apiDelete(`/api/stories/${storyId}/teller`);
}

// Public endpoint - get stories without authentication
export async function getPublicStories(legacyId: string): Promise<StorySummary[]> {
  return apiGet<StorySummary[]>(`/api/stories/public?legacy_id=${legacyId}`);
}
