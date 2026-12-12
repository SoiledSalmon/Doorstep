"""Scope resident sessions, claim retries, and SOS intents."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "011_resident_claims_sos"
down_revision = "010_incident_route"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("devices", sa.Column("resident_auth_nonce", UUID(as_uuid=True)))
    op.add_column("claim_codes", sa.Column("redeem_intent", UUID(as_uuid=True)))
    op.add_column("incidents", sa.Column("resident_binding_id", UUID(as_uuid=True)))
    op.create_foreign_key("fk_incidents_resident_binding", "incidents", "resident_bindings",
                          ["resident_binding_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_incidents_resident_binding_id", "incidents", ["resident_binding_id"])
    op.create_table(
        "resident_claim_limits",
        sa.Column("scope", sa.String(64), primary_key=True),
        sa.Column("window", sa.BigInteger(), primary_key=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
    )
    op.create_table(
        "sos_receipts",
        sa.Column("binding_id", UUID(as_uuid=True), sa.ForeignKey("resident_bindings.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("intent", UUID(as_uuid=True), primary_key=True),
        sa.Column("incident_id", UUID(as_uuid=True), sa.ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("already_open", sa.Boolean(), nullable=False),
    )


def downgrade():
    op.drop_table("sos_receipts")
    op.drop_table("resident_claim_limits")
    op.drop_index("ix_incidents_resident_binding_id", table_name="incidents")
    op.drop_constraint("fk_incidents_resident_binding", "incidents", type_="foreignkey")
    op.drop_column("incidents", "resident_binding_id")
    op.drop_column("claim_codes", "redeem_intent")
    op.drop_column("devices", "resident_auth_nonce")
