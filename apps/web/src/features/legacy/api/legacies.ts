// Legacies API functions
import { apiGet, apiPost, apiPut, apiDelete, apiPatch } from '@/lib/api/client';

export interface LegacyMember {
  user_id: string;
  email: string;
  name: string | null;
  username: string;
  avatar_url?: string | null;
  role: 'creator' | 'admin' | 'advocate' | 'admirer';
  joined_at: string;
}

export type LegacyVisibility = 'public' | 'private';

export interface Legacy {
  id: string;
  name: string;
  birth_date: string | null;
  death_date: string | null;
  biography: string | null;
  gender?: string | null;
  visibility: LegacyVisibility;
  created_by: string;
  created_at: string;
  updated_at: string;
  creator_email?: string | null;
  creator_name?: string | null;
  members?: LegacyMember[] | null;
  current_user_role?: 'creator' | 'admin' | 'advocate' | 'admirer';
  profile_image_id?: string | null;
  profile_image_url?: string | null;
  background_image_id?: string | null;
  background_image_url?: string | null;
  person_id?: string | null;
  favorite_count?: number;
  story_count: number;
  published_story_count?: number;
  member_count?: number;
  invite_prompt_dismissed_at?: string | null;
  /** Returned only to the legacy's creator; null for everyone else. */
  subject_discovery_enabled?: boolean | null;
}

export type LegacyScope = 'all' | 'created' | 'connected' | 'favorites';

export interface LegacyScopeCounts {
  all: number;
  created: number;
  connected: number;
}

export interface LegacyScopedResponse {
  items: Legacy[];
  counts: LegacyScopeCounts;
}

export interface CreateLegacyInput {
  name: string;
  birth_date?: string | null;
  death_date?: string | null;
  biography?: string | null;
  visibility?: LegacyVisibility;
  gender?: string | null;
  person_id?: string | null;
}

export interface UpdateLegacyInput {
  name?: string;
  birth_date?: string | null;
  death_date?: string | null;
  biography?: string | null;
  gender?: string | null;
  visibility?: LegacyVisibility;
  subject_discovery_enabled?: boolean;
}

export interface LegacySearchResult {
  id: string;
  name: string;
  birth_date: string | null;
  death_date: string | null;
  created_at: string;
  visibility: LegacyVisibility;
  similarity?: number | null;
}

// Helper function to format dates for display
export function formatLegacyDates(legacy: Legacy): string {
  const birthYear = legacy.birth_date ? new Date(legacy.birth_date).getFullYear() : null;
  const deathYear = legacy.death_date ? new Date(legacy.death_date).getFullYear() : null;

  if (birthYear && deathYear) {
    return `${birthYear} - ${deathYear}`;
  } else if (birthYear) {
    return `Born ${birthYear}`;
  } else if (deathYear) {
    return `Died ${deathYear}`;
  }
  return '';
}

// Determine legacy context type based on dates
export function getLegacyContext(legacy: Legacy): 'memorial' | 'living-tribute' {
  return legacy.death_date ? 'memorial' : 'living-tribute';
}

// Invite-moment prompt visibility, per legacy-invite-moment spec:
// show when the legacy has exactly one non-pending member AND at most one
// published story (covers both "first story just published" and "legacy
// just created, no stories yet"), and it hasn't been dismissed by any
// member. Once 2+ members exist, the prompt never shows, regardless of
// published story count.
export function shouldShowInvitePrompt(
  legacy: Pick<Legacy, 'member_count' | 'published_story_count' | 'invite_prompt_dismissed_at'>
): boolean {
  if (legacy.invite_prompt_dismissed_at) return false;
  const memberCount = legacy.member_count ?? 0;
  const publishedStoryCount = legacy.published_story_count ?? 0;
  return memberCount === 1 && publishedStoryCount <= 1;
}

export async function getLegacies(scope: LegacyScope = 'all'): Promise<LegacyScopedResponse> {
  const params = new URLSearchParams({ scope });
  return apiGet<LegacyScopedResponse>(`/api/legacies/?${params.toString()}`);
}

export async function getLegacy(id: string): Promise<Legacy> {
  return apiGet<Legacy>(`/api/legacies/${id}`);
}

export async function createLegacy(data: CreateLegacyInput): Promise<Legacy> {
  return apiPost<Legacy>('/api/legacies/', data);
}

export async function updateLegacy(id: string, data: UpdateLegacyInput): Promise<Legacy> {
  return apiPut<Legacy>(`/api/legacies/${id}`, data);
}

export async function deleteLegacy(id: string): Promise<void> {
  return apiDelete(`/api/legacies/${id}`);
}

export async function searchLegacies(query: string): Promise<LegacySearchResult[]> {
  return apiGet<LegacySearchResult[]>(`/api/legacies/search?q=${encodeURIComponent(query)}`);
}

export type VisibilityFilter = 'all' | 'public' | 'private';

// Public endpoint - no authentication required for public legacies
export async function exploreLegacies(
  limit: number = 20,
  visibilityFilter?: VisibilityFilter
): Promise<Legacy[]> {
  const params = new URLSearchParams({ limit: limit.toString() });
  if (visibilityFilter) {
    params.set('visibility_filter', visibilityFilter);
  }
  return apiGet<Legacy[]>(`/api/legacies/explore?${params.toString()}`);
}

// Public endpoint - get legacy details without authentication
export async function getLegacyPublic(id: string): Promise<Legacy> {
  return apiGet<Legacy>(`/api/legacies/${id}/public`);
}

// Member management functions
export async function listMembers(legacyId: string): Promise<LegacyMember[]> {
  return apiGet<LegacyMember[]>(`/api/legacies/${legacyId}/members`);
}

export async function changeMemberRole(
  legacyId: string,
  userId: string,
  role: string
): Promise<LegacyMember> {
  return apiPatch<LegacyMember>(
    `/api/legacies/${legacyId}/members/${userId}`,
    { role }
  );
}

export async function removeMember(
  legacyId: string,
  userId: string
): Promise<void> {
  return apiDelete(`/api/legacies/${legacyId}/members/${userId}`);
}

export async function leaveLegacy(legacyId: string): Promise<void> {
  return apiDelete(`/api/legacies/${legacyId}/members/me`);
}

// Invite-moment prompt
export async function dismissInvitePrompt(legacyId: string): Promise<void> {
  return apiPatch<void>(`/api/legacies/${legacyId}/invite-prompt-dismissal`, {});
}
