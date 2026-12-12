"""Persist resolved locations and responder assignment snapshots."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "012_dispatch_assignments"
down_revision = "011_resident_claims_sos"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("incidents", sa.Column("resolved_location", JSONB))
    op.add_column("incidents", sa.Column("route_refusal", sa.String(40)))
    op.add_column("incidents", sa.Column("dispatch_note", sa.Text))
    op.add_column("responder_tokens", sa.Column("assignment", JSONB))
    op.add_column("responder_outcomes", sa.Column("request_hash", sa.String(64)))
    op.add_column("responder_outcomes", sa.Column("intent_id", UUID(as_uuid=True)))


def downgrade():
    op.drop_column("responder_outcomes", "intent_id")
    op.drop_column("responder_outcomes", "request_hash")
    op.drop_column("responder_tokens", "assignment")
    op.drop_column("incidents", "dispatch_note")
    op.drop_column("incidents", "route_refusal")
    op.drop_column("incidents", "resolved_location")
