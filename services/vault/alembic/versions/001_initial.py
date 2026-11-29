"""Initial migration - create vault tables

Revision ID: 001_initial
Revises: 
Create Date: 2026-11-29 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '001_initial'
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Personas table
    op.create_table(
        'personas',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('name', sa.String(80), nullable=False),
        sa.Column('phone', sa.String(20), nullable=True),
        sa.Column('notes', sa.String(500), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )

    # Consents table
    op.create_table(
        'consents',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('persona_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('unit_ref', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('scope', sa.Enum('name', 'phone', 'notes', name='consentscope'), nullable=False),
        sa.Column('status', sa.Enum('granted', 'withdrawn', name='consentstatus'), nullable=False, server_default='granted'),
        sa.Column('method', sa.String(30), nullable=False),
        sa.Column('captured_by', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('captured_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('withdrawn_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('withdrawn_by', sa.String(30), nullable=True),
        sa.ForeignKeyConstraint(['persona_id'], ['personas.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('persona_id', 'unit_ref', 'scope', name='uq_consent_persona_unit_scope'),
    )
    op.create_index('ix_consents_persona_id', 'consents', ['persona_id'])
    op.create_index('ix_consents_unit_ref', 'consents', ['unit_ref'])

    # Disclosure Audit table
    op.create_table(
        'disclosure_audit',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('unit_ref', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('requester', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('purpose', sa.String(20), nullable=False),
        sa.Column('incident_ref', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('scopes_requested', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default='[]'),
        sa.Column('granted_scopes', postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default='[]'),
        sa.Column('granted_names', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('granted_phones', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('granted_notes', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_disclosure_audit_unit_ref', 'disclosure_audit', ['unit_ref'])
    op.create_index('ix_disclosure_audit_requester', 'disclosure_audit', ['requester'])
    op.create_index('ix_disclosure_audit_created_at', 'disclosure_audit', ['created_at'])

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
    op.drop_table('idempotency_keys')
    op.drop_table('disclosure_audit')
    op.drop_table('consents')
    op.drop_table('personas')

    op.execute('DROP TYPE IF EXISTS consentscope;')
    op.execute('DROP TYPE IF EXISTS consentstatus;')