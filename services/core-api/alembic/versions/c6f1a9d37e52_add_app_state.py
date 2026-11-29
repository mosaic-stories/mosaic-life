"""add app state (app_registrations, app_state)

Revision ID: c6f1a9d37e52
Revises: a4c8e2f61b90
Create Date: 2026-11-29 15:00:00.000000

"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "c6f1a9d37e52"
down_revision = "a4c8e2f61b90"
branch_labels = None
depends_on = None


def upgrade() -> None:
    registrations = op.create_table(
        "app_registrations",
        sa.Column("id", sa.String(64), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.bulk_insert(registrations, [{"id": "web", "name": "Mosaic Life web app"}])
    op.create_table(
        "app_state",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("app_id", sa.String(64), nullable=False),
        sa.Column("legacy_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=True),
        sa.Column("key", sa.String(200), nullable=False),
        sa.Column("value", postgresql.JSONB(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("updated_by_user_id", sa.UUID(), nullable=True),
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
        sa.ForeignKeyConstraint(["app_id"], ["app_registrations.id"]),
        sa.ForeignKeyConstraint(["legacy_id"], ["legacies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"], ["users.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_app_state_shared",
        "app_state",
        ["app_id", "legacy_id", "key"],
        unique=True,
        postgresql_where=sa.text("user_id IS NULL"),
    )
    op.create_index(
        "uq_app_state_private",
        "app_state",
        ["app_id", "legacy_id", "user_id", "key"],
        unique=True,
        postgresql_where=sa.text("user_id IS NOT NULL"),
    )
    # Deleting a member's account cascades through user_id; a legacy through legacy_id.
    op.create_index("ix_app_state_user_id", "app_state", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_app_state_user_id", table_name="app_state")
    op.drop_index("uq_app_state_private", table_name="app_state")
    op.drop_index("uq_app_state_shared", table_name="app_state")
    op.drop_table("app_state")
    op.drop_table("app_registrations")
