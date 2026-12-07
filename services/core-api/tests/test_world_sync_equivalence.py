"""Sync equals a full read (world-api-foundation, task 9.3).

A seeded random sequence of real writes (story create with stubbed knowledge
extraction, visibility change, rename, teller change (story-told-by D9), delete,
review marks, role change) runs
against one legacy. After every step two members with different roles sync
from their cursor and apply the answer the way the SDK does; the state they
hold must equal a fresh full snapshot, and every reference must resolve with
nothing refetched. Fixed seeds keep it reproducible: a failure names the seed,
the step and the operation.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import pytest
from fastapi import BackgroundTasks
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.knowledge_graph import KgClaim
from app.models.legacy import Legacy, LegacyMember
from app.models.user import User
from app.schemas.associations import LegacyAssociationCreate
from app.schemas.story import StoryCreate, StoryUpdate
from app.schemas.teller import (
    MemberTellerChoice,
    NewTellerChoice,
    SubjectTellerChoice,
    TellerChoice,
)
from app.services import knowledge as k
from app.services import member as member_service
from app.services import story as story_service
from app.services import world_snapshot as ws
from app.services.knowledge import EntityMention, RelationshipMention, StoryKnowledge
from app.services.knowledge_read import require_knowledge_access
from tests.world_client import ClientState, unresolved_references, view_of

pytestmark = pytest.mark.asyncio

SEEDS = (1, 2, 3, 4, 5)
STEPS = 15

_ENTITIES = (
    ("person", "Rose"),
    ("person", "Bob"),
    ("person", "Vera"),
    ("place", "Chicago"),
    ("place", "Springfield"),
    ("event", "The Flood"),
)


@dataclass
class Observer:
    user: User
    include_disputed: bool
    state: ClientState = field(default_factory=ClientState)
    deltas: int = 0
    fulls: int = 0


async def _read(
    db: AsyncSession,
    legacy: Legacy,
    user: User,
    *,
    include_disputed: bool,
    since: str | None = None,
) -> dict[str, Any]:
    access = await require_knowledge_access(db, legacy_id=legacy.id, user_id=user.id)
    result = await ws.read_world(
        db, access, include_disputed=include_disputed, since=since
    )
    body: dict[str, Any] = json.loads(result.body)
    return body


async def _gather(
    db: AsyncSession, story_id: UUID, legacy: Legacy, rng: random.Random
) -> None:
    """Stubbed extraction: name one to three entities, sometimes with a tie."""
    mentions = []
    for kind, name in rng.sample(_ENTITIES, rng.randint(1, 3)):
        relationship = (
            RelationshipMention("family_of", "relative")
            if kind == "person" and rng.random() < 0.5
            else None
        )
        mentions.append(
            EntityMention(
                kind,
                name,
                role="about" if kind == "person" else "set_at",
                confidence=0.9,
                relationship=relationship,
            )
        )
    await k.replace_story_knowledge(
        db,
        story_id=story_id,
        legacy_id=legacy.id,
        knowledge=StoryKnowledge(entities=mentions, model_id="test-model"),
    )


class _Run:
    def __init__(
        self,
        db: AsyncSession,
        legacy: Legacy,
        owner: User,
        advocate: User,
        admirer: User,
        rng: random.Random,
    ) -> None:
        self.db, self.legacy, self.owner = db, legacy, owner
        self.advocate, self.admirer, self.rng = advocate, admirer, rng
        self.roles = {advocate.id: "advocate", admirer.id: "admirer"}
        self.stories: list[tuple[UUID, User]] = []

    def _writers(self) -> list[User]:
        writers = [self.owner]
        if self.roles[self.advocate.id] == "advocate":
            writers.append(self.advocate)
        return writers

    def _reviewers(self) -> list[User]:
        reviewers = [self.owner]
        for user in (self.advocate, self.admirer):
            if self.roles[user.id] == "advocate":
                reviewers.append(user)
        return reviewers

    async def step(self) -> str:
        rng = self.rng
        ops = ["create"] * 4 + ["role"] * 2 + ["vote"] * 4
        if self.stories:
            ops += ["visibility"] * 3 + ["delete"] * 2 + ["rename"] + ["teller"] * 4
        op = rng.choice(ops)
        if op == "create":
            return await self._create()
        if op == "visibility":
            return await self._visibility()
        if op == "rename":
            return await self._rename()
        if op == "teller":
            return await self._teller()
        if op == "delete":
            return await self._delete()
        if op == "vote":
            return await self._vote()
        return await self._role()

    async def _create(self) -> str:
        author = self.rng.choice(self._writers())
        visibility = self.rng.choice(["public", "private", "private", "personal"])
        created = await story_service.create_story(
            self.db,
            author.id,
            StoryCreate(
                title=f"Story {self.rng.randint(0, 10**6)}",
                content="Body",
                visibility=visibility,
                legacies=[
                    LegacyAssociationCreate(legacy_id=self.legacy.id, role="primary")
                ],
            ),
        )
        await _gather(self.db, created.id, self.legacy, self.rng)
        self.stories.append((created.id, author))
        return f"create {visibility} by {author.name}"

    async def _pick_story(self) -> tuple[UUID, User]:
        return self.rng.choice(self.stories)

    async def _visibility(self) -> str:
        story_id, author = await self._pick_story()
        visibility = self.rng.choice(["public", "private", "personal"])
        await story_service.update_story(
            self.db,
            author.id,
            story_id,
            StoryUpdate(visibility=visibility),
            BackgroundTasks(),
        )
        return f"visibility -> {visibility}"

    async def _rename(self) -> str:
        story_id, author = await self._pick_story()
        await story_service.update_story(
            self.db,
            author.id,
            story_id,
            StoryUpdate(title=f"Renamed {self.rng.randint(0, 10**6)}"),
            BackgroundTasks(),
        )
        return "rename"

    async def _teller(self) -> str:
        """Name a new person, a member or the subject as teller, or clear it."""
        story_id, author = await self._pick_story()
        pick = self.rng.choice(["new", "member", "subject", "clear"])
        choice: TellerChoice | None
        if pick == "new":
            name = self.rng.choice(["Rose Walsh", "Iris Lane", "Tom Ward"])
            choice = NewTellerChoice(kind="new", name=name, confirmation="knows")
        elif pick == "member":
            member = self.rng.choice([self.owner, self.advocate, self.admirer])
            choice = MemberTellerChoice(kind="member", user_id=member.id)
        elif pick == "subject":
            choice = SubjectTellerChoice(
                kind="subject", legacy_id=self.legacy.id, confirmation="deceased"
            )
        else:
            choice = None
        await story_service.update_story(
            self.db,
            author.id,
            story_id,
            StoryUpdate(teller=choice),
            BackgroundTasks(),
        )
        return f"teller -> {pick}"

    async def _delete(self) -> str:
        story_id, author = await self._pick_story()
        await story_service.delete_story(self.db, author.id, story_id)
        self.stories = [s for s in self.stories if s[0] != story_id]
        return "delete"

    async def _vote(self) -> str:
        claims = list(
            (
                await self.db.execute(
                    select(KgClaim.id).where(KgClaim.legacy_id == self.legacy.id)
                )
            ).scalars()
        )
        if not claims:
            return await self._create()
        claim_id = self.rng.choice(claims)
        reviewer = self.rng.choice(self._reviewers())
        vote = self.rng.choice([k.VOTE_CONFIRM, k.VOTE_DISPUTE, k.VOTE_WITHDRAW])
        await k.set_claim_vote(
            self.db, claim_id=claim_id, user_id=reviewer.id, vote=vote
        )
        return f"vote {vote} by {reviewer.name}"

    async def _role(self) -> str:
        target = self.rng.choice([self.advocate, self.admirer])
        new_role = "admirer" if self.roles[target.id] == "advocate" else "advocate"
        await member_service.change_member_role(
            self.db, self.legacy.id, target.id, new_role, self.owner.id
        )
        self.roles[target.id] = new_role
        return f"role {target.name} -> {new_role}"


@pytest.mark.parametrize("seed", SEEDS)
async def test_sync_equals_a_full_snapshot_after_every_write(
    seed: int,
    db_session: AsyncSession,
    test_user: User,
    test_user_2: User,
    test_user_3: User,
    test_legacy: Legacy,
) -> None:
    db_session.add_all(
        [
            LegacyMember(
                legacy_id=test_legacy.id, user_id=test_user_2.id, role="advocate"
            ),
            LegacyMember(
                legacy_id=test_legacy.id, user_id=test_user_3.id, role="admirer"
            ),
        ]
    )
    await db_session.commit()

    run = _Run(
        db_session,
        test_legacy,
        test_user,
        test_user_2,
        test_user_3,
        random.Random(seed),
    )
    observers = [
        Observer(test_user_2, include_disputed=False),
        Observer(test_user_3, include_disputed=False),
        Observer(test_user_2, include_disputed=True),
    ]
    for obs in observers:
        obs.state.apply(
            await _read(
                db_session, test_legacy, obs.user, include_disputed=obs.include_disputed
            )
        )

    for step in range(STEPS):
        description = await run.step()
        for obs in observers:
            where = f"seed={seed} step={step} ({description}) as {obs.user.name}"
            body = await _read(
                db_session,
                test_legacy,
                obs.user,
                include_disputed=obs.include_disputed,
                since=obs.state.cursor,
            )
            obs.deltas += body["mode"] == "delta"
            obs.fulls += body["mode"] == "full"
            obs.state.apply(body)
            assert obs.state.missing == [], where
            assert unresolved_references(obs.state) == [], where

            fresh = await _read(
                db_session, test_legacy, obs.user, include_disputed=obs.include_disputed
            )
            assert obs.state.collections() == view_of(fresh), where

    # The run actually exercised incremental sync.
    assert sum(o.deltas for o in observers) > 0
