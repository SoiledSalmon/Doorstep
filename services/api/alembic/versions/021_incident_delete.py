"""Remove incidents from the dispatch queue without losing the record.

Revision ID: 021_incident_delete
Revises: 020_incident_code
"""
from alembic import op
import sqlalchemy as sa

revision = "021_incident_delete"
down_revision = "020_incident_code"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("incidents", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_incidents_deleted_at", "incidents", ["deleted_at"])


def downgrade() -> None:
    op.drop_index("ix_incidents_deleted_at", table_name="incidents")
    op.drop_column("incidents", "deleted_at")
