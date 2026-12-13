"""add captures, derived texts and the AI usage ledger

``captures`` and ``capture_media`` hold a member's pages on their way to a
draft story; ``derived_texts`` holds text a machine made from a source media
item; ``ai_usage_events`` records what each model call or derivation used. The
capture ``kind`` check allows ``page`` only (``recording-to-story`` extends
it). See the page-to-story OpenSpec change (D5, D7, D8).

Downgrade drops all four tables; captures, derived texts and usage records
are lost.

Revision ID: b4e81c2f9a07
Revises: 6175f597683f
Create Date: 2026-12-06 13:00:00.000000

"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "b4e81c2f9a07"
down_revision = "6175f597683f"
branch_labels = None
depends_on = None

DERIVED_TEXT_KINDS = ("transcription", "transcript", "description")
CAPTURE_KINDS = ("page",)
CAPTURE_STATUSES = ("pending", "working", "waiting", "ready", "failed")
KEY_SOURCES = ("instance",)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def upgrade() -> None:
    op.create_table(
        "derived_texts",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("media_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("language", sa.String(35), nullable=True),
        sa.Column("provider", sa.String(50), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("requested_by_user_id", sa.UUID(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("segments", postgresql.JSONB(none_as_null=True), nullable=True),
        sa.Column("job_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            _in("kind", DERIVED_TEXT_KINDS), name="ck_derived_texts_kind"
        ),
        sa.ForeignKeyConstraint(["media_id"], ["media.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["requested_by_user_id"], ["users.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("media_id", "kind", name="uq_derived_texts_media_kind"),
    )
    op.create_index(
        "ix_derived_texts_requested_by_user_id",
        "derived_texts",
        ["requested_by_user_id"],
    )

    op.create_table(
        "captures",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("legacy_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("status", sa.String(16), server_default="pending", nullable=False),
        sa.Column("story_id", sa.UUID(), nullable=True),
        sa.Column("teller_choice", postgresql.JSONB(none_as_null=True), nullable=True),
        sa.Column("question_id", sa.String(32), nullable=True),
        sa.Column("question_text", sa.Text(), nullable=True),
        sa.Column("job_id", sa.UUID(), nullable=True),
        sa.Column(
            "drafted_by_hand", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(_in("kind", CAPTURE_KINDS), name="ck_captures_kind"),
        sa.CheckConstraint(_in("status", CAPTURE_STATUSES), name="ck_captures_status"),
        sa.ForeignKeyConstraint(["legacy_id"], ["legacies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["story_id"], ["stories.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_captures_user_id", "captures", ["user_id"])
    op.create_index("ix_captures_legacy_id", "captures", ["legacy_id"])
    op.create_index("ix_captures_story_id", "captures", ["story_id"])

    op.create_table(
        "capture_media",
        sa.Column("capture_id", sa.UUID(), nullable=False),
        sa.Column("media_id", sa.UUID(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["capture_id"], ["captures.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["media_id"], ["media.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("capture_id", "media_id"),
    )
    op.create_index("ix_capture_media_media_id", "capture_media", ["media_id"])

    op.create_table(
        "ai_usage_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("legacy_id", sa.UUID(), nullable=True),
        sa.Column("operation", sa.String(64), nullable=False),
        sa.Column("provider", sa.String(50), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("audio_seconds", sa.Numeric(10, 3), nullable=True),
        sa.Column("images", sa.Integer(), nullable=True),
        sa.Column(
            "key_source", sa.String(16), server_default="instance", nullable=False
        ),
        sa.Column("job_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            _in("key_source", KEY_SOURCES), name="ck_ai_usage_events_key_source"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["legacy_id"], ["legacies.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_ai_usage_events_user_id_created_at",
        "ai_usage_events",
        ["user_id", "created_at"],
    )
    op.create_index("ix_ai_usage_events_legacy_id", "ai_usage_events", ["legacy_id"])


def downgrade() -> None:
    op.drop_table("ai_usage_events")
    op.drop_table("capture_media")
    op.drop_table("captures")
    op.drop_table("derived_texts")
