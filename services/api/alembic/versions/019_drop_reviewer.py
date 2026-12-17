"""Fold the reviewer seat into admin and drop the role.

Every reviewer could already do everything an administrator can, so the role
only added a second way to hold the same powers. Existing reviewer rows are
promoted to admin before the enum value disappears.
"""
import sqlalchemy as sa
from alembic import op

revision = "019_drop_reviewer"
down_revision = "018_zone_admin"
branch_labels = None
depends_on = None

TABLES = ("accounts", "live_tickets")


def upgrade():
    bind = op.get_bind()
    for table in TABLES:
        bind.execute(sa.text(f"UPDATE {table} SET role = 'admin' WHERE role = 'reviewer'"))
    bind.execute(sa.text("ALTER TYPE accountrole RENAME TO accountrole_old"))
    bind.execute(sa.text("CREATE TYPE accountrole AS ENUM ('admin', 'dispatcher', 'mapper')"))
    for table in TABLES:
        bind.execute(sa.text(
            f"ALTER TABLE {table} ALTER COLUMN role TYPE accountrole USING role::text::accountrole"
        ))
    bind.execute(sa.text("DROP TYPE accountrole_old"))


def downgrade():
    bind = op.get_bind()
    bind.execute(sa.text("ALTER TYPE accountrole RENAME TO accountrole_old"))
    bind.execute(sa.text(
        "CREATE TYPE accountrole AS ENUM ('admin', 'reviewer', 'dispatcher', 'mapper')"
    ))
    for table in TABLES:
        bind.execute(sa.text(
            f"ALTER TABLE {table} ALTER COLUMN role TYPE accountrole USING role::text::accountrole"
        ))
    bind.execute(sa.text("DROP TYPE accountrole_old"))
