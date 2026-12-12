"""Store optional service fields, archive history, and enable contract sync operations."""
from alembic import op
import sqlalchemy as sa

revision = "017_service_records"
down_revision = "016_registry_history"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("service_records", sa.Column("archived_at", sa.DateTime(timezone=True)))
    op.alter_column("service_records", "unit_id", nullable=True)
    op.alter_column("service_records", "supply_hours", existing_type=sa.Integer(), type_=sa.Float(), nullable=True)
    op.alter_column("service_records", "quality", nullable=True)
    op.alter_column("service_records", "shared_with_count", nullable=True)
    op.execute("ALTER TYPE syncoptype ADD VALUE IF NOT EXISTS 'service_record.upsert'")
    op.execute("ALTER TYPE syncoptype ADD VALUE IF NOT EXISTS 'service_record.verify'")


def downgrade():
    connection = op.get_bind()
    if connection.scalar(sa.text("""SELECT EXISTS (SELECT 1 FROM service_records WHERE
            archived_at IS NOT NULL OR unit_id IS NULL OR supply_hours IS NULL OR supply_hours <> trunc(supply_hours)
            OR quality IS NULL OR shared_with_count IS NULL)""")):
        raise RuntimeError("Preserve service archives and optional measurements before downgrading.")
    op.alter_column("service_records", "shared_with_count", nullable=False)
    op.alter_column("service_records", "quality", nullable=False)
    op.alter_column("service_records", "supply_hours", existing_type=sa.Float(), type_=sa.Integer(), nullable=False)
    op.alter_column("service_records", "unit_id", nullable=False)
    op.drop_column("service_records", "archived_at")