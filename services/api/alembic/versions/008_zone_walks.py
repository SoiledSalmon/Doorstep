"""Store zone-level walks and their capture times independently of buildings."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = "008_zone_walks"
down_revision = "007_mapper_candidates"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("traces", sa.Column("zone_id", UUID(as_uuid=True), nullable=True))
    op.execute("UPDATE traces SET zone_id = s.zone_id FROM structures s WHERE traces.structure_id = s.id")
    op.alter_column("traces", "zone_id", nullable=False)
    op.alter_column("traces", "structure_id", nullable=True)
    op.create_foreign_key("fk_traces_zone", "traces", "zones", ["zone_id"], ["id"], ondelete="CASCADE")
    op.create_index("ix_traces_zone_id", "traces", ["zone_id"])
    op.add_column("traces", sa.Column("purpose", sa.String(20), nullable=False, server_default="walk"))
    op.add_column("traces", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("traces", sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("traces", sa.Column("complete", sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade():
    # A zone walk has no required structure; refuse to discard new walks on downgrade.
    op.alter_column("traces", "structure_id", nullable=False)
    for col in ("complete", "ended_at", "started_at", "purpose"):
        op.drop_column("traces", col)
    op.drop_index("ix_traces_zone_id", table_name="traces")
    op.drop_constraint("fk_traces_zone", "traces", type_="foreignkey")
    op.drop_column("traces", "zone_id")
