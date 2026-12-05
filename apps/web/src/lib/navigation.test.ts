import { describe, it, expect } from 'vitest';
import { MY_MOSAIC_HOME, MY_MOSAIC_ITEMS, isMyMosaicPath, legacyDetailsPath, legacyMediaPath } from './navigation';

describe('MY_MOSAIC_ITEMS', () => {
  it('lists the five My Mosaic destinations in order', () => {
    expect(MY_MOSAIC_ITEMS.map((i) => [i.label, i.path])).toEqual([
      ['Overview', '/my/overview'],
      ['Legacies', '/my/legacies'],
      ['Stories', '/my/stories'],
      ['Media', '/my/media'],
      ['Conversations', '/my/conversations'],
    ]);
  });

  it('gives every item an icon', () => {
    for (const item of MY_MOSAIC_ITEMS) {
      expect(item.icon).toBeTruthy();
    }
  });

  it('offers no Explore, Community or Personal destination', () => {
    for (const item of MY_MOSAIC_ITEMS) {
      expect(item.path).not.toMatch(/explore|community|personal/);
    }
  });

  it('leads home to Overview', () => {
    expect(MY_MOSAIC_HOME).toBe('/my/overview');
  });
});

describe('isMyMosaicPath', () => {
  it('is true for /my and paths under it', () => {
    expect(isMyMosaicPath('/my')).toBe(true);
    expect(isMyMosaicPath('/my/stories')).toBe(true);
  });

  it('is false for other paths', () => {
    expect(isMyMosaicPath('/legacy/1')).toBe(false);
    expect(isMyMosaicPath('/settings')).toBe(false);
    expect(isMyMosaicPath('/mystery')).toBe(false);
  });
});

describe('legacyMediaPath', () => {
  it('opens the legacy page on its Media section', () => {
    expect(legacyMediaPath('abc')).toBe('/legacy/abc?tab=media');
  });
});

describe('legacyDetailsPath', () => {
  it('opens the legacy page on its People & Places section', () => {
    expect(legacyDetailsPath('abc-123')).toBe('/legacy/abc-123?tab=details');
  });

  it('includes waiting detail ids when arriving from the Overview card', () => {
    expect(legacyDetailsPath('abc-123', ['detail-a', 'detail-b'])).toBe(
      '/legacy/abc-123?tab=details&waiting=detail-a%2Cdetail-b',
    );
  });
});
