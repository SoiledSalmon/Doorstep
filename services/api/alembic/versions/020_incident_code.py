"""Give every incident a short job code.

The code is what a resident reads out on the phone and what a responder types
to open their job, so it has to be short, unambiguous and unique.
"""
import sqlalchemy as sa
from alembic import op

revision = "020_incident_code"
down_revision = "019_drop_reviewer"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("incidents", sa.Column("public_code", sa.String(12), nullable=True))
    # Backfill deterministically so existing rows get a stable code.
    op.execute("""
        UPDATE incidents
        SET public_code = upper(substr(md5(id::text), 1, 6))
        WHERE public_code IS NULL
    """)
    op.create_index("ix_incidents_public_code", "incidents", ["public_code"], unique=True)


def downgrade():
    op.drop_index("ix_incidents_public_code", table_name="incidents")
    op.drop_column("incidents", "public_code")
