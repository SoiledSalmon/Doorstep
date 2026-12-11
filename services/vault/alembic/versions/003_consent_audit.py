"""Preserve consent decisions after deletion of identity."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "003_consent_audit"
down_revision = "002_optional_persona_name"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "consent_audit",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("actor_kind", sa.String(30), nullable=False),
        sa.Column("actor_id", UUID(as_uuid=True), nullable=False),
        sa.Column("unit_ref", UUID(as_uuid=True), nullable=False),
        sa.Column("persona_ref", UUID(as_uuid=True), nullable=False),
        sa.Column("scopes", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade():
    op.drop_table("consent_audit")
