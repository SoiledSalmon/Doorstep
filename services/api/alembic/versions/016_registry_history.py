"""Preserve field edits and reviewer decisions."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "016_registry_history"
down_revision = "015_imagery_cells"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "structure_field_edits",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("structure_id", UUID(as_uuid=True), sa.ForeignKey("structures.id", ondelete="CASCADE"), nullable=False),
        sa.Column("original_id", UUID(as_uuid=True), nullable=False),
        sa.Column("field", sa.String(32), nullable=False),
        sa.Column("value", JSONB),
        sa.Column("previous", JSONB),
        sa.Column("actor", JSONB, nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True)),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("edit_version", sa.BigInteger),
        sa.Column("outcome", sa.String(24), nullable=False),
        sa.Column("review_kind", sa.String(24)),
        sa.Column("decision", sa.String(24)),
    )
    op.create_index("ix_structure_field_edits_structure_id", "structure_field_edits", ["structure_id"])
    op.create_index("ix_structure_field_edits_review_kind", "structure_field_edits", ["review_kind"])


def downgrade():
    connection = op.get_bind()
    if connection.scalar(sa.text("SELECT EXISTS (SELECT 1 FROM structure_field_edits)")):
        raise RuntimeError("Preserve structure edit history before downgrading.")
    op.drop_table("structure_field_edits")