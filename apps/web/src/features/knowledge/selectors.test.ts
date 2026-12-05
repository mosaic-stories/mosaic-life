import { describe, it, expect } from 'vitest';
import type { WorldState } from '@/sdk/world';
import { makeEntity, makeWorld, type Entity, type WorldOptions } from './testing';
import { selectDetails, splitDetails } from './selectors';

function stateOf(entities: Entity[], options: WorldOptions = {}): WorldState {
  const { mode: _mode, present: _present, ...rest } = makeWorld(entities, options);
  return { ...rest, etag: null, includeDisputed: true };
}

describe('selectDetails', () => {
  it('derives notes, source stories and confirmers from the snapshot', () => {
    const rosa = makeEntity({}, [
      { id: 'c1', status: 'confirmed', confirmed_by: ['u1', 'u2'] },
      {
        id: 'c2',
        predicate: 'family_of',
        qualifier: "mother's brother",
        evidence: [
          { story_id: 'story-2', role: 'mentions' },
          { story_id: 'story-1', role: 'mentions' },
        ],
      },
    ]);
    const { main } = selectDetails(stateOf([rosa]));
    expect(main).toHaveLength(1);
    expect(main[0]).toMatchObject({
      name: 'Aunt Rosa',
      claimId: 'c1',
      status: 'confirmed',
      confirmedBy: ['Maya Lee', 'Sam Ortiz'],
      notes: ["Family · mother's brother"],
    });
    // The identity claim's story comes first, then the rest, without repeats.
    expect(main[0]!.stories).toEqual([
      { id: 'story-1', title: 'Summers at the Lake' },
      { id: 'story-2', title: 'The Wedding' },
    ]);
  });

  it('leaves the legacy subject out of the details and keeps the rest by name', () => {
    const subject = makeEntity({ id: 'subject', name: 'Margaret Ellis' }, [{ id: 'cs' }]);
    const zed = makeEntity({ id: 'n-z', name: 'Zed' }, [{ id: 'cz' }]);
    const abe = makeEntity({ id: 'n-a', name: 'Abe' }, [{ id: 'ca' }]);
    const { main } = selectDetails(stateOf([zed, subject, abe], { subjectNodeId: 'subject' }));
    expect(main.map((d) => d.name)).toEqual(['Abe', 'Zed']);
  });

  it('skips an entity with no visible identity claim and notes of disputed relationships', () => {
    const noIdentity = makeEntity({ id: 'n-x', name: 'Ghost' }, [
      { id: 'cx', predicate: 'family_of' },
    ]);
    const rosa = makeEntity({}, [
      { id: 'c1' },
      { id: 'c2', predicate: 'knew', status: 'disputed' },
      { id: 'c3', predicate: 'friends_with' },
    ]);
    const { main } = selectDetails(stateOf([noIdentity, rosa]));
    expect(main.map((d) => d.name)).toEqual(['Aunt Rosa']);
    expect(main[0]!.notes).toEqual(['Friend']);
  });

  it('puts details whose identity is disputed in the not-right group, for reviewers only', () => {
    const marked = makeEntity({}, [{ id: 'c1', status: 'disputed', my_mark: 'dispute' }]);
    const reviewer = selectDetails(stateOf([marked]));
    expect(reviewer.main).toEqual([]);
    expect(reviewer.notRight.map((d) => d.myMark)).toEqual(['dispute']);

    const admirer = selectDetails(stateOf([marked], { canReview: false }));
    expect(admirer.canReview).toBe(false);
    expect(admirer.notRight).toEqual([]);
  });
});

describe('splitDetails', () => {
  const named = (id: string, name: string, status: 'proposed' | 'confirmed') =>
    makeEntity({ id: `n-${id}`, name }, [{ id: `c-${id}`, status }]);

  it('puts confirmed details in one part and the rest in the other, each by name', () => {
    const { main } = selectDetails(
      stateOf([
        named('1', 'Zed', 'confirmed'),
        named('2', 'Mia', 'proposed'),
        named('3', 'Abe', 'confirmed'),
        named('4', 'Cy', 'proposed'),
      ]),
    );
    const { confirmed, suggested } = splitDetails(main);
    expect(confirmed.map((d) => d.name)).toEqual(['Abe', 'Zed']);
    expect(suggested.map((d) => d.name)).toEqual(['Cy', 'Mia']);
  });

  it('leaves a part empty when every detail is in the other', () => {
    const allConfirmed = splitDetails(
      selectDetails(stateOf([named('1', 'Abe', 'confirmed')])).main,
    );
    expect(allConfirmed.suggested).toEqual([]);
    const noneConfirmed = splitDetails(
      selectDetails(stateOf([named('1', 'Abe', 'proposed')])).main,
    );
    expect(noneConfirmed.confirmed).toEqual([]);
    expect(splitDetails([])).toEqual({ confirmed: [], suggested: [] });
  });

  it('keeps details marked not right out of both parts', () => {
    const marked = makeEntity({ id: 'n-m', name: 'Marked' }, [
      { id: 'c-m', status: 'disputed', my_mark: 'dispute' },
    ]);
    const { main } = selectDetails(stateOf([marked, named('1', 'Abe', 'proposed')]));
    const { confirmed, suggested } = splitDetails(main);
    expect([...confirmed, ...suggested].map((d) => d.name)).toEqual(['Abe']);
  });
});
