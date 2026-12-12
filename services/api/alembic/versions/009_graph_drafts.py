"""Persist graph copies, removed edges and build failures."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "009_graph_drafts"
down_revision = "008_zone_walks"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("graph_versions", sa.Column("base_version_id", UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_graph_base", "graph_versions", "graph_versions", ["base_version_id"], ["id"], ondelete="SET NULL")
    op.add_column("graph_versions", sa.Column("removed_edge_ids", JSONB, nullable=False, server_default="[]"))
    op.add_column("graph_versions", sa.Column("failure_reason", sa.String(160), nullable=True))


def downgrade():
    op.drop_column("graph_versions", "failure_reason")
    op.drop_column("graph_versions", "removed_edge_ids")
    op.drop_constraint("fk_graph_base", "graph_versions", type_="foreignkey")
    op.drop_column("graph_versions", "base_version_id")
