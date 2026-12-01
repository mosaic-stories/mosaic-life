import { describe, it, expect, vi, afterEach } from 'vitest';
import { isPutAway, putAway } from './putAway';

// Each test uses its own user id: the page-session memory is module state.
let n = 0;
const newUser = () => `user-${++n}`;

const seen = { newestAt: '2026-11-20T10:00:00Z', count: 3 };

afterEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
});

describe('putAway', () => {
  it('hides an entry that has been put away while nothing is newer or more', () => {
    const user = newUser();
    expect(isPutAway(user, 'legacy-1', seen)).toBe(false);
    putAway(user, 'legacy-1', seen);
    expect(isPutAway(user, 'legacy-1', seen)).toBe(true);
    // Fewer details or an earlier time (someone reviewed some) stay hidden.
    expect(isPutAway(user, 'legacy-1', { newestAt: '2026-11-19T10:00:00Z', count: 2 })).toBe(true);
    // Another legacy is unaffected.
    expect(isPutAway(user, 'legacy-2', seen)).toBe(false);
  });

  it('writes only the legacy id and what was seen to the device storage', () => {
    const user = newUser();
    putAway(user, 'legacy-1', seen);
    const stored = JSON.parse(localStorage.getItem(`mosaic-waiting-put-away:${user}`) ?? 'null');
    expect(stored).toEqual({ 'legacy-1': seen });
  });

  it('shows the entry again when newer details have been gathered', () => {
    const user = newUser();
    putAway(user, 'legacy-1', seen);
    expect(isPutAway(user, 'legacy-1', { newestAt: '2026-11-21T10:00:00Z', count: 3 })).toBe(false);
  });

  it('shows the entry again when there are more details', () => {
    const user = newUser();
    putAway(user, 'legacy-1', seen);
    expect(isPutAway(user, 'legacy-1', { ...seen, count: 4 })).toBe(false);
  });

  it('does not affect another user on the same device', () => {
    const [mine, theirs] = [newUser(), newUser()];
    putAway(mine, 'legacy-1', seen);
    expect(isPutAway(theirs, 'legacy-1', seen)).toBe(false);
    expect(localStorage.getItem(`mosaic-waiting-put-away:${theirs}`)).toBeNull();
  });

  it('ignores stored values that are not what was written', () => {
    const user = newUser();
    localStorage.setItem(`mosaic-waiting-put-away:${user}`, '{"legacy-1": {"newestAt": 5}}');
    expect(isPutAway(user, 'legacy-1', seen)).toBe(false);
    localStorage.setItem(`mosaic-waiting-put-away:${user}`, 'not json');
    expect(isPutAway(user, 'legacy-1', seen)).toBe(false);
  });

  it('does not break when storage is unavailable', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('denied');
    });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('quota');
    });
    const user = newUser();
    expect(isPutAway(user, 'legacy-1', seen)).toBe(false);
    expect(() => putAway(user, 'legacy-1', seen)).not.toThrow();
    // The choice still holds for this page session, and goes with newer details.
    expect(isPutAway(user, 'legacy-1', seen)).toBe(true);
    expect(isPutAway(user, 'legacy-1', { ...seen, count: 4 })).toBe(false);
  });
});
