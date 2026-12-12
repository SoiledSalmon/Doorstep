"""Preserve canonical grievance details and provenance."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "014_grievance_metadata"
down_revision = "013_location_shares"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("grievances", sa.Column("report_info", JSONB))


def downgrade():
    op.drop_column("grievances", "report_info")
