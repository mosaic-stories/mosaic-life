"""allow media in world_changes.ref_type

The world change log gains a ``media`` ref type: gallery writes and story
attachments note ``media.created``, ``media.updated`` and ``media.removed``.
Downgrade deletes the ``media`` rows, then restores the old constraint. See the
story-attachments OpenSpec change (D6).

Revision ID: b51f7c3a9e24
Revises: 3924e8482583
Create Date: 2026-12-05 19:00:00.000000

"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "b51f7c3a9e24"
down_revision = "3924e8482583"
branch_labels = None
depends_on = None

OLD_REF_TYPES = ("node", "claim", "story", "user", "legacy", "member", "state")
NEW_REF_TYPES = (*OLD_REF_TYPES, "media")
CONSTRAINT = "ck_world_changes_ref_type"


def _check(ref_types: tuple[str, ...]) -> str:
    return "ref_type IN (" + ", ".join(f"'{v}'" for v in ref_types) + ")"


def upgrade() -> None:
    op.drop_constraint(CONSTRAINT, "world_changes", type_="check")
    op.create_check_constraint(CONSTRAINT, "world_changes", _check(NEW_REF_TYPES))


def downgrade() -> None:
    # The old constraint would reject these rows.
    op.execute("DELETE FROM world_changes WHERE ref_type = 'media'")
    op.drop_constraint(CONSTRAINT, "world_changes", type_="check")
    op.create_check_constraint(CONSTRAINT, "world_changes", _check(OLD_REF_TYPES))
