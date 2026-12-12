"""Persist the walking route selected for each incident."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "010_incident_route"
down_revision = "009_graph_drafts"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("incidents", sa.Column("pinned_route", JSONB, nullable=True))


def downgrade():
    op.drop_column("incidents", "pinned_route")
