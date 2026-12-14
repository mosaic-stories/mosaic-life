"""Schemas for the World API snapshot (``world-api-foundation`` design D3).

``GET /api/world/v1/legacies/{legacy_id}/world`` returns flat collections that
refer to each other by identifier. An edge is a claim whose object is an entity,
so there is no separate edge list. Everything is already filtered for the caller:
nothing here reveals an item the caller cannot see, and no count of hidden items
is ever included.

``WorldView`` is the part of the response that depends only on what the caller
can see (it is what the entity tag digests); ``WorldSnapshot`` adds the request
bookkeeping (``mode``, ``cursor`` and, for incremental sync, ``present``).
Enumerations and field names are shared with ``app.schemas.knowledge``.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID

from .multipart import Consent
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from .knowledge import (
    ClaimSourceKind,
    ClaimStatus,
    EvidenceRole,
    MarkValue,
    NodeType,
)
from .teller import TellerChoice

if TYPE_CHECKING:
    from ..models.media import Media
    from ..models.story_attachment import StoryAttachment

SnapshotMode = Literal["full", "delta"]
StoryVisibility = Literal["public", "private", "personal"]
StoryStatus = Literal["draft", "published"]
# Roles that can be members of a legacy and so appear in ``viewer.role``.
MemberRole = Literal["creator", "admin", "advocate", "admirer"]


class WorldLegacy(BaseModel):
    id: UUID
    name: str
    subject_node_id: UUID | None = Field(
        default=None,
        description="The legacy's own entity. Null until a visible claim refers to it.",
    )


class WorldViewer(BaseModel):
    role: MemberRole
    can_review: bool = Field(
        description="Whether the caller may confirm or dispute claims (advocate+)."
    )


class WorldNode(BaseModel):
    id: UUID
    type: NodeType
    name: str
    created_at: datetime


class WorldClaimSource(BaseModel):
    """What asserted a claim, and when."""

    kind: ClaimSourceKind
    model_id: str | None = None
    confidence: float | None = None
    asserted_at: datetime
    asserted_by: UUID | None = Field(
        default=None, description="Asserting member; resolves in `users`."
    )


class WorldEvidence(BaseModel):
    story_id: UUID = Field(description="A story the caller can read; in `stories`.")
    role: EvidenceRole


class WorldClaim(BaseModel):
    """One fact about an entity. Either an edge (`object_node_id`) or a value."""

    id: UUID
    subject_node_id: UUID
    predicate: str
    object_node_id: UUID | None = None
    object_value: str | None = None
    qualifier: str | None = None
    status: ClaimStatus
    source: WorldClaimSource
    evidence: list[WorldEvidence] = Field(
        description="Only stories the caller can read; never empty."
    )
    confirmed_by: list[UUID] = Field(
        default_factory=list,
        description="Members whose confirm marks stand (confirmed claims only).",
    )
    my_mark: MarkValue | None = None


# --- Media and story attachments (``story-attachments`` design D2, D5) ---

AttachmentRole = Literal["source", "illustration"]


class SpanRange(BaseModel):
    """A span of a recording or video, in milliseconds."""

    model_config = ConfigDict(extra="forbid")

    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)

    @model_validator(mode="after")
    def _start_before_end(self) -> "SpanRange":
        if self.start_ms >= self.end_ms:
            raise ValueError("start_ms must be before end_ms")
        return self


class PageRange(BaseModel):
    """One page of a document, counted from 1."""

    model_config = ConfigDict(extra="forbid")

    page: int = Field(ge=1)


# The two shapes have disjoint required fields and forbid extras, so a body
# that mixes them (or carries anything else) matches neither and is rejected.
AttachmentRange = SpanRange | PageRange

_RANGE_ADAPTER: TypeAdapter[SpanRange | PageRange | None] = TypeAdapter(
    AttachmentRange | None
)


def parse_attachment_range(raw: Any) -> SpanRange | PageRange | None:
    """Validate a stored or supplied range (raises ``ValidationError``)."""
    return _RANGE_ADAPTER.validate_python(raw)


def media_content_path(legacy_id: UUID, media_id: UUID) -> str:
    """The stable content address of a media item, never a signed URL."""
    return f"/api/world/v1/legacies/{legacy_id}/media/{media_id}/content"


class WorldMedia(BaseModel):
    """A media item the caller can read, as seen through one legacy."""

    id: UUID
    owner_id: UUID = Field(description="Uploading member; resolves in `users`.")
    content_type: str
    filename: str
    size_bytes: int
    duration_ms: int | None = None
    caption: str | None = None
    date_taken: str | None = None
    location: str | None = None
    era: str | None = None
    in_gallery: bool = Field(
        description="Whether the item is in this legacy's gallery."
    )
    content_path: str = Field(
        description="Stable address of the content. Fetch it to be redirected "
        "to a short-lived signed URL; it is never itself signed."
    )
    preparing: bool = Field(
        default=False,
        description="True only for the uploader, while a new image is still "
        "being prepared and is held back from other members. False for "
        "everyone else, and once the image is prepared.",
    )
    created_at: datetime


class WorldMediaSuggestions(BaseModel):
    """What the file said about itself, offered to its uploader alone."""

    taken_on: date | None = Field(
        default=None, description="The date the file records, as `YYYY-MM-DD`."
    )
    place: str | None = Field(
        default=None, description="A town-level place name. Never coordinates."
    )


DescriptionStatus = Literal["none", "queued", "waiting", "ready", "failed"]


class WorldMediaDetail(WorldMedia):
    """One media item as `getMedia` returns it.

    `preparation_failed` and `suggestions` are for the uploader only; for any
    other caller `preparation_failed` is false and `suggestions` is absent.
    """

    preparation_failed: bool = Field(
        default=False,
        description="True only for the uploader, when preparing the image "
        "failed. The image stays with the uploader, who may retry or remove it.",
    )
    suggestions: WorldMediaSuggestions | None = Field(
        default=None,
        description="Uploader only, and only while a suggestion is unused and "
        "undismissed. Absent for every other caller.",
    )
    description_status: DescriptionStatus = Field(
        default="none",
        description="State of the photo's automatic description, the same for "
        "every caller who can read the photo: `none`, `queued`, `waiting` (no "
        "provider is available yet), `ready` (read it with `listDerivedTexts`) "
        "or `failed`.",
    )
    can_describe: bool = Field(
        default=False,
        description="For the caller: they may ask for a description now. False "
        "for an admirer, when a description exists or is queued or waiting, and "
        "while the photo is not yet prepared.",
    )
    can_remove_description: bool = Field(
        default=False,
        description="For the caller: a description exists and they asked for it "
        "or own the photo.",
    )


class WorldMediaDescriptionState(BaseModel):
    """What `requestMediaDescription` answers: the state after the request."""

    description_status: DescriptionStatus


class WorldMediaDetailsUpdate(BaseModel):
    """Body of `updateMediaDetails`. Only the fields sent are changed.

    Using a suggestion is one call: send the value as `date_taken` or
    `location` and name the suggestion in `dismiss`. `null` clears a field.
    """

    caption: str | None = Field(default=None, max_length=2000)
    date_taken: str | None = Field(default=None, max_length=100)
    location: str | None = Field(default=None, max_length=255)
    dismiss: list[Literal["taken_on", "place"]] = Field(
        default_factory=list,
        max_length=2,
        description="Suggestions to remove for good. Uploader only (403).",
    )


def world_media(
    media: "Media",
    legacy_id: UUID,
    *,
    in_gallery: bool,
    viewer_id: UUID | None = None,
) -> WorldMedia:
    """Build a :class:`WorldMedia` for *media* as seen through *legacy_id*.

    ``viewer_id`` is the caller: ``preparing`` is true only for the uploader.
    """
    return WorldMedia(
        id=media.id,
        owner_id=media.owner_id,
        content_type=media.content_type,
        filename=media.filename,
        size_bytes=media.size_bytes,
        duration_ms=media.duration_ms,
        caption=media.caption,
        date_taken=media.date_taken,
        location=media.location,
        era=media.era,
        in_gallery=in_gallery,
        content_path=media_content_path(legacy_id, media.id),
        preparing=media_preparing(media, viewer_id),
        created_at=media.created_at,
    )


def media_preparing(media: "Media", viewer_id: UUID | None) -> bool:
    """Whether the viewer is the uploader of a confirmed, held-back image."""
    return (
        viewer_id is not None
        and media.owner_id == viewer_id
        and media.confirmed_at is not None
        and media.prepared_at is None
    )


class AttachmentWrite(BaseModel):
    """Body of ``attachMedia``. Attaching again updates the attachment."""

    role: AttachmentRole
    position: int | None = Field(
        default=None,
        ge=0,
        description="0-based. Omit to append after the story's last attachment.",
    )
    range: AttachmentRange | None = None


class WorldAttachment(BaseModel):
    """One media item on a story."""

    media_id: UUID = Field(description="Resolves in `media`.")
    role: AttachmentRole
    position: int
    range: AttachmentRange | None = None


class WorldAttachmentWithMedia(BaseModel):
    """One attachment with its media item, as `listStoryAttachments` returns it."""

    media: WorldMedia
    role: AttachmentRole
    position: int
    range: AttachmentRange | None = None


class WorldAttachmentList(BaseModel):
    attachments: list[WorldAttachmentWithMedia]


def world_attachment(row: "StoryAttachment") -> WorldAttachment:
    """Build a :class:`WorldAttachment` from a stored row."""
    return WorldAttachment(
        media_id=row.media_id,
        role=row.role,  # type: ignore[arg-type]
        position=row.position,
        range=parse_attachment_range(row.range),
    )


class WorldStory(BaseModel):
    id: UUID
    title: str
    author_id: UUID
    visibility: StoryVisibility
    status: StoryStatus
    created_at: datetime
    attachments: list[WorldAttachment] = Field(
        default_factory=list,
        description="Media on the story, by position then media id. Only media "
        "the caller can read; each resolves in `media`.",
    )
    teller_person_id: UUID | None = Field(
        default=None,
        description="Who told the story; resolves in `people`. Null when the "
        "author told it.",
    )


class WorldUser(BaseModel):
    id: UUID
    name: str


# ``subject``: the legacy's subject; ``member``: a person linked to an account;
# ``person``: a person without an account (``story-told-by`` design D9).
PersonKind = Literal["subject", "member", "person"]


class WorldPerson(BaseModel):
    """A person a returned story names as its teller."""

    id: UUID = Field(description="The person record's identifier.")
    name: str = Field(
        description="Display name: the legacy's name for its subject, the "
        "member's current name for a linked person, else the recorded name."
    )
    kind: PersonKind
    user_id: UUID | None = Field(
        default=None,
        description="The linked account, for a member (or a subject who has "
        "one); resolves in `users`.",
    )


class WorldVisiblePerson(BaseModel):
    """A person the caller may name as a story's teller (``listPeople``)."""

    kind: PersonKind = Field(
        description="`subject` for the legacy's subject, `member` for a "
        "non-pending member, `person` for a person without an account."
    )
    person_id: UUID | None = Field(
        default=None,
        description="The person record. Always set for `subject` and `person`; "
        "set for a `member` once they have a record.",
    )
    user_id: UUID | None = Field(
        default=None,
        description="The linked account. Always set for a `member`; set for a "
        "`subject` who has one.",
    )
    name: str = Field(
        description="Display name: the legacy's name for its subject, the "
        "member's current name, else the recorded name."
    )


class WorldPeople(BaseModel):
    """The people a caller may see and name in one legacy."""

    people: list[WorldVisiblePerson] = Field(
        description="By name (case-insensitive), then identifier. Empty for "
        "members below `advocate`."
    )


class WorldView(BaseModel):
    """What the caller can see of one legacy's world, independent of the request.

    Collections are in a fixed order (nodes by name then id, claims, stories
    and media by creation time then id, people and users by name then id) so
    identical views serialize to identical bytes.
    """

    legacy: WorldLegacy
    viewer: WorldViewer
    nodes: list[WorldNode]
    claims: list[WorldClaim]
    stories: list[WorldStory]
    media: list[WorldMedia] = Field(
        description="Media the caller can read that is in this legacy's gallery "
        "or attached to a story above."
    )
    people: list[WorldPerson] = Field(
        description="The tellers of the stories above, and no one else."
    )
    users: list[WorldUser] = Field(
        description="Every user any item above refers to, by id and name."
    )


class WorldPresent(BaseModel):
    """Identifiers of everything the caller can currently see (delta only)."""

    nodes: list[UUID]
    claims: list[UUID]
    stories: list[UUID]
    media: list[UUID]
    people: list[UUID]
    users: list[UUID]


class WorldSnapshot(WorldView):
    """The snapshot response."""

    mode: SnapshotMode = Field(
        description="`full`: replace local state. `delta`: apply changes to it."
    )
    cursor: str = Field(description="The caller's position; opaque, send back as-is.")
    present: WorldPresent | None = Field(
        default=None,
        description="Delta only: identifiers currently visible to the caller. "
        "Null on a full snapshot.",
    )


class WorldWaitingDetail(BaseModel):
    """A gathered detail no member has reviewed yet."""

    id: UUID
    type: NodeType
    name: str


class WorldWaitingDetails(BaseModel):
    count: int = Field(
        description="Details whose identity claim is still `proposed` for the caller."
    )
    newest_at: datetime | None = Field(
        default=None,
        description="When the newest waiting detail was gathered; null when none.",
    )
    sample: list[WorldWaitingDetail] = Field(
        max_length=3,
        description="Up to three waiting details, most recently gathered first, "
        "then by name.",
    )


class WorldWaiting(BaseModel):
    """What waits for the caller in one legacy (experimental)."""

    viewer: WorldViewer
    details: WorldWaitingDetails


class WorldQuestionGap(BaseModel):
    """Why a gap question was asked: the rule, what it concerns, a reason."""

    rule: str = Field(
        description="The house-lens rule that found the gap: `no_home`, "
        "`home_thin`, `object_untold`, `photo_untold` or `no_objects`."
    )
    node_id: UUID | None = Field(
        default=None,
        description="The entity the question concerns, when the rule names one. "
        "Always an entity in the caller's own view.",
    )
    media_id: UUID | None = Field(
        default=None,
        description="The photo the question concerns, for `photo_untold` only; "
        "null otherwise. Always a gallery photo in the caller's own view "
        "(resolves in the snapshot's `media`).",
    )
    reason: str = Field(
        description="A written sentence saying why the question is asked, for "
        "surfaces to show as provenance."
    )


class WorldQuestion(BaseModel):
    """One open question for the caller (experimental)."""

    id: str = Field(
        description="Stable identifier: the same for every member while the gap or "
        "starter exists, and it does not reveal the entity or photo."
    )
    lens: Literal["house"] | None = Field(
        default=None, description="The question's lens; null for a starter with none."
    )
    kind: Literal["gap", "starter"] = Field(
        description="`gap` when a rule found it in the caller's view, `starter` for "
        "a written question."
    )
    text: str
    gap: WorldQuestionGap | None = Field(
        default=None, description="Present for a gap question only."
    )
    answer_with: list[Literal["story", "conversation", "recording"]] = Field(
        description="The ways the question can be answered: all three, except "
        "`story` and `recording` only for a `photo_untold` question."
    )


class WorldQuestions(BaseModel):
    """The caller's open questions for one legacy (experimental)."""

    viewer: WorldViewer
    questions: list[WorldQuestion]
    has_more: bool = Field(
        description="Whether more questions exist beyond `limit`. Never a count."
    )


class WorldQuestionResponseWrite(BaseModel):
    """The caller's reply to one question (experimental)."""

    response: Literal["answered", "put_away"] = Field(
        description="`answered` hides the question from the caller for good; "
        "`put_away` hides it for 30 days."
    )
    story_id: UUID | None = Field(
        default=None,
        description="The story the caller wrote for this question. It must be the "
        "caller's own story in this legacy.",
    )


class WorldQuestionResponseRecord(BaseModel):
    """The reply that is now recorded (experimental)."""

    question_id: str
    response: Literal["answered", "put_away"]
    story_id: UUID | None = None
    conversation_id: UUID | None = None
    updated_at: datetime


class WorldQuestionConversation(BaseModel):
    """The biographer conversation started from a question (experimental)."""

    conversation_id: UUID = Field(
        description="A biographer conversation for the legacy whose first message is "
        "the question. Open the AI chat on it with seed mode `question` so the "
        "biographer's opening streams."
    )


class WorldMediaUploadRequest(BaseModel):
    """Body of ``createMediaUpload``.

    Image uploads ignore recording-specific fields.
    """

    consent: Consent | None = None

    @model_validator(mode="before")
    @classmethod
    def image_fields(cls, data: object) -> object:
        if isinstance(data, dict) and str(
            data.get("content_type", "")
        ).lower().strip().startswith("image/"):
            return {**data, "consent": None}
        return data

    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=1, max_length=100)
    size_bytes: int = Field(gt=0)
    gallery: bool = Field(
        default=False,
        description="Add the item to this legacy's gallery when confirmed. "
        "Leave false for a photo that belongs to a story only.",
    )


class WorldMediaUpload(BaseModel):
    """An upload the client may now PUT to, then confirm."""

    media_id: UUID
    upload_url: str = Field(
        description="Presigned address. PUT the file here with `upload_headers`."
    )
    upload_headers: dict[str, str] = Field(
        description="Headers the PUT must carry, exactly."
    )
    expires_at: datetime = Field(description="When `upload_url` stops working.")


# --- Audience preview (``story-attachments`` design D1 owner decision, D5) ---

AudienceVia = Literal["story_legacy", "link"]


class WorldAudienceLegacy(BaseModel):
    """One legacy whose members could read the story."""

    legacy_id: UUID
    legacy_name: str
    via: AudienceVia = Field(
        description="`story_legacy`: the story is shared with this legacy. "
        "`link`: an active legacy link grants it the story."
    )
    via_legacy_id: UUID | None = Field(
        default=None,
        description="For `link`: the story's legacy whose link grants access.",
    )
    member_count: int = Field(description="Active members, the author included.")


class WorldAudienceGalleryLegacy(BaseModel):
    """A legacy whose gallery already holds a file."""

    legacy_id: UUID
    legacy_name: str


class WorldAudienceFile(BaseModel):
    """A whole file the story opens to its audience."""

    media_id: UUID
    filename: str
    content_type: str
    role: AttachmentRole
    in_gallery: bool = Field(description="Whether any legacy's gallery holds it.")
    gallery_audiences: list[WorldAudienceGalleryLegacy] = Field(
        description="Legacies whose members can already open the file through "
        "their gallery, whatever happens to the story."
    )
    owned_by_other: bool = Field(
        default=False,
        description="True when the story's author does not own the file: "
        "another member's gallery photo. Attaching it grants nothing, so only "
        "the members of `gallery_audiences` can see it on the story.",
    )


class WorldAudienceDerivedText(BaseModel):
    """Text made from a file (transcript, page text). Filled by a later change."""

    media_id: UUID | None = None
    kind: str


class WorldStoryAudience(BaseModel):
    """Who could read a story and its files, from the current grants."""

    story_id: UUID
    visibility: StoryVisibility = Field(description="The visibility previewed.")
    legacy_ids: list[UUID] = Field(description="The story legacies previewed.")
    draft: bool = Field(
        description="Only the author reads a draft. The audiences apply once "
        "it is published."
    )
    captured: bool = Field(
        description="The story is a capture, so it cannot be made public."
    )
    public: bool = Field(description="Anyone can read it, signed in or not.")
    only_you: bool = Field(
        description="Nobody but the author can read the story or its files "
        "through it, in the previewed state."
    )
    audiences: list[WorldAudienceLegacy]
    files: list[WorldAudienceFile]
    derived_text: list[WorldAudienceDerivedText]
    audience_version: str = Field(
        description="Digest of the effective audience. Send it back as "
        "`confirmed_audience` when sharing; a changed audience answers 409."
    )


# --- Captures (``page-to-story`` design D7, Contract) ---

CaptureKind = Literal["page", "recording"]
CaptureStatus = Literal["pending", "working", "waiting", "ready", "failed"]
CAPTURE_MAX_PAGES = 10


class WorldCaptureCreate(BaseModel):
    """Body of ``createCapture``.

    Fields a later change adds (other kinds' media rules) are ignored, not
    rejected, so a client written against a newer contract still works.
    """

    kind: Literal["page"]
    media_ids: list[UUID] = Field(
        min_length=1,
        max_length=CAPTURE_MAX_PAGES,
        description="One to ten confirmed, private page images the caller uploaded "
        "to this legacy, in reading order. Each may appear once.",
    )
    teller: TellerChoice | None = Field(
        default=None,
        description="Who told the story: the same choice a story takes. Checked "
        "here and applied when the draft is made. Omit or send null for the "
        "author.",
    )
    question_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=32,
        description="One of the caller's open questions in this legacy. The draft "
        "begins with it as a quote and records it as answered.",
    )

    @model_validator(mode="after")
    def _pages_are_unique(self) -> "WorldCaptureCreate":
        if len(set(self.media_ids)) != len(self.media_ids):
            raise ValueError("media_ids must not repeat a page")
        return self


class RecordingTeller(BaseModel):
    """A new recorded teller takes confirmation from the source."""

    kind: Literal["new"]
    name: str = Field(min_length=1, max_length=200, pattern=r"\S")


class RecordingCaptureCreate(BaseModel):
    kind: Literal["recording"]
    media_id: UUID
    question_id: str | None = Field(None, min_length=1, max_length=32)
    teller: TellerChoice | RecordingTeller | None = None
    illustrations: list[UUID] = Field(
        default_factory=list,
        max_length=10,
        description="Photos for the draft, in order. Each is one the member may "
        "attach to a story in this legacy as an illustration, checked now. The "
        "draft attaches those that still pass after the recording.",
    )

    @model_validator(mode="after")
    def _illustrations_are_unique(self) -> "RecordingCaptureCreate":
        if len(set(self.illustrations)) != len(self.illustrations):
            raise ValueError("illustrations must not repeat a photo")
        return self


class TranscriptState(BaseModel):
    status: Literal["pending", "made", "failed", "unavailable"]
    reason: str | None = None


class WorldCapturePage(BaseModel):
    media_id: UUID
    position: int = Field(description="0-based reading order.")


class WorldCapture(BaseModel):
    """A member's capture and where it has got to. It carries no error text."""

    id: UUID
    kind: CaptureKind
    status: CaptureStatus = Field(
        description="`pending` until a worker picks it up, `working`, `waiting` "
        "while reading is unavailable, `ready` once the draft exists and `failed` "
        "when the page could not be read."
    )
    transcript: TranscriptState | None = None
    pages: list[WorldCapturePage]
    story_id: UUID | None = Field(
        description="The draft this capture made, once `ready`."
    )
    question_id: str | None = Field(
        description="The question this capture answers, if any."
    )
    waiting_reason: Literal["no_provider"] | None = Field(
        description="Why a `waiting` capture waits: `no_provider` means reading "
        "is not available right now. Null otherwise."
    )
    can_write_myself: bool = Field(
        description="The member may turn the pages into a draft by hand "
        "(`draftCapture`): the capture is `waiting` or `failed`."
    )
    can_retry: bool = Field(
        description="The member may try reading again (`retryCapture`): the "
        "capture is `failed`."
    )
    created_at: datetime
    updated_at: datetime


class WorldCaptureList(BaseModel):
    """The caller's captures in one legacy, newest first."""

    captures: list[WorldCapture]
