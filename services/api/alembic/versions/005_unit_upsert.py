"""Add the stable mapper unit-upsert operation."""
from alembic import op

revision = "005_unit_upsert"
down_revision = "004_entrance_upsert"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TYPE syncoptype ADD VALUE IF NOT EXISTS 'unit.upsert'")


def downgrade():
    # PostgreSQL enum labels are append-only. Preserve historical operation receipts.
    pass
