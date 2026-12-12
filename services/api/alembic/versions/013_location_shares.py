"""Store caller location-share receipts."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "013_location_shares"
down_revision = "012_dispatch_assignments"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("location_share_tokens", sa.Column("share_info", JSONB))


def downgrade():
    op.drop_column("location_share_tokens", "share_info")
