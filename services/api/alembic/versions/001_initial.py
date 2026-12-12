"""Initial migration - create all tables

Revision ID: 001_initial
Revises: 
Create Date: 2026-11-29 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '001_initial'
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Enable PostGIS extension
    op.execute('CREATE EXTENSION IF NOT EXISTS postgis;')

    # Accounts table
    op.create_table(
        'accounts',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('username', sa.String(64), nullable=False),
        sa.Column('password_hash', sa.String(255), nullable=False),
        sa.Column('role', sa.Enum('admin', 'reviewer', 'dispatcher', 'mapper', name='accountrole'), nullable=False),
        sa.Column('disabled', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('username', name='uq_accounts_username'),
    )
    op.create_index('ix_accounts_username', 'accounts', ['username'], unique=True)

    # Devices table
    op.create_table(
        'devices',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('account_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('label', sa.String(120), nullable=False),
        sa.Column('kind', sa.Enum('mapper', 'resident', name='devicekind'), nullable=False),
        sa.Column('revoked', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('pending_ops_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('pending_photos_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['account_id'], ['accounts.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_devices_account_id', 'devices', ['account_id'])

    # Zones table
    op.create_table(
        'zones',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('name', sa.String(120), nullable=False),
        sa.Column('code_prefix', sa.String(2), nullable=False),
        sa.Column('boundary', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )

    # Access Points table
    op.create_table(
        'access_points',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('zone_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('label', sa.String(120), nullable=False),
        sa.Column('kind', sa.String(20), nullable=False),
        sa.Column('location', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['zone_id'], ['zones.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_access_points_zone_id', 'access_points', ['zone_id'])

    # Structures table
    op.create_table(
        'structures',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('zone_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('code', sa.String(12), nullable=True),
        sa.Column('status', sa.Enum('candidate', 'pending_review', 'confirmed', 'retired', name='structurestatus'), nullable=False, server_default='candidate'),
        sa.Column('footprint', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('centroid', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('material', sa.String(40), nullable=False),
        sa.Column('floors', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('colour', sa.String(40), nullable=False),
        sa.Column('landmark_name', sa.String(120), nullable=True),
        sa.Column('source', sa.String(20), nullable=False),
        sa.Column('bootstrap_confidence', sa.Float(), nullable=True),
        sa.Column('merged_into', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('needs_verification', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('last_verified', sa.DateTime(timezone=True), nullable=True),
        sa.Column('verification_method', sa.String(40), nullable=True),
        sa.Column('created_by', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['created_by'], ['accounts.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['merged_into'], ['structures.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['zone_id'], ['zones.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('code', name='uq_structures_code'),
    )
    op.create_index('ix_structures_zone_id', 'structures', ['zone_id'])
    op.create_index('ix_structures_status', 'structures', ['status'])
    op.create_index('ix_structures_merged_into', 'structures', ['merged_into'])
    op.create_index('ix_structures_code', 'structures', ['code'], unique=True)

    # Entrances table
    op.create_table(
        'entrances',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('structure_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('label', sa.String(80), nullable=False),
        sa.Column('is_primary', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('location', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('photo_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('snapped_node_id', sa.String(64), nullable=True),
        sa.Column('snapped_distance', sa.Float(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['structure_id'], ['structures.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_entrances_structure_id', 'entrances', ['structure_id'])

    # Units table
    op.create_table(
        'units',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('structure_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('number', sa.Integer(), nullable=False),
        sa.Column('label', sa.String(80), nullable=False),
        sa.Column('entrance_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('status', sa.String(20), nullable=False, server_default='active'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['entrance_id'], ['entrances.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['structure_id'], ['structures.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('structure_id', 'number', name='uq_unit_structure_number'),
    )
    op.create_index('ix_units_structure_id', 'units', ['structure_id'])
    op.create_index('ix_units_entrance_id', 'units', ['entrance_id'])

    # Service Records table
    op.create_table(
        'service_records',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('structure_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('unit_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('type', sa.String(30), nullable=False),
        sa.Column('source', sa.String(40), nullable=False),
        sa.Column('supply_hours', sa.Integer(), nullable=False),
        sa.Column('quality', sa.String(20), nullable=False),
        sa.Column('shared_with_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('last_verified', sa.DateTime(timezone=True), nullable=True),
        sa.Column('verification_method', sa.String(40), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['structure_id'], ['structures.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['unit_id'], ['units.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_service_records_structure_id', 'service_records', ['structure_id'])
    op.create_index('ix_service_records_unit_id', 'service_records', ['unit_id'])

    # Traces table
    op.create_table(
        'traces',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('structure_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('device_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('start_access_point_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('end_entrance_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('geometry', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('fixes', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('gaps', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default='[]'),
        sa.Column('accuracy_filtered', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['device_id'], ['devices.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['end_entrance_id'], ['entrances.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['start_access_point_id'], ['access_points.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['structure_id'], ['structures.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_traces_structure_id', 'traces', ['structure_id'])
    op.create_index('ix_traces_device_id', 'traces', ['device_id'])

    # Photos table
    op.create_table(
        'photos',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('structure_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('uploaded_by', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('sha256', sa.String(64), nullable=False),
        sa.Column('original_path', sa.String(255), nullable=False),
        sa.Column('thumbnail_path', sa.String(255), nullable=False),
        sa.Column('size_bytes', sa.Integer(), nullable=False),
        sa.Column('content_type', sa.String(50), nullable=False),
        sa.Column('declared_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('uploaded_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['structure_id'], ['structures.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['uploaded_by'], ['devices.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('sha256', name='uq_photos_sha256'),
    )
    op.create_index('ix_photos_structure_id', 'photos', ['structure_id'])
    op.create_index('ix_photos_sha256', 'photos', ['sha256'], unique=True)

    op.create_foreign_key(
        'fk_entrances_photo_id', 'entrances', 'photos', ['photo_id'], ['id'], ondelete='SET NULL'
    )

    # Duplicate Candidates table
    op.create_table(
        'duplicate_candidates',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('structure_a_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('structure_b_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('decision', sa.Enum('merge', 'distinct', 'defer', name='duplicatedecision'), nullable=True),
        sa.Column('decided_by', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('signals', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default='[]'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['decided_by'], ['accounts.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['structure_a_id'], ['structures.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['structure_b_id'], ['structures.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_duplicate_candidates_structure_a_id', 'duplicate_candidates', ['structure_a_id'])
    op.create_index('ix_duplicate_candidates_structure_b_id', 'duplicate_candidates', ['structure_b_id'])

    # Retired Codes table
    op.create_table(
        'retired_codes',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('code', sa.String(12), nullable=False),
        sa.Column('structure_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('reason', sa.String(30), nullable=False),
        sa.Column('replacement_code', sa.String(12), nullable=True),
        sa.Column('retired_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['structure_id'], ['structures.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('code', name='uq_retired_codes_code'),
    )
    op.create_index('ix_retired_codes_structure_id', 'retired_codes', ['structure_id'])
    op.create_index('ix_retired_codes_code', 'retired_codes', ['code'], unique=True)

    # Sync Operations table
    op.create_table(
        'sync_operations',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('device_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('client_op_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('seq', sa.BigInteger(), nullable=False),
        sa.Column('op_type', sa.Enum(
            'structure.create', 'structure.update', 'structure.delete',
            'entrance.create', 'entrance.update', 'entrance.delete',
            'unit.create', 'unit.update', 'unit.delete',
            'service.create', 'service.update', 'service.delete',
            'trace.submit', 'photo.attach', 'consent.capture', 'grievance.create', 'task.complete',
            name='syncoptype'), nullable=False),
        sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('result_status', sa.Enum('applied', 'duplicate', 'deferred', 'rejected', 'sent_for_review', name='syncopstatus'), nullable=True),
        sa.Column('result_payload', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('idempotency_key', sa.String(64), nullable=True),
        sa.Column('request_hash', sa.String(64), nullable=True),
        sa.Column('processed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['device_id'], ['devices.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('device_id', 'client_op_id', name='uq_sync_op_device_client'),
        sa.UniqueConstraint('device_id', 'seq', name='uq_sync_op_device_seq'),
    )
    op.create_index('ix_sync_operations_device_id', 'sync_operations', ['device_id'])
    op.create_index('ix_sync_operations_client_op_id', 'sync_operations', ['client_op_id'])
    op.create_index('ix_sync_operations_seq', 'sync_operations', ['seq'])
    op.create_index('ix_sync_operations_idempotency_key', 'sync_operations', ['idempotency_key'], unique=True)

    # Change Log table
    op.create_table(
        'change_log',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('cursor', sa.BigInteger(), nullable=False),
        sa.Column('table_name', sa.String(64), nullable=False),
        sa.Column('record_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('operation', sa.String(10), nullable=False),
        sa.Column('old_data', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('new_data', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('changed_by', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('device_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('sync_op_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['changed_by'], ['accounts.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['device_id'], ['devices.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['sync_op_id'], ['sync_operations.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('cursor', name='uq_change_log_cursor'),
    )
    op.create_index('ix_change_log_cursor', 'change_log', ['cursor'], unique=True)
    op.create_index('ix_change_log_record_id', 'change_log', ['record_id'])
    op.create_index('ix_change_log_table_name', 'change_log', ['table_name'])

    # Audit Log table
    op.create_table(
        'audit_log',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('account_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('action', sa.String(64), nullable=False),
        sa.Column('target_type', sa.String(64), nullable=False),
        sa.Column('target_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('details', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default='{}'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['account_id'], ['accounts.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_audit_log_account_id', 'audit_log', ['account_id'])
    op.create_index('ix_audit_log_action', 'audit_log', ['action'])
    op.create_index('ix_audit_log_target_id', 'audit_log', ['target_id'])

    # Graph Versions table
    op.create_table(
        'graph_versions',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('zone_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('status', sa.String(20), nullable=False, server_default='draft'),
        sa.Column('version_number', sa.Integer(), nullable=False),
        sa.Column('nodes', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default='{}'),
        sa.Column('edges', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default='{}'),
        sa.Column('entrance_snaps', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default='{}'),
        sa.Column('access_point_snaps', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default='{}'),
        sa.Column('trace_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('new_traces_since_last', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('metrics', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('created_by', postgresql.UUID(as_uuid=True), nullable=True),
        sa.ForeignKeyConstraint(['created_by'], ['accounts.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['zone_id'], ['zones.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_graph_versions_zone_id', 'graph_versions', ['zone_id'])

    # Incidents table
    op.create_table(
        'incidents',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('client_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('status', sa.Enum(
            'incoming', 'acknowledged', 'assigned', 'en_route', 'reached', 'couldnt_find', 'cancelled', 'closed',
            name='incidentstatus'), nullable=False, server_default='incoming'),
        sa.Column('unit_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('source', sa.String(20), nullable=False),
        sa.Column('sos_device_position', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('sos_gps_available', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('location_method', sa.String(30), nullable=True),
        sa.Column('locked_by', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('locked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('lock_expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('assigned_responder_device_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('assigned_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('acknowledged_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('escalated_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('reached_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('reached_position', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('reached_note', sa.Text(), nullable=True),
        sa.Column('couldnt_find_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('couldnt_find_position', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('couldnt_find_note', sa.Text(), nullable=True),
        sa.Column('cancelled_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('cancelled_reason', sa.Text(), nullable=True),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('public_address_at_creation', sa.String(255), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['assigned_responder_device_id'], ['devices.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['locked_by'], ['accounts.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['unit_id'], ['units.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('client_id', name='uq_incidents_client_id'),
    )
    op.create_index('ix_incidents_client_id', 'incidents', ['client_id'], unique=True)
    op.create_index('ix_incidents_status', 'incidents', ['status'])
    op.create_index('ix_incidents_unit_id', 'incidents', ['unit_id'])

    # Incident Timeline table
    op.create_table(
        'incident_timeline',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('incident_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('event_type', sa.String(64), nullable=False),
        sa.Column('actor_type', sa.String(20), nullable=False),
        sa.Column('actor_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('details', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default='{}'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['actor_id'], ['accounts.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['incident_id'], ['incidents.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_incident_timeline_incident_id', 'incident_timeline', ['incident_id'])
    op.create_index('ix_incident_timeline_event_type', 'incident_timeline', ['event_type'])

    # Incident Locks table
    op.create_table(
        'incident_locks',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('incident_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('dispatcher_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('status', sa.Enum('active', 'expired', 'taken_over', 'released', name='lockstatus'), nullable=False, server_default='active'),
        sa.Column('claimed_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('renewed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('taken_over_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('taken_over_by', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('released_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['dispatcher_id'], ['accounts.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['incident_id'], ['incidents.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['taken_over_by'], ['accounts.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('incident_id', name='uq_incident_locks_incident_id'),
    )
    op.create_index('ix_incident_locks_incident_id', 'incident_locks', ['incident_id'], unique=True)

    # Location Share Tokens table
    op.create_table(
        'location_share_tokens',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('incident_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('token', sa.String(64), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('submission_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('position', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('landmark_text', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['incident_id'], ['incidents.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('token', name='uq_location_share_tokens_token'),
    )
    op.create_index('ix_location_share_tokens_incident_id', 'location_share_tokens', ['incident_id'])
    op.create_index('ix_location_share_tokens_token', 'location_share_tokens', ['token'], unique=True)

    # Responder Tokens table
    op.create_table(
        'responder_tokens',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('incident_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('token', sa.String(64), nullable=False),
        sa.Column('responder_device_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['incident_id'], ['incidents.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['responder_device_id'], ['devices.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('token', name='uq_responder_tokens_token'),
    )
    op.create_index('ix_responder_tokens_incident_id', 'responder_tokens', ['incident_id'])
    op.create_index('ix_responder_tokens_token', 'responder_tokens', ['token'], unique=True)

    # Responder Outcomes table
    op.create_table(
        'responder_outcomes',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('incident_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('responder_token_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('outcome', sa.Enum('reached', 'couldnt_find', name='responderoutcome'), nullable=False),
        sa.Column('pressed_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('received_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('position', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('photo_ids', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default='[]'),
        sa.ForeignKeyConstraint(['incident_id'], ['incidents.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['responder_token_id'], ['responder_tokens.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_responder_outcomes_incident_id', 'responder_outcomes', ['incident_id'])

    # Claim Codes table
    op.create_table(
        'claim_codes',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('unit_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('code', sa.String(6), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('used_by_device_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['unit_id'], ['units.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['used_by_device_id'], ['devices.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('code', name='uq_claim_codes_code'),
    )
    op.create_index('ix_claim_codes_unit_id', 'claim_codes', ['unit_id'])
    op.create_index('ix_claim_codes_code', 'claim_codes', ['code'], unique=True)

    # Resident Bindings table
    op.create_table(
        'resident_bindings',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('device_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('unit_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('status', sa.String(20), nullable=False, server_default='active'),
        sa.Column('bound_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('revoked_by', sa.String(20), nullable=True),
        sa.ForeignKeyConstraint(['device_id'], ['devices.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['unit_id'], ['units.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('device_id', 'unit_id', name='uq_resident_binding_device_unit'),
    )
    op.create_index('ix_resident_bindings_device_id', 'resident_bindings', ['device_id'])
    op.create_index('ix_resident_bindings_unit_id', 'resident_bindings', ['unit_id'])

    # Tasks table
    op.create_table(
        'tasks',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('structure_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('priority', sa.Enum('P1', 'P2', 'P3', 'P4', name='taskpriority'), nullable=False),
        sa.Column('status', sa.Enum('open', 'assigned', 'in_progress', 'completed', 'cancelled', name='taskstatus'), nullable=False, server_default='open'),
        sa.Column('title', sa.String(200), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('evidence', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default='{}'),
        sa.Column('assigned_to', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('assigned_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('completed_by', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('verification_method', sa.String(40), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['assigned_to'], ['accounts.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['completed_by'], ['accounts.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['structure_id'], ['structures.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_tasks_structure_id', 'tasks', ['structure_id'])
    op.create_index('ix_tasks_priority', 'tasks', ['priority'])
    op.create_index('ix_tasks_status', 'tasks', ['status'])

    # Grievances table
    op.create_table(
        'grievances',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('structure_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('client_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('source', sa.String(20), nullable=False),
        sa.Column('source_device_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('source_account_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('status', sa.Enum('received', 'corroborating', 'confirmed', 'rejected', name='grievancestatus'), nullable=False, server_default='received'),
        sa.Column('weight', sa.Float(), nullable=False, server_default='0.1'),
        sa.Column('position', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('photo_ids', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default='[]'),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('corroborated_by', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default='[]'),
        sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('decided_by', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['decided_by'], ['accounts.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['source_account_id'], ['accounts.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['source_device_id'], ['devices.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['structure_id'], ['structures.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('client_id', name='uq_grievances_client_id'),
    )
    op.create_index('ix_grievances_structure_id', 'grievances', ['structure_id'])
    op.create_index('ix_grievances_client_id', 'grievances', ['client_id'], unique=True)
    op.create_index('ix_grievances_status', 'grievances', ['status'])

    # Imagery Runs table
    op.create_table(
        'imagery_runs',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('run_key', sa.String(64), nullable=False),
        sa.Column('period_start', sa.DateTime(timezone=True), nullable=False),
        sa.Column('period_end', sa.DateTime(timezone=True), nullable=False),
        sa.Column('baseline_signal', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('recent_signal', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('status', sa.Enum('pending', 'running', 'completed', 'failed', name='imageryrunstatus'), nullable=False, server_default='pending'),
        sa.Column('cells_processed', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('candidates_created', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('tasks_created', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('run_key', name='uq_imagery_runs_run_key'),
    )
    op.create_index('ix_imagery_runs_run_key', 'imagery_runs', ['run_key'], unique=True)

    # Live Events table
    op.create_table(
        'live_events',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('cursor', sa.BigInteger(), nullable=False),
        sa.Column('event_type', sa.String(64), nullable=False),
        sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default='{}'),
        sa.Column('roles', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default='[]'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('cursor', name='uq_live_events_cursor'),
    )
    op.create_index('ix_live_events_cursor', 'live_events', ['cursor'], unique=True)
    op.create_index('ix_live_events_event_type', 'live_events', ['event_type'])

    # Idempotency Keys table
    op.create_table(
        'idempotency_keys',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('key', sa.String(64), nullable=False),
        sa.Column('request_hash', sa.String(64), nullable=False),
        sa.Column('response_status', sa.Integer(), nullable=True),
        sa.Column('response_body', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('in_flight', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('key', name='uq_idempotency_keys_key'),
    )
    op.create_index('ix_idempotency_keys_key', 'idempotency_keys', ['key'], unique=True)


def downgrade() -> None:
    # Drop all tables in reverse order
    op.drop_table('idempotency_keys')
    op.drop_table('live_events')
    op.drop_table('imagery_runs')
    op.drop_table('grievances')
    op.drop_table('tasks')
    op.drop_table('resident_bindings')
    op.drop_table('claim_codes')
    op.drop_table('responder_outcomes')
    op.drop_table('responder_tokens')
    op.drop_table('location_share_tokens')
    op.drop_table('incident_locks')
    op.drop_table('incident_timeline')
    op.drop_table('incidents')
    op.drop_table('graph_versions')
    op.drop_table('audit_log')
    op.drop_table('change_log')
    op.drop_table('sync_operations')
    op.drop_table('retired_codes')
    op.drop_table('duplicate_candidates')
    op.drop_constraint('fk_entrances_photo_id', 'entrances', type_='foreignkey')
    op.drop_table('photos')
    op.drop_table('traces')
    op.drop_table('service_records')
    op.drop_table('units')
    op.drop_table('entrances')
    op.drop_table('structures')
    op.drop_table('access_points')
    op.drop_table('zones')
    op.drop_table('devices')
    op.drop_table('accounts')

    # Drop enums
    op.execute('DROP TYPE IF EXISTS accountrole;')
    op.execute('DROP TYPE IF EXISTS devicekind;')
    op.execute('DROP TYPE IF EXISTS structurestatus;')
    op.execute('DROP TYPE IF EXISTS duplicatedecision;')
    op.execute('DROP TYPE IF EXISTS syncoptype;')
    op.execute('DROP TYPE IF EXISTS syncopstatus;')
    op.execute('DROP TYPE IF EXISTS incidentstatus;')
    op.execute('DROP TYPE IF EXISTS lockstatus;')
    op.execute('DROP TYPE IF EXISTS responderoutcome;')
    op.execute('DROP TYPE IF EXISTS taskpriority;')
    op.execute('DROP TYPE IF EXISTS taskstatus;')
    op.execute('DROP TYPE IF EXISTS grievancestatus;')
    op.execute('DROP TYPE IF EXISTS imageryrunstatus;')