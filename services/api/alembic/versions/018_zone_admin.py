"""Preserve archived access points for existing walks and routes."""
import sqlalchemy as sa
from alembic import op

revision = "018_zone_admin"
down_revision = "017_service_records"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("zones", sa.Column("updated_at", sa.DateTime(timezone=True)))
    op.add_column("access_points", sa.Column("archived_at", sa.DateTime(timezone=True)))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM access_points WHERE archived_at IS NOT NULL)")):
        raise RuntimeError("Preserve access point archives before downgrading.")
    op.drop_column("access_points", "archived_at")
    op.drop_column("zones", "updated_at")