"""Record pending consent counts without storing consent contents."""
from alembic import op
import sqlalchemy as sa

revision = "003_device_pending"
down_revision = "002_live_tickets"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("devices", sa.Column("pending_consents_count", sa.Integer(), server_default="0", nullable=False))
    op.add_column("devices", sa.Column("pending_reported_at", sa.DateTime(timezone=True)))


def downgrade():
    op.drop_column("devices", "pending_reported_at")
    op.drop_column("devices", "pending_consents_count")
