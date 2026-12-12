"""Give mapper accounts an explicit zone scope and tag sync log entries."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = "006_mapper_zone_scope"
down_revision = "005_unit_upsert"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "account_zones",
        sa.Column("account_id", UUID(as_uuid=True), sa.ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("zone_id", UUID(as_uuid=True), sa.ForeignKey("zones.id", ondelete="CASCADE"), primary_key=True),
    )
    op.add_column("change_log", sa.Column("zone_id", UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_change_log_zone", "change_log", "zones", ["zone_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_change_log_zone_cursor", "change_log", ["zone_id", "cursor"])
    op.execute("""
        INSERT INTO account_zones (account_id, zone_id)
        SELECT a.id, z.id
        FROM accounts a CROSS JOIN zones z
        WHERE a.id IN ('00000000-0000-4000-8000-000000000025', '00000000-0000-4000-8000-000000000026')
          AND a.role = 'mapper' AND z.id = '00000000-0000-4000-8000-000000000001'
        ON CONFLICT DO NOTHING
    """)
    op.execute("""
        UPDATE change_log c
        SET zone_id = s.zone_id
        FROM sync_operations o
        JOIN structures s ON o.op_type IN ('structure.create', 'structure.update', 'structure.delete')
            AND s.id::text = o.result_payload->>'id'
        WHERE c.sync_op_id = o.id
    """)
    for table, operation in (("entrances", "entrance"), ("units", "unit"), ("photos", "photo")):
        op.execute(f"""
            UPDATE change_log c
            SET zone_id = s.zone_id
            FROM sync_operations o
            JOIN {table} entity ON entity.id::text = o.result_payload->>'id'
            JOIN structures s ON s.id = entity.structure_id
            WHERE c.sync_op_id = o.id AND split_part(o.op_type::text, '.', 1) = '{operation}'
        """)


def downgrade():
    op.drop_index("ix_change_log_zone_cursor", table_name="change_log")
    op.drop_constraint("fk_change_log_zone", "change_log", type_="foreignkey")
    op.drop_column("change_log", "zone_id")
    op.drop_table("account_zones")
