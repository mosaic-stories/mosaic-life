"""add world change log (world_heads, world_changes)

Revision ID: a4c8e2f61b90
Revises: 7d3e9a41c0b2
Create Date: 2026-11-29 12:00:00.000000

"""

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "a4c8e2f61b90"
down_revision = "7d3e9a41c0b2"
branch_labels = None
depends_on = None

REF_TYPES = ("node", "claim", "story", "user", "legacy", "member", "state")


def upgrade() -> None:
    op.create_table(
        "world_heads",
        sa.Column("legacy_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["legacy_id"], ["legacies.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("legacy_id"),
    )
    op.create_table(
        "world_changes",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("legacy_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(60), nullable=False),
        sa.Column("ref_type", sa.String(20), nullable=False),
        sa.Column("ref_id", sa.UUID(), nullable=True),
        sa.Column("ref_key", sa.String(300), nullable=True),
        sa.Column("audience_user_id", sa.UUID(), nullable=True),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["legacy_id"], ["legacies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["audience_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "ref_type IN (" + ", ".join(f"'{v}'" for v in REF_TYPES) + ")",
            name="ck_world_changes_ref_type",
        ),
    )
    op.create_index(
        "ix_world_changes_legacy_version", "world_changes", ["legacy_id", "version"]
    )


def downgrade() -> None:
    op.drop_index("ix_world_changes_legacy_version", table_name="world_changes")
    op.drop_table("world_changes")
    op.drop_table("world_heads")
