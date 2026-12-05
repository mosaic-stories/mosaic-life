import { describe, it, expect } from 'vitest';
import type { Legacy } from '@/features/legacy/api/legacies';
import { chooseQuestionLegacy } from './chooseLegacy';

function legacy(id: string, role: Legacy['current_user_role'], updatedAt: string): Legacy {
  return {
    id,
    name: id,
    birth_date: null,
    death_date: null,
    biography: null,
    visibility: 'private',
    created_by: 'u',
    created_at: '2025-01-01T00:00:00Z',
    updated_at: updatedAt,
    story_count: 0,
    current_user_role: role,
  };
}

describe('chooseQuestionLegacy', () => {
  it('picks the most recently updated legacy where the member can contribute', () => {
    const chosen = chooseQuestionLegacy([
      legacy('old', 'advocate', '2026-01-01T00:00:00Z'),
      legacy('new', 'creator', '2026-06-01T00:00:00Z'),
      legacy('mid', 'admin', '2026-03-01T00:00:00Z'),
    ]);
    expect(chosen?.id).toBe('new');
  });

  it('skips admirer legacies however recent', () => {
    const chosen = chooseQuestionLegacy([
      legacy('fresh-admirer', 'admirer', '2026-09-01T00:00:00Z'),
      legacy('older-advocate', 'advocate', '2026-01-01T00:00:00Z'),
    ]);
    expect(chosen?.id).toBe('older-advocate');
  });

  it('returns null when the member is an admirer everywhere', () => {
    expect(
      chooseQuestionLegacy([legacy('a', 'admirer', '2026-01-01T00:00:00Z'), legacy('b', 'admirer', '2026-02-01T00:00:00Z')]),
    ).toBeNull();
  });

  it('returns null for no legacies or an unloaded list', () => {
    expect(chooseQuestionLegacy([])).toBeNull();
    expect(chooseQuestionLegacy(undefined)).toBeNull();
  });

  it('treats an unknown role as not contributing', () => {
    expect(chooseQuestionLegacy([legacy('a', undefined, '2026-01-01T00:00:00Z')])).toBeNull();
  });

  it('keeps the list order on equal times', () => {
    const chosen = chooseQuestionLegacy([
      legacy('first', 'advocate', '2026-01-01T00:00:00Z'),
      legacy('second', 'advocate', '2026-01-01T00:00:00Z'),
    ]);
    expect(chosen?.id).toBe('first');
  });
});
