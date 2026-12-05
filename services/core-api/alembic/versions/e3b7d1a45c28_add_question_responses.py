"""add question_responses

Revision ID: e3b7d1a45c28
Revises: c6f1a9d37e52
Create Date: 2026-12-05 12:00:00.000000

"""

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "e3b7d1a45c28"
down_revision = "c6f1a9d37e52"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "question_responses",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("legacy_id", sa.UUID(), nullable=False),
        sa.Column("question_key", sa.String(32), nullable=False),
        sa.Column("response", sa.String(20), nullable=False),
        sa.Column("story_id", sa.UUID(), nullable=True),
        sa.Column("conversation_id", sa.UUID(), nullable=True),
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
        sa.CheckConstraint(
            "response IN ('answered', 'put_away')",
            name="ck_question_responses_response",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["legacy_id"], ["legacies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["story_id"], ["stories.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["conversation_id"], ["ai_conversations.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("user_id", "legacy_id", "question_key"),
    )
    # The primary key serves reads by member and legacy. These serve the
    # SET NULL actions when a legacy, story or conversation is deleted.
    op.create_index(
        "ix_question_responses_legacy_id", "question_responses", ["legacy_id"]
    )
    op.create_index(
        "ix_question_responses_story_id", "question_responses", ["story_id"]
    )
    op.create_index(
        "ix_question_responses_conversation_id",
        "question_responses",
        ["conversation_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_question_responses_conversation_id", table_name="question_responses"
    )
    op.drop_index("ix_question_responses_story_id", table_name="question_responses")
    op.drop_index("ix_question_responses_legacy_id", table_name="question_responses")
    op.drop_table("question_responses")
