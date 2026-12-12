"""Store the contract operation for mapper entrance upserts."""
from alembic import op

revision = "004_entrance_upsert"
down_revision = "003_device_pending"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TYPE syncoptype ADD VALUE IF NOT EXISTS 'entrance.upsert'")


def downgrade():
    op.execute("UPDATE sync_operations SET op_type = 'entrance.update' WHERE op_type = 'entrance.upsert'")
