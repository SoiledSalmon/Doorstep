"""Allow verification of unmapped zone cells and retain imagery run receipts."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "015_imagery_cells"
down_revision = "014_grievance_metadata"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("tasks", sa.Column("zone_id", UUID(as_uuid=True), sa.ForeignKey("zones.id", ondelete="CASCADE")))
    op.create_index("ix_tasks_zone_id", "tasks", ["zone_id"])
    op.alter_column("tasks", "structure_id", existing_type=UUID(as_uuid=True), nullable=True)
    op.create_check_constraint("ck_task_zone_or_structure", "tasks", "zone_id IS NOT NULL OR structure_id IS NOT NULL")
    op.add_column("imagery_runs", sa.Column("zone_id", UUID(as_uuid=True), sa.ForeignKey("zones.id", ondelete="CASCADE")))
    op.create_index("ix_imagery_runs_zone_id", "imagery_runs", ["zone_id"])
    op.add_column("imagery_runs", sa.Column("import_receipt", JSONB))


def downgrade():
    connection = op.get_bind()
    if connection.scalar(sa.text("SELECT EXISTS (SELECT 1 FROM tasks WHERE structure_id IS NULL)")):
        raise RuntimeError("Zone-only tasks must be preserved before downgrading.")
    if connection.scalar(sa.text("SELECT EXISTS (SELECT 1 FROM imagery_runs WHERE import_receipt IS NOT NULL)")):
        raise RuntimeError("Imagery receipts must be preserved before downgrading.")
    op.drop_column("imagery_runs", "import_receipt")
    op.drop_index("ix_imagery_runs_zone_id", table_name="imagery_runs")
    op.drop_column("imagery_runs", "zone_id")
    op.drop_constraint("ck_task_zone_or_structure", "tasks", type_="check")
    op.alter_column("tasks", "structure_id", existing_type=UUID(as_uuid=True), nullable=False)
    op.drop_index("ix_tasks_zone_id", table_name="tasks")
    op.drop_column("tasks", "zone_id")
