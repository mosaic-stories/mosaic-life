"""add story teller columns, story_teller_declines and the person ref type

A story gains a teller (a person record) with a confirmation for tellers who
have no account. persons gain created_by_user_id and user_id (one record per
member account). legacies gain the subject discovery opt-in, off for every
existing row. story_teller_declines records a member's removal of their own
name. world_changes accepts the ``person`` ref type. See the story-told-by
OpenSpec change (data model, D1-D6, D9).

Downgrade drops the new columns and table, deletes ``person`` change rows, then
restores the old ref-type constraint. Tellers, confirmations and declines are
lost, and stories fall back to their authors.

Revision ID: d7a3f1c85e62
Revises: b51f7c3a9e24
Create Date: 2026-12-06 09:00:00.000000

"""

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "d7a3f1c85e62"
down_revision = "b51f7c3a9e24"
branch_labels = None
depends_on = None

OLD_REF_TYPES = (
    "node",
    "claim",
    "story",
    "user",
    "legacy",
    "member",
    "state",
    "media",
)
NEW_REF_TYPES = (*OLD_REF_TYPES, "person")
CONSTRAINT = "ck_world_changes_ref_type"


def _check(ref_types: tuple[str, ...]) -> str:
    return "ref_type IN (" + ", ".join(f"'{v}'" for v in ref_types) + ")"


def upgrade() -> None:
    # legacies: subject discovery opt-in, off for existing and new rows.
    op.add_column(
        "legacies",
        sa.Column(
            "subject_discovery_enabled",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )

    # persons: who made the record, and the member it stands for.
    op.add_column(
        "persons",
        sa.Column("created_by_user_id", sa.UUID(), nullable=True),
    )
    op.add_column("persons", sa.Column("user_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        "fk_persons_created_by_user_id_users",
        "persons",
        "users",
        ["created_by_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_persons_user_id_users",
        "persons",
        "users",
        ["user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "uq_persons_user_id",
        "persons",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("user_id IS NOT NULL"),
    )

    # stories: the teller and its confirmation.
    op.add_column("stories", sa.Column("teller_person_id", sa.UUID(), nullable=True))
    op.add_column(
        "stories", sa.Column("teller_confirmation", sa.String(16), nullable=True)
    )
    op.add_column("stories", sa.Column("teller_confirmed_by", sa.UUID(), nullable=True))
    op.add_column(
        "stories",
        sa.Column("teller_confirmed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_stories_teller_person_id_persons",
        "stories",
        "persons",
        ["teller_person_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_stories_teller_confirmed_by_users",
        "stories",
        "users",
        ["teller_confirmed_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_stories_teller_person_id", "stories", ["teller_person_id"])
    op.create_check_constraint(
        "ck_stories_teller_confirmation",
        "stories",
        "teller_confirmation IN ('knows', 'deceased')",
    )

    # A member's removal of their own name from one story.
    op.create_table(
        "story_teller_declines",
        sa.Column("story_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["story_id"], ["stories.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("story_id", "user_id"),
    )

    # world_changes: allow person changes.
    op.drop_constraint(CONSTRAINT, "world_changes", type_="check")
    op.create_check_constraint(CONSTRAINT, "world_changes", _check(NEW_REF_TYPES))

    # notifications: a member is told once per story that they were named, even
    # when a story save and a membership grant race (design D3).
    op.create_index(
        "uq_notifications_story_teller_named",
        "notifications",
        ["user_id", "resource_id"],
        unique=True,
        postgresql_where=sa.text("type = 'story_teller_named'"),
    )


def downgrade() -> None:
    op.drop_index("uq_notifications_story_teller_named", table_name="notifications")

    # The old constraint would reject these rows.
    op.execute("DELETE FROM world_changes WHERE ref_type = 'person'")
    op.drop_constraint(CONSTRAINT, "world_changes", type_="check")
    op.create_check_constraint(CONSTRAINT, "world_changes", _check(OLD_REF_TYPES))

    op.drop_table("story_teller_declines")

    op.drop_constraint("ck_stories_teller_confirmation", "stories", type_="check")
    op.drop_index("ix_stories_teller_person_id", table_name="stories")
    op.drop_constraint(
        "fk_stories_teller_confirmed_by_users", "stories", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_stories_teller_person_id_persons", "stories", type_="foreignkey"
    )
    op.drop_column("stories", "teller_confirmed_at")
    op.drop_column("stories", "teller_confirmed_by")
    op.drop_column("stories", "teller_confirmation")
    op.drop_column("stories", "teller_person_id")

    op.drop_index("uq_persons_user_id", table_name="persons")
    op.drop_constraint("fk_persons_user_id_users", "persons", type_="foreignkey")
    op.drop_constraint(
        "fk_persons_created_by_user_id_users", "persons", type_="foreignkey"
    )
    op.drop_column("persons", "user_id")
    op.drop_column("persons", "created_by_user_id")

    op.drop_column("legacies", "subject_discovery_enabled")
