"""Pydantic schemas for a story's teller (``story-told-by`` design D4, D7).

``TellerChoice`` is what the author sends in ``StoryCreate``/``StoryUpdate``
(and what captures pass when they preset a draft's teller). ``None`` in place
of a choice clears the teller. ``TellerResponse`` is the ``teller`` object on
story responses.
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

TellerConfirmation = Literal["knows", "deceased"]
"""The author's confirmation for a teller without an account: the person knows
their words are kept here, or the person has died."""

TellerKind = Literal["subject", "member", "person"]
"""How a teller relates to the story: a legacy's subject, a member, or a
person without an account."""


class _Choice(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SubjectTellerChoice(_Choice):
    """The subject of one of the story's legacies."""

    kind: Literal["subject"]
    legacy_id: UUID
    confirmation: TellerConfirmation | None = Field(
        default=None,
        description="Required when the subject has no account",
    )


class MemberTellerChoice(_Choice):
    """A non-pending member of one of the story's legacies."""

    kind: Literal["member"]
    user_id: UUID


class PersonTellerChoice(_Choice):
    """An existing person the author can see in one of the story's legacies."""

    kind: Literal["person"]
    person_id: UUID
    confirmation: TellerConfirmation | None = Field(
        default=None,
        description="Required when the person has no account",
    )


class NewTellerChoice(_Choice):
    """A new person without an account, created by the author."""

    kind: Literal["new"]
    name: str = Field(..., min_length=1, max_length=200)
    confirmation: TellerConfirmation

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        name = value.strip()
        if not name:
            raise ValueError("Name must not be blank")
        return name


TellerChoice = Annotated[
    SubjectTellerChoice | MemberTellerChoice | PersonTellerChoice | NewTellerChoice,
    Field(discriminator="kind"),
]
"""One teller choice. Use ``TellerChoice | None`` for a field where ``None``
clears the teller."""


class TellerResponse(BaseModel):
    """The ``teller`` object on a story.

    ``confirmation``, ``confirmed_by`` and ``confirmed_at`` are returned only
    to the story's author.
    """

    person_id: UUID
    kind: TellerKind
    name: str
    user_id: UUID | None = None
    username: str | None = None
    confirmation: TellerConfirmation | None = None
    confirmed_by: UUID | None = None
    confirmed_at: datetime | None = None
