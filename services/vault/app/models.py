from sqlalchemy import (
    Column, String, Text, DateTime, Integer, Boolean, ForeignKey,
    UniqueConstraint, Index, Enum as SQLEnum, func
)
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import relationship, declarative_base
from sqlalchemy.sql import func
import enum
import uuid

Base = declarative_base()


class ConsentScope(str, enum.Enum):
    name = "name"
    phone = "phone"
    notes = "notes"


class ConsentStatus(str, enum.Enum):
    granted = "granted"
    withdrawn = "withdrawn"


class WithdrawalRequestedByKind(str, enum.Enum):
    resident_device = "resident_device"
    mapper = "mapper"
    admin = "admin"


def generate_uuid():
    return uuid.uuid4()


class Persona(Base):
    __tablename__ = "personas"
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    name = Column(String(80), nullable=True)
    phone = Column(String(20), nullable=True)
    notes = Column(String(500), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    consents = relationship("Consent", back_populates="persona", cascade="all, delete-orphan")


class Consent(Base):
    __tablename__ = "consents"
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    persona_id = Column(UUID(as_uuid=True), ForeignKey("personas.id", ondelete="CASCADE"), nullable=False)
    unit_ref = Column(UUID(as_uuid=True), nullable=False)  # Opaque reference to registry unit
    scope = Column(SQLEnum(ConsentScope), nullable=False)
    status = Column(SQLEnum(ConsentStatus), nullable=False, default=ConsentStatus.granted)
    method = Column(String(30), nullable=False)  # in_person_verbal, in_person_written
    captured_by = Column(UUID(as_uuid=True), nullable=False)  # Mapper account ID
    captured_at = Column(DateTime(timezone=True), nullable=False)
    withdrawn_at = Column(DateTime(timezone=True), nullable=True)
    withdrawn_by = Column(String(30), nullable=True)  # resident_device, mapper, admin

    persona = relationship("Persona", back_populates="consents")

    __table_args__ = (
        UniqueConstraint("persona_id", "unit_ref", "scope", name="uq_consent_persona_unit_scope"),
        Index("ix_consents_persona_id", "persona_id"),
        Index("ix_consents_unit_ref", "unit_ref"),
    )


class ConsentAudit(Base):
    __tablename__ = "consent_audit"
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    kind = Column(String(30), nullable=False)
    actor_kind = Column(String(30), nullable=False)
    actor_id = Column(UUID(as_uuid=True), nullable=False)
    unit_ref = Column(UUID(as_uuid=True), nullable=False)
    persona_ref = Column(UUID(as_uuid=True), nullable=False)
    scopes = Column(JSONB, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class DisclosureAudit(Base):
    __tablename__ = "disclosure_audit"
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    unit_ref = Column(UUID(as_uuid=True), nullable=False)
    requester = Column(UUID(as_uuid=True), nullable=False)  # Dispatcher account ID
    purpose = Column(String(20), nullable=False)  # dispatch
    incident_ref = Column(UUID(as_uuid=True), nullable=True)
    scopes_requested = Column(JSONB, nullable=False, default=list)
    granted_scopes = Column(JSONB, nullable=False, default=list)
    granted_names = Column(JSONB, nullable=True)  # Only stored if name scope granted
    granted_phones = Column(JSONB, nullable=True)  # Only stored if phone scope granted
    granted_notes = Column(JSONB, nullable=True)  # Only stored if notes scope granted
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        Index('ix_disclosure_audit_unit_ref', 'unit_ref'),
        Index('ix_disclosure_audit_requester', 'requester'),
        Index('ix_disclosure_audit_created_at', 'created_at'),
    )


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    key = Column(String(64), unique=True, nullable=False)
    request_hash = Column(String(64), nullable=False)
    response_status = Column(Integer, nullable=True)
    response_body = Column(JSONB, nullable=True)
    in_flight = Column(Boolean(), nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    completed_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index('ix_idempotency_keys_key', 'key', unique=True),
    )