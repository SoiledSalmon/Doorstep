from sqlalchemy import (
    Column, String, Text, DateTime, Integer, Boolean, Float, ForeignKey,
    UniqueConstraint, Index, Enum as SQLEnum, BigInteger, func
)
from sqlalchemy.dialects.postgresql import UUID, JSONB, INET
from sqlalchemy.orm import relationship, declarative_base
from sqlalchemy.sql import func
import enum
import uuid

Base = declarative_base()


class AccountRole(str, enum.Enum):
    admin = "admin"
    dispatcher = "dispatcher"
    mapper = "mapper"


class DeviceKind(str, enum.Enum):
    mapper = "mapper"
    resident = "resident"


class StructureStatus(str, enum.Enum):
    candidate = "candidate"
    pending_review = "pending_review"
    confirmed = "confirmed"
    retired = "retired"


class DuplicateDecision(str, enum.Enum):
    merge = "merge"
    distinct = "distinct"
    defer = "defer"


class SyncOpType(str, enum.Enum):
    structure_create = "structure.create"
    candidate_confirm = "candidate.confirm"
    candidate_reject = "candidate.reject"
    structure_update = "structure.update"
    structure_delete = "structure.delete"
    entrance_upsert = "entrance.upsert"
    entrance_create = "entrance.create"
    entrance_update = "entrance.update"
    entrance_delete = "entrance.delete"
    unit_upsert = "unit.upsert"
    unit_create = "unit.create"
    unit_update = "unit.update"
    unit_delete = "unit.delete"
    service_record_upsert = "service_record.upsert"
    service_record_verify = "service_record.verify"
    service_create = "service.create"
    service_update = "service.update"
    service_delete = "service.delete"
    trace_submit = "trace.submit"
    photo_attach = "photo.attach"
    consent_capture = "consent.capture"
    grievance_create = "grievance.create"
    task_complete = "task.complete"


class SyncOpStatus(str, enum.Enum):
    applied = "applied"
    duplicate = "duplicate"
    deferred = "deferred"
    rejected = "rejected"
    sent_for_review = "sent_for_review"


class IncidentStatus(str, enum.Enum):
    incoming = "incoming"
    acknowledged = "acknowledged"
    assigned = "assigned"
    en_route = "en_route"
    reached = "reached"
    couldnt_find = "couldnt_find"
    cancelled = "cancelled"
    closed = "closed"


class LockStatus(str, enum.Enum):
    active = "active"
    expired = "expired"
    taken_over = "taken_over"
    released = "released"


class ResponderOutcome(str, enum.Enum):
    reached = "reached"
    couldnt_find = "couldnt_find"


class GrievanceStatus(str, enum.Enum):
    received = "received"
    corroborating = "corroborating"
    confirmed = "confirmed"
    rejected = "rejected"


class TaskPriority(str, enum.Enum):
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"
    P4 = "P4"


class TaskStatus(str, enum.Enum):
    open = "open"
    assigned = "assigned"
    in_progress = "in_progress"
    completed = "completed"
    cancelled = "cancelled"


class ImageryRunStatus(str, enum.Enum):
    pending = "pending"
    running = "running"
    completed = "completed"
    failed = "failed"


def generate_uuid():
    return uuid.uuid4()


class Account(Base):
    __tablename__ = "accounts"
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    username = Column(String(64), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)
    role = Column(SQLEnum(AccountRole), nullable=False, default=AccountRole.mapper)
    disabled = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    devices = relationship("Device", back_populates="account", cascade="all, delete-orphan")
    created_structures = relationship("Structure", back_populates="creator", foreign_keys="Structure.created_by")
    audit_logs = relationship("AuditLog", back_populates="account")


class Device(Base):
    __tablename__ = "devices"
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True, index=True)
    label = Column(String(120), nullable=False)
    kind = Column(SQLEnum(DeviceKind), nullable=False)
    resident_auth_nonce = Column(UUID(as_uuid=True), nullable=True)
    revoked = Column(Boolean, nullable=False, default=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    last_seen_at = Column(DateTime(timezone=True), nullable=True)
    pending_ops_count = Column(Integer, nullable=False, default=0)
    pending_photos_count = Column(Integer, nullable=False, default=0)
    pending_consents_count = Column(Integer, nullable=False, default=0)
    pending_reported_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    account = relationship("Account", back_populates="devices")
    resident_bindings = relationship("ResidentBinding", back_populates="device", cascade="all, delete-orphan")


class Zone(Base):
    __tablename__ = "zones"
    updated_at = Column(DateTime(timezone=True), nullable=True)
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    name = Column(String(120), nullable=False)
    code_prefix = Column(String(2), nullable=False)
    boundary = Column(JSONB, nullable=False)  # GeoJSON Polygon
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    structures = relationship("Structure", back_populates="zone")
    access_points = relationship("AccessPoint", back_populates="zone")
    graph_versions = relationship("GraphVersion", back_populates="zone")


class AccountZone(Base):
    __tablename__ = "account_zones"
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True)
    zone_id = Column(UUID(as_uuid=True), ForeignKey("zones.id", ondelete="CASCADE"), primary_key=True)


class AccessPoint(Base):
    __tablename__ = "access_points"
    archived_at = Column(DateTime(timezone=True), nullable=True)
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    zone_id = Column(UUID(as_uuid=True), ForeignKey("zones.id", ondelete="CASCADE"), nullable=False, index=True)
    label = Column(String(120), nullable=False)
    kind = Column(String(20), nullable=False)  # gate, drop_off
    location = Column(JSONB, nullable=False)  # GeoJSON Point
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    zone = relationship("Zone", back_populates="access_points")


class Structure(Base):
    __tablename__ = "structures"
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    zone_id = Column(UUID(as_uuid=True), ForeignKey("zones.id", ondelete="CASCADE"), nullable=False, index=True)
    code = Column(String(12), unique=True, nullable=True, index=True)  # ZZ-XXXX-C
    status = Column(SQLEnum(StructureStatus), nullable=False, default=StructureStatus.candidate, index=True)
    footprint = Column(JSONB, nullable=False)  # GeoJSON Polygon
    centroid = Column(JSONB, nullable=False)  # GeoJSON Point
    material = Column(String(40), nullable=False)
    floors = Column(Integer, nullable=False, default=1)
    colour = Column(String(40), nullable=False)
    landmark_name = Column(String(120), nullable=True)
    source = Column(String(20), nullable=False)  # mapper, bootstrap
    bootstrap_confidence = Column(Float, nullable=True)
    bootstrap_outcome = Column(String(20), nullable=True)
    photo_missing = Column(Boolean, nullable=False, default=False)
    merged_into = Column(UUID(as_uuid=True), ForeignKey("structures.id", ondelete="SET NULL"), nullable=True, index=True)
    needs_verification = Column(Boolean, nullable=False, default=False)
    last_verified = Column(DateTime(timezone=True), nullable=True)
    verification_method = Column(String(40), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    zone = relationship("Zone", back_populates="structures")
    creator = relationship("Account", back_populates="created_structures", foreign_keys=[created_by])
    merged_into_structure = relationship("Structure", remote_side=[id], backref="merged_from")
    entrances = relationship("Entrance", back_populates="structure", cascade="all, delete-orphan")
    units = relationship("Unit", back_populates="structure", cascade="all, delete-orphan")
    service_records = relationship("ServiceRecord", back_populates="structure", cascade="all, delete-orphan")
    traces = relationship("Trace", back_populates="structure", cascade="all, delete-orphan")
    photos = relationship("Photo", back_populates="structure", cascade="all, delete-orphan")
    duplicate_candidates_a = relationship("DuplicateCandidate", foreign_keys="DuplicateCandidate.structure_a_id", back_populates="structure_a")
    duplicate_candidates_b = relationship("DuplicateCandidate", foreign_keys="DuplicateCandidate.structure_b_id", back_populates="structure_b")
    retired_codes = relationship("RetiredCode", back_populates="structure")
    tasks = relationship("Task", back_populates="structure", cascade="all, delete-orphan")
    grievances = relationship("Grievance", back_populates="structure", cascade="all, delete-orphan")


class Entrance(Base):
    __tablename__ = "entrances"
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    structure_id = Column(UUID(as_uuid=True), ForeignKey("structures.id", ondelete="CASCADE"), nullable=False, index=True)
    label = Column(String(80), nullable=False)
    is_primary = Column(Boolean, nullable=False, default=False)
    location = Column(JSONB, nullable=False)  # GeoJSON Point
    photo_id = Column(UUID(as_uuid=True), ForeignKey("photos.id", ondelete="SET NULL"), nullable=True)
    photo_missing = Column(Boolean, nullable=False, default=False)
    snapped_node_id = Column(String(64), nullable=True)  # Graph node ID
    snapped_distance = Column(Float, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    structure = relationship("Structure", back_populates="entrances")
    units = relationship("Unit", back_populates="entrance")
    photo = relationship("Photo", foreign_keys=[photo_id])


class Unit(Base):
    __tablename__ = "units"
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    structure_id = Column(UUID(as_uuid=True), ForeignKey("structures.id", ondelete="CASCADE"), nullable=False, index=True)
    number = Column(Integer, nullable=False)
    label = Column(String(80), nullable=False)
    entrance_id = Column(UUID(as_uuid=True), ForeignKey("entrances.id", ondelete="SET NULL"), nullable=True)
    status = Column(String(20), nullable=False, default="active")  # active, retired
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint("structure_id", "number", name="uq_unit_structure_number"),
    )

    structure = relationship("Structure", back_populates="units")
    entrance = relationship("Entrance", back_populates="units")
    service_records = relationship("ServiceRecord", back_populates="unit", cascade="all, delete-orphan")
    resident_bindings = relationship("ResidentBinding", back_populates="unit", cascade="all, delete-orphan")
    claim_codes = relationship("ClaimCode", back_populates="unit", cascade="all, delete-orphan")


class ServiceRecord(Base):
    __tablename__ = "service_records"
    archived_at = Column(DateTime(timezone=True), nullable=True)
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    structure_id = Column(UUID(as_uuid=True), ForeignKey("structures.id", ondelete="CASCADE"), nullable=False, index=True)
    unit_id = Column(UUID(as_uuid=True), ForeignKey("units.id", ondelete="CASCADE"), nullable=True, index=True)
    type = Column(String(30), nullable=False)  # water, electricity, sanitation, etc.
    source = Column(String(40), nullable=False)  # shared_tap, grid, shared_toilet, etc.
    supply_hours = Column(Float, nullable=True)
    quality = Column(String(20), nullable=True)  # good, fair, poor
    shared_with_count = Column(Integer, nullable=True, default=0)
    last_verified = Column(DateTime(timezone=True), nullable=True)
    verification_method = Column(String(40), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    structure = relationship("Structure", back_populates="service_records")
    unit = relationship("Unit", back_populates="service_records")


class Trace(Base):
    __tablename__ = "traces"
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    structure_id = Column(UUID(as_uuid=True), ForeignKey("structures.id", ondelete="CASCADE"), nullable=True, index=True)
    zone_id = Column(UUID(as_uuid=True), ForeignKey("zones.id", ondelete="CASCADE"), nullable=False, index=True)
    purpose = Column(String(20), nullable=False, default="walk")
    started_at = Column(DateTime(timezone=True), nullable=True)
    ended_at = Column(DateTime(timezone=True), nullable=True)
    complete = Column(Boolean, nullable=False, default=True)
    device_id = Column(UUID(as_uuid=True), ForeignKey("devices.id", ondelete="SET NULL"), nullable=True)
    start_access_point_id = Column(UUID(as_uuid=True), ForeignKey("access_points.id", ondelete="SET NULL"), nullable=True)
    end_entrance_id = Column(UUID(as_uuid=True), ForeignKey("entrances.id", ondelete="SET NULL"), nullable=True)
    geometry = Column(JSONB, nullable=False)  # GeoJSON LineString
    fixes = Column(JSONB, nullable=False)  # Array of {lat, lon, accuracy, timestamp}
    gaps = Column(JSONB, nullable=False, default=list)  # Array of gap intervals
    accuracy_filtered = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    structure = relationship("Structure", back_populates="traces")


class Photo(Base):
    __tablename__ = "photos"
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    structure_id = Column(UUID(as_uuid=True), ForeignKey("structures.id", ondelete="CASCADE"), nullable=False, index=True)
    uploaded_by = Column(UUID(as_uuid=True), ForeignKey("devices.id", ondelete="SET NULL"), nullable=True)
    sha256 = Column(String(64), nullable=False, unique=True, index=True)
    original_path = Column(String(255), nullable=False)
    thumbnail_path = Column(String(255), nullable=False)
    size_bytes = Column(Integer, nullable=False)
    content_type = Column(String(50), nullable=False)
    declared_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    uploaded_at = Column(DateTime(timezone=True), nullable=True)
    deleted_at = Column(DateTime(timezone=True), nullable=True)

    structure = relationship("Structure", back_populates="photos")
    entrance_primary = relationship("Entrance", foreign_keys="Entrance.photo_id", back_populates="photo")


class DuplicateCandidate(Base):
    __tablename__ = "duplicate_candidates"
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    structure_a_id = Column(UUID(as_uuid=True), ForeignKey("structures.id", ondelete="CASCADE"), nullable=False, index=True)
    structure_b_id = Column(UUID(as_uuid=True), ForeignKey("structures.id", ondelete="CASCADE"), nullable=False, index=True)
    decision = Column(SQLEnum(DuplicateDecision), nullable=True)
    decided_by = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    signals = Column(JSONB, nullable=False, default=list)  # Array of signal objects
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    structure_a = relationship("Structure", foreign_keys=[structure_a_id], back_populates="duplicate_candidates_a")
    structure_b = relationship("Structure", foreign_keys=[structure_b_id], back_populates="duplicate_candidates_b")


class RetiredCode(Base):
    __tablename__ = "retired_codes"
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    code = Column(String(12), unique=True, nullable=False, index=True)
    structure_id = Column(UUID(as_uuid=True), ForeignKey("structures.id", ondelete="CASCADE"), nullable=False, index=True)
    reason = Column(String(30), nullable=False)  # merged, demolished
    replacement_code = Column(String(12), nullable=True)
    retired_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    structure = relationship("Structure", back_populates="retired_codes")


class SyncOperation(Base):
    __tablename__ = "sync_operations"
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    device_id = Column(UUID(as_uuid=True), ForeignKey("devices.id", ondelete="CASCADE"), nullable=False, index=True)
    client_op_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    seq = Column(BigInteger, nullable=False)
    op_type = Column(SQLEnum(SyncOpType, values_callable=lambda members: [member.value for member in members]), nullable=False)
    payload = Column(JSONB, nullable=False)
    result_status = Column(SQLEnum(SyncOpStatus), nullable=True)
    result_payload = Column(JSONB, nullable=True)
    idempotency_key = Column(String(64), nullable=True, unique=True, index=True)
    request_hash = Column(String(64), nullable=True)
    processed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint("device_id", "client_op_id", name="uq_sync_op_device_client"),
        UniqueConstraint("device_id", "seq", name="uq_sync_op_device_seq"),
    )


class ChangeLog(Base):
    __tablename__ = "change_log"
    __table_args__ = (Index("ix_change_log_zone_cursor", "zone_id", "cursor"),)
    zone_id = Column(UUID(as_uuid=True), ForeignKey("zones.id", ondelete="SET NULL"), nullable=True)
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    cursor = Column(BigInteger, nullable=False, unique=True, index=True)
    table_name = Column(String(64), nullable=False)
    record_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    operation = Column(String(10), nullable=False)  # INSERT, UPDATE, DELETE
    old_data = Column(JSONB, nullable=True)
    new_data = Column(JSONB, nullable=True)
    changed_by = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    device_id = Column(UUID(as_uuid=True), ForeignKey("devices.id", ondelete="SET NULL"), nullable=True)
    sync_op_id = Column(UUID(as_uuid=True), ForeignKey("sync_operations.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class StructureFieldEdit(Base):
    __tablename__ = "structure_field_edits"
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    structure_id = Column(UUID(as_uuid=True), ForeignKey("structures.id", ondelete="CASCADE"), nullable=False, index=True)
    original_id = Column(UUID(as_uuid=True), nullable=False)
    field = Column(String(32), nullable=False)
    value = Column(JSONB, nullable=True)
    previous = Column(JSONB, nullable=True)
    actor = Column(JSONB, nullable=False)
    captured_at = Column(DateTime(timezone=True), nullable=True)
    received_at = Column(DateTime(timezone=True), nullable=False)
    edit_version = Column(BigInteger, nullable=True)
    outcome = Column(String(24), nullable=False)
    review_kind = Column(String(24), nullable=True, index=True)
    decision = Column(String(24), nullable=True)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True, index=True)
    action = Column(String(64), nullable=False, index=True)
    target_type = Column(String(64), nullable=False)
    target_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    details = Column(JSONB, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    account = relationship("Account", back_populates="audit_logs")


class GraphVersion(Base):
    __tablename__ = "graph_versions"
    base_version_id = Column(UUID(as_uuid=True), ForeignKey("graph_versions.id", ondelete="SET NULL"), nullable=True)
    removed_edge_ids = Column(JSONB, nullable=False, default=list)
    failure_reason = Column(String(160), nullable=True)
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    zone_id = Column(UUID(as_uuid=True), ForeignKey("zones.id", ondelete="CASCADE"), nullable=False, index=True)
    status = Column(String(20), nullable=False, default="draft")  # draft, published, failed
    version_number = Column(Integer, nullable=False)
    nodes = Column(JSONB, nullable=False, default=dict)  # {node_id: {lat, lon, ...}}
    edges = Column(JSONB, nullable=False, default=dict)  # {edge_id: {source, target, support, provenance, ...}}
    entrance_snaps = Column(JSONB, nullable=False, default=dict)  # {entrance_id: {node_id, distance, ...}}
    access_point_snaps = Column(JSONB, nullable=False, default=dict)  # {access_point_id: {node_id, distance, ...}}
    trace_count = Column(Integer, nullable=False, default=0)
    new_traces_since_last = Column(Integer, nullable=False, default=0)
    metrics = Column(JSONB, nullable=True)  # Build metrics
    published_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    created_by = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)

    zone = relationship("Zone", back_populates="graph_versions")


class Incident(Base):
    __tablename__ = "incidents"
    pinned_route = Column(JSONB, nullable=True)
    resolved_location = Column(JSONB, nullable=True)
    route_refusal = Column(String(40), nullable=True)
    dispatch_note = Column(Text, nullable=True)
    resident_binding_id = Column(UUID(as_uuid=True), ForeignKey("resident_bindings.id", ondelete="SET NULL"), index=True)
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    client_id = Column(UUID(as_uuid=True), nullable=False, unique=True, index=True)  # Client-generated ID for idempotency
    status = Column(SQLEnum(IncidentStatus), nullable=False, default=IncidentStatus.incoming, index=True)
    unit_id = Column(UUID(as_uuid=True), ForeignKey("units.id", ondelete="SET NULL"), nullable=True, index=True)
    source = Column(String(20), nullable=False)  # sos, manual_call, resident
    public_code = Column(String(12), nullable=True, unique=True, index=True)  # short job code
    sos_device_position = Column(JSONB, nullable=True)  # GeoJSON Point
    sos_gps_available = Column(Boolean, nullable=False, default=False)
    location_method = Column(String(30), nullable=True)  # code, location_share, landmark, sos
    locked_by = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    locked_at = Column(DateTime(timezone=True), nullable=True)
    lock_expires_at = Column(DateTime(timezone=True), nullable=True)
    assigned_responder_device_id = Column(UUID(as_uuid=True), ForeignKey("devices.id", ondelete="SET NULL"), nullable=True)
    assigned_at = Column(DateTime(timezone=True), nullable=True)
    acknowledged_at = Column(DateTime(timezone=True), nullable=True)
    escalated_at = Column(DateTime(timezone=True), nullable=True)
    reached_at = Column(DateTime(timezone=True), nullable=True)
    reached_position = Column(JSONB, nullable=True)
    reached_note = Column(Text, nullable=True)
    couldnt_find_at = Column(DateTime(timezone=True), nullable=True)
    couldnt_find_position = Column(JSONB, nullable=True)
    couldnt_find_note = Column(Text, nullable=True)
    cancelled_at = Column(DateTime(timezone=True), nullable=True)
    cancelled_reason = Column(Text, nullable=True)
    closed_at = Column(DateTime(timezone=True), nullable=True)
    # A deleted incident leaves the queue but stays in the table: dispatch history
    # is evidence, and a responder link must resolve to "gone", not to nothing.
    deleted_at = Column(DateTime(timezone=True), nullable=True, index=True)
    public_address_at_creation = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class IncidentTimeline(Base):
    __tablename__ = "incident_timeline"
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    incident_id = Column(UUID(as_uuid=True), ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, index=True)
    event_type = Column(String(64), nullable=False, index=True)
    actor_type = Column(String(20), nullable=False)  # system, dispatcher, responder, caller
    actor_id = Column(UUID(as_uuid=True), nullable=True)
    details = Column(JSONB, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class IncidentLock(Base):
    __tablename__ = "incident_locks"
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    incident_id = Column(UUID(as_uuid=True), ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    dispatcher_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False)
    status = Column(SQLEnum(LockStatus), nullable=False, default=LockStatus.active)
    claimed_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    renewed_at = Column(DateTime(timezone=True), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    taken_over_at = Column(DateTime(timezone=True), nullable=True)
    taken_over_by = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    released_at = Column(DateTime(timezone=True), nullable=True)


class LocationShareToken(Base):
    __tablename__ = "location_share_tokens"
    share_info = Column(JSONB, nullable=True)
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    incident_id = Column(UUID(as_uuid=True), ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, index=True)
    token = Column(String(64), unique=True, nullable=False, index=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    submitted_at = Column(DateTime(timezone=True), nullable=True)
    submission_count = Column(Integer, nullable=False, default=0)
    position = Column(JSONB, nullable=True)  # GeoJSON Point
    landmark_text = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ResponderToken(Base):
    __tablename__ = "responder_tokens"
    assignment = Column(JSONB, nullable=True)
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    incident_id = Column(UUID(as_uuid=True), ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, index=True)
    token = Column(String(64), unique=True, nullable=False, index=True)
    responder_device_id = Column(UUID(as_uuid=True), ForeignKey("devices.id", ondelete="SET NULL"), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ResponderOutcomeRecord(Base):
    __tablename__ = "responder_outcomes"
    request_hash = Column(String(64), nullable=True)
    intent_id = Column(UUID(as_uuid=True), nullable=True)
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    incident_id = Column(UUID(as_uuid=True), ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, index=True)
    responder_token_id = Column(UUID(as_uuid=True), ForeignKey("responder_tokens.id", ondelete="SET NULL"), nullable=True)
    outcome = Column(SQLEnum(ResponderOutcome), nullable=False)
    pressed_at = Column(DateTime(timezone=True), nullable=False)  # Client-reported time
    received_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    position = Column(JSONB, nullable=True)  # GeoJSON Point
    note = Column(Text, nullable=True)
    photo_ids = Column(JSONB, nullable=True, default=list)


class ClaimCode(Base):
    __tablename__ = "claim_codes"
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    unit_id = Column(UUID(as_uuid=True), ForeignKey("units.id", ondelete="CASCADE"), nullable=False, index=True)
    code = Column(String(6), nullable=False, unique=True, index=True)  # 6 digits
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used_at = Column(DateTime(timezone=True), nullable=True)
    redeem_intent = Column(UUID(as_uuid=True), nullable=True)
    used_by_device_id = Column(UUID(as_uuid=True), ForeignKey("devices.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    unit = relationship("Unit", back_populates="claim_codes")


class ResidentBinding(Base):
    __tablename__ = "resident_bindings"
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    device_id = Column(UUID(as_uuid=True), ForeignKey("devices.id", ondelete="CASCADE"), nullable=False, index=True)
    unit_id = Column(UUID(as_uuid=True), ForeignKey("units.id", ondelete="CASCADE"), nullable=False, index=True)
    status = Column(String(20), nullable=False, default="active")  # active, revoked
    bound_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    revoked_by = Column(String(20), nullable=True)  # resident_device, mapper, admin

    device = relationship("Device", back_populates="resident_bindings")
    unit = relationship("Unit", back_populates="resident_bindings")

    __table_args__ = (
        UniqueConstraint("device_id", "unit_id", name="uq_resident_binding_device_unit"),
    )


class ResidentClaimLimit(Base):
    __tablename__ = "resident_claim_limits"
    scope = Column(String(64), primary_key=True)
    window = Column(BigInteger, primary_key=True)
    attempts = Column(Integer, nullable=False)


class SosReceipt(Base):
    __tablename__ = "sos_receipts"
    binding_id = Column(UUID(as_uuid=True), ForeignKey("resident_bindings.id", ondelete="CASCADE"), primary_key=True)
    intent = Column(UUID(as_uuid=True), primary_key=True)
    incident_id = Column(UUID(as_uuid=True), ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False)
    request_hash = Column(String(64), nullable=False)
    already_open = Column(Boolean, nullable=False)


class Task(Base):
    __tablename__ = "tasks"
    __mapper_args__ = {"eager_defaults": True}
    zone_id = Column(UUID(as_uuid=True), ForeignKey("zones.id", ondelete="CASCADE"), nullable=True, index=True)
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    structure_id = Column(UUID(as_uuid=True), ForeignKey("structures.id", ondelete="CASCADE"), nullable=True, index=True)
    priority = Column(SQLEnum(TaskPriority), nullable=False, index=True)
    status = Column(SQLEnum(TaskStatus), nullable=False, default=TaskStatus.open, index=True)
    title = Column(String(200), nullable=False)
    description = Column(Text, nullable=True)
    evidence = Column(JSONB, nullable=False, default=dict)  # {dispatch_outcome, grievance_ids, imagery_run_id, ...}
    assigned_to = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    assigned_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    completed_by = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    verification_method = Column(String(40), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    structure = relationship("Structure", back_populates="tasks")


class Grievance(Base):
    __tablename__ = "grievances"
    __mapper_args__ = {"eager_defaults": True}
    report_info = Column(JSONB, nullable=True)
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    structure_id = Column(UUID(as_uuid=True), ForeignKey("structures.id", ondelete="CASCADE"), nullable=False, index=True)
    client_id = Column(UUID(as_uuid=True), nullable=False, unique=True, index=True)  # Client-generated for idempotency
    source = Column(String(20), nullable=False)  # resident, mapper, public
    source_device_id = Column(UUID(as_uuid=True), ForeignKey("devices.id", ondelete="SET NULL"), nullable=True)
    source_account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    status = Column(SQLEnum(GrievanceStatus), nullable=False, default=GrievanceStatus.received, index=True)
    weight = Column(Float, nullable=False, default=0.1)
    position = Column(JSONB, nullable=True)  # GeoJSON Point
    photo_ids = Column(JSONB, nullable=True, default=list)
    description = Column(Text, nullable=True)
    corroborated_by = Column(JSONB, nullable=True, default=list)  # Array of grievance IDs
    decided_at = Column(DateTime(timezone=True), nullable=True)
    decided_by = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    structure = relationship("Structure", back_populates="grievances")


class ImageryRun(Base):
    __tablename__ = "imagery_runs"
    zone_id = Column(UUID(as_uuid=True), ForeignKey("zones.id", ondelete="CASCADE"), nullable=True, index=True)
    import_receipt = Column(JSONB, nullable=True)
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    run_key = Column(String(64), unique=True, nullable=False, index=True)  # Idempotency key
    period_start = Column(DateTime(timezone=True), nullable=False)
    period_end = Column(DateTime(timezone=True), nullable=False)
    baseline_signal = Column(Boolean, nullable=False, default=False)
    recent_signal = Column(Boolean, nullable=False, default=False)
    status = Column(SQLEnum(ImageryRunStatus), nullable=False, default=ImageryRunStatus.pending)
    cells_processed = Column(Integer, nullable=False, default=0)
    candidates_created = Column(Integer, nullable=False, default=0)
    tasks_created = Column(Integer, nullable=False, default=0)
    error = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class LiveEvent(Base):
    __tablename__ = "live_events"
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    cursor = Column(BigInteger, nullable=False, unique=True, index=True)
    event_type = Column(String(64), nullable=False, index=True)
    payload = Column(JSONB, nullable=False, default=dict)
    roles = Column(JSONB, nullable=False, default=list)  # Roles that should receive this event
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class LiveTicket(Base):
    __tablename__ = "live_tickets"
    token_hash = Column(String(64), primary_key=True)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False)
    role = Column(SQLEnum(AccountRole), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"
    id = Column(UUID(as_uuid=True), primary_key=True, default=generate_uuid)
    key = Column(String(64), unique=True, nullable=False, index=True)
    request_hash = Column(String(64), nullable=False)
    response_status = Column(Integer, nullable=True)
    response_body = Column(JSONB, nullable=True)
    in_flight = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    completed_at = Column(DateTime(timezone=True), nullable=True)
