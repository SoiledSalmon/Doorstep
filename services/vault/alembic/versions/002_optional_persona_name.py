"""Allow consent for a phone or notes without collecting a name."""
from alembic import op
import sqlalchemy as sa

revision = "002_optional_persona_name"
down_revision = "001_initial"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column("personas", "name", existing_type=sa.String(80), nullable=True)


def downgrade():
    op.alter_column("personas", "name", existing_type=sa.String(80), nullable=False)
