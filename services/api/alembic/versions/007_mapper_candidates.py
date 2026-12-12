"""Track bootstrap review outcomes and photo-needed flags."""
import sqlalchemy as sa
from alembic import op

revision = "007_mapper_candidates"
down_revision = "006_mapper_zone_scope"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TYPE syncoptype ADD VALUE IF NOT EXISTS 'candidate.confirm'")
    op.execute("ALTER TYPE syncoptype ADD VALUE IF NOT EXISTS 'candidate.reject'")
    op.add_column("structures", sa.Column("bootstrap_outcome", sa.String(20), nullable=True))
    for table in ("structures", "entrances"):
        op.add_column(table, sa.Column("photo_missing", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    op.drop_column("entrances", "photo_missing")
    op.drop_column("structures", "photo_missing")
    op.drop_column("structures", "bootstrap_outcome")
