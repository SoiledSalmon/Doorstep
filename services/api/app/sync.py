from fastapi import APIRouter, Depends, HTTPException, status, Header, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, text
from sqlalchemy.exc import IntegrityError
from shapely.geometry import shape
from pydantic import AliasChoices, BaseModel, Field, ValidationError
from typing import Optional, List, Any
import uuid
import json
import hashlib
from datetime import datetime, timezone

from app.database import get_registry_db
from app.security import require_mapper
from app.devices import verify_device_not_revoked
from app.models import (
    Device, SyncOperation, SyncOpType, SyncOpStatus, Structure, StructureStatus,
    Entrance, Unit, ServiceRecord, Trace, Photo, DuplicateCandidate, DuplicateDecision,
    ChangeLog, AuditLog, RetiredCode, ResidentBinding, ClaimCode, Task, TaskStatus, Grievance,
    Account, AccountRole, Zone,
)
from app.errors import ErrorCode, error_response
from app.sync_payloads import validated_payload
from app.registry_data import entrance_data, photo_data, structure_data, version

router = APIRouter(prefix="/sync", tags=["sync"])


async def mapper_sync_device(
    account: Account = Depends(require_mapper),
    device: Device = Depends(verify_device_not_revoked),
) -> Device:
    if device.kind.value != "mapper" or device.account_id != account.id:
        raise HTTPException(status_code=403, detail="DEVICE_OWNED_BY_OTHER")
    return device


# Sync operation request/response models
class SyncOperationRequest(BaseModel):
    clientOpId: str
    seq: int = Field(ge=1)
    opType: str = Field(validation_alias=AliasChoices("type", "opType"))
    capturedAt: datetime | None = None
    payload: dict


class SyncPushRequest(BaseModel):
    operations: List[SyncOperationRequest] = Field(min_length=1, max_length=200)


class SyncOpResult(BaseModel):
    clientOpId: str
    seq: int
    status: SyncOpStatus
    error: dict | None = None


class SyncPushResponse(BaseModel):
    results: list[SyncOpResult]
    nextExpectedSeq: int


class SyncPullRequest(BaseModel):
    cursor: Optional[str] = None
    limit: int = Field(100, ge=1, le=500)


class SyncPullResponse(BaseModel):
    operations: List[dict]
    nextCursor: Optional[str] = None
    hasMore: bool


# Operation handlers
def point_from_fix(fix):
    return {"type": "Point", "coordinates": [fix["lon"], fix["lat"]]}


async def handle_structure_create(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    """Handle structure.create operation."""
    if "structureId" in payload:
        zone = await db.get(Zone, uuid.UUID(payload["zoneId"]))
        pin = point_from_fix(payload["pin"])
        if not zone or not shape(zone.boundary).covers(shape(pin)):
            return {"error": "OUTSIDE_ZONE"}
        footprint = payload.get("footprint")
        if footprint is not None and not shape(footprint).is_valid:
            return {"error": "VALIDATION_ERROR"}
        payload = {
            **payload, "id": payload["structureId"], "centroid": pin, "footprint": footprint,
            "floors": payload.get("floors") if payload.get("floors") is not None else 1,
            "colour": payload.get("colour") or "", "material": payload.get("material", "unknown"),
        }
    structure = Structure(
        id=uuid.UUID(payload["id"]),
        zone_id=uuid.UUID(payload["zoneId"]),
        status=StructureStatus.pending_review,
        footprint=payload["footprint"],
        centroid=payload["centroid"],
        material=payload["material"],
        floors=payload.get("floors", 1),
        colour=payload["colour"],
        landmark_name=payload.get("landmarkName"),
        source="mapper",
        created_by=device.account_id,
    )
    db.add(structure)
    await db.flush()
    return {"id": str(structure.id), "status": structure.status.value}


async def handle_structure_update(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    """Handle structure.update operation with field-level merge (B2.10)."""
    structure_id = uuid.UUID(payload["id"])
    result = await db.execute(select(Structure).where(Structure.id == structure_id))
    structure = result.scalar_one_or_none()

    if not structure:
        return {"error": "Structure not found"}

    # Check if structure was merged or retired (SY-06)
    if structure.merged_into:
        # Send to review queue
        return {"status": "sent_for_review", "reason": "merged", "mergedInto": str(structure.merged_into)}
    if structure.status == StructureStatus.retired:
        return {"status": "sent_for_review", "reason": "retired"}

    # Field-level merge: later receipt wins per field
    # For simplicity, we apply all fields; in production, track per-field versions
    updatable_fields = ["footprint", "centroid", "material", "floors", "colour", "landmarkName"]
    for field in updatable_fields:
        if field in payload:
            setattr(structure, field, payload[field])

    structure.updated_at = func.now()
    await db.flush()
    return {"id": str(structure.id), "status": "applied"}


async def handle_structure_delete(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    """Handle structure.delete operation."""
    structure_id = uuid.UUID(payload["id"])
    result = await db.execute(select(Structure).where(Structure.id == structure_id))
    structure = result.scalar_one_or_none()

    if not structure:
        return {"error": "Structure not found"}

    # Soft delete by marking retired
    structure.status = StructureStatus.retired
    structure.updated_at = func.now()
    await db.flush()
    return {"id": str(structure.id), "status": "retired"}


async def handle_entrance_upsert(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    structure_id = uuid.UUID(payload["structureId"])
    structure = await db.get(Structure, structure_id)
    if not structure or structure.status == StructureStatus.retired:
        return {"error": "NOT_FOUND"}
    zone = await db.get(Zone, structure.zone_id)
    location = point_from_fix(payload["location"])
    if not shape(zone.boundary).covers(shape(location)):
        return {"error": "OUTSIDE_ZONE"}
    entry = await db.get(Entrance, uuid.UUID(payload["entranceId"]), with_for_update=True)
    if entry is None:
        return await handle_entrance_create(
            db, device, {**payload, "id": payload["entranceId"], "location": location}, client_op_id
        )
    if entry.structure_id != structure_id or payload.get("baseVersion") != version(entry):
        return {"error": "VERSION_CONFLICT"}
    entry.label = payload["label"]
    entry.is_primary = payload["isPrimary"]
    entry.location = location
    await db.flush()
    return {"id": str(entry.id)}


async def handle_entrance_create(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    """Handle entrance.create operation."""
    entrance = Entrance(
        id=uuid.UUID(payload["id"]),
        structure_id=uuid.UUID(payload["structureId"]),
        label=payload["label"],
        is_primary=payload.get("isPrimary", False),
        location=payload["location"],
    )
    db.add(entrance)
    await db.flush()
    return {"id": str(entrance.id)}


async def handle_entrance_update(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    """Handle entrance.update operation."""
    entrance_id = uuid.UUID(payload["id"])
    result = await db.execute(select(Entrance).where(Entrance.id == entrance_id))
    entrance = result.scalar_one_or_none()

    if not entrance:
        return {"error": "Entrance not found"}

    updatable_fields = ["label", "isPrimary", "location"]
    for field in updatable_fields:
        if field in payload:
            setattr(entrance, field, payload[field])

    entrance.updated_at = func.now()
    await db.flush()
    return {"id": str(entrance.id), "status": "applied"}


async def handle_entrance_delete(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    """Handle entrance.delete operation."""
    entrance_id = uuid.UUID(payload["id"])
    result = await db.execute(select(Entrance).where(Entrance.id == entrance_id))
    entrance = result.scalar_one_or_none()

    if not entrance:
        return {"error": "Entrance not found"}

    await db.delete(entrance)
    await db.flush()
    return {"id": str(entrance_id), "status": "deleted"}


async def handle_unit_create(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    """Handle unit.create operation."""
    unit = Unit(
        id=uuid.UUID(payload["id"]),
        structure_id=uuid.UUID(payload["structureId"]),
        number=payload["number"],
        label=payload["label"],
        entrance_id=uuid.UUID(payload["entranceId"]) if payload.get("entranceId") else None,
    )
    db.add(unit)
    await db.flush()
    return {"id": str(unit.id)}


async def handle_unit_update(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    """Handle unit.update operation."""
    unit_id = uuid.UUID(payload["id"])
    result = await db.execute(select(Unit).where(Unit.id == unit_id))
    unit = result.scalar_one_or_none()

    if not unit:
        return {"error": "Unit not found"}

    updatable_fields = ["label", "entranceId", "status"]
    for field in updatable_fields:
        if field in payload:
            setattr(unit, field, payload[field])

    unit.updated_at = func.now()
    await db.flush()
    return {"id": str(unit.id), "status": "applied"}


async def handle_unit_delete(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    """Handle unit.delete operation."""
    unit_id = uuid.UUID(payload["id"])
    result = await db.execute(select(Unit).where(Unit.id == unit_id))
    unit = result.scalar_one_or_none()

    if not unit:
        return {"error": "Unit not found"}

    unit.status = "retired"
    unit.updated_at = func.now()
    await db.flush()
    return {"id": str(unit_id), "status": "retired"}


async def handle_service_create(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    """Handle service.create operation."""
    service = ServiceRecord(
        id=uuid.UUID(payload["id"]),
        structure_id=uuid.UUID(payload["structureId"]),
        unit_id=uuid.UUID(payload["unitId"]),
        type=payload["type"],
        source=payload["source"],
        supply_hours=payload["supplyHours"],
        quality=payload["quality"],
        shared_with_count=payload.get("sharedWithCount", 0),
    )
    db.add(service)
    await db.flush()
    return {"id": str(service.id)}


async def handle_service_update(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    """Handle service.update operation."""
    service_id = uuid.UUID(payload["id"])
    result = await db.execute(select(ServiceRecord).where(ServiceRecord.id == service_id))
    service = result.scalar_one_or_none()

    if not service:
        return {"error": "Service record not found"}

    updatable_fields = ["type", "source", "supplyHours", "quality", "sharedWithCount"]
    for field in updatable_fields:
        if field in payload:
            setattr(service, field, payload[field])

    service.updated_at = func.now()
    await db.flush()
    return {"id": str(service_id), "status": "applied"}


async def handle_service_delete(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    """Handle service.delete operation."""
    service_id = uuid.UUID(payload["id"])
    result = await db.execute(select(ServiceRecord).where(ServiceRecord.id == service_id))
    service = result.scalar_one_or_none()

    if not service:
        return {"error": "Service record not found"}

    await db.delete(service)
    await db.flush()
    return {"id": str(service_id), "status": "deleted"}


async def handle_trace_submit(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    """Handle trace.submit operation."""
    trace = Trace(
        id=uuid.UUID(payload["id"]),
        structure_id=uuid.UUID(payload["structureId"]),
        device_id=device.id,
        start_access_point_id=uuid.UUID(payload["startAccessPointId"]) if payload.get("startAccessPointId") else None,
        end_entrance_id=uuid.UUID(payload["endEntranceId"]) if payload.get("endEntranceId") else None,
        geometry=payload["geometry"],
        fixes=payload["fixes"],
        gaps=payload.get("gaps", []),
    )
    db.add(trace)
    await db.flush()
    return {"id": str(trace.id)}


async def handle_photo_attach(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    """Handle photo.attach operation (declare photo for upload)."""
    entrance = None
    if "photo" in payload:
        owner_id = uuid.UUID(payload["ownerId"])
        if payload["ownerType"] == "structure":
            structure_id = owner_id
        elif payload["ownerType"] == "entrance":
            entrance = await db.get(Entrance, owner_id)
            if entrance is None:
                return {"error": "NOT_FOUND"}
            structure_id = entrance.structure_id
        else:
            return {"error": "VALIDATION_ERROR"}
        declaration = payload["photo"]
        payload = {
            "id": declaration["photoId"], "structureId": str(structure_id),
            "sha256": declaration["sha256"], "sizeBytes": declaration["sizeBytes"],
            "contentType": "image/jpeg",
        }
    photo = Photo(
        id=uuid.UUID(payload["id"]),
        structure_id=uuid.UUID(payload["structureId"]),
        uploaded_by=device.id,
        sha256=payload["sha256"],
        original_path="",  # Will be set on upload
        thumbnail_path="",
        size_bytes=payload["sizeBytes"],
        content_type=payload["contentType"],
    )
    db.add(photo)
    await db.flush()
    if entrance is not None:
        entrance.photo_id = photo.id
    return {"id": str(photo.id), "uploadUrl": f"/photos/{photo.id}/upload"}


async def handle_grievance_create(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    """Handle grievance.create operation."""
    grievance = Grievance(
        id=uuid.UUID(payload["id"]),
        structure_id=uuid.UUID(payload["structureId"]),
        client_id=uuid.UUID(payload["clientId"]),
        source=payload["source"],
        source_device_id=device.id,
        source_account_id=device.account_id,
        weight=payload.get("weight", 0.1),
        position=payload.get("position"),
        photo_ids=payload.get("photoIds", []),
        description=payload.get("description"),
    )
    db.add(grievance)
    await db.flush()
    return {"id": str(grievance.id)}


async def handle_task_complete(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    """Handle task.complete operation."""
    task_id = uuid.UUID(payload["taskId"])
    result = await db.execute(select(Task).where(Task.id == task_id))
    task = result.scalar_one_or_none()

    if not task:
        return {"error": "Task not found"}

    task.status = TaskStatus.completed
    task.completed_at = func.now()
    task.completed_by = device.account_id
    task.verification_method = payload.get("verificationMethod", "mapper_visit")

    # Update structure's last_verified
    structure_result = await db.execute(select(Structure).where(Structure.id == task.structure_id))
    structure = structure_result.scalar_one_or_none()
    if structure:
        structure.last_verified = func.now()
        structure.verification_method = task.verification_method
        structure.needs_verification = False

    await db.flush()
    return {"id": str(task.id), "status": "completed"}


OP_HANDLERS = {
    SyncOpType.structure_create: handle_structure_create,
    SyncOpType.structure_update: handle_structure_update,
    SyncOpType.structure_delete: handle_structure_delete,
    SyncOpType.entrance_upsert: handle_entrance_upsert,
    SyncOpType.entrance_create: handle_entrance_create,
    SyncOpType.entrance_update: handle_entrance_update,
    SyncOpType.entrance_delete: handle_entrance_delete,
    SyncOpType.unit_create: handle_unit_create,
    SyncOpType.unit_update: handle_unit_update,
    SyncOpType.unit_delete: handle_unit_delete,
    SyncOpType.service_create: handle_service_create,
    SyncOpType.service_update: handle_service_update,
    SyncOpType.service_delete: handle_service_delete,
    SyncOpType.trace_submit: handle_trace_submit,
    SyncOpType.photo_attach: handle_photo_attach,
    SyncOpType.grievance_create: handle_grievance_create,
    SyncOpType.task_complete: handle_task_complete,
}


@router.post("/push", response_model=SyncPushResponse)
async def sync_push(
    request: SyncPushRequest,
    db: AsyncSession = Depends(get_registry_db),
    device: Device = Depends(mapper_sync_device),
):
    """Push queued operations from device."""
    validated = []
    for operation in request.operations:
        try:
            operation_id = uuid.UUID(operation.clientOpId)
            operation_type = SyncOpType(operation.opType)
            if operation_type == SyncOpType.consent_capture:
                return error_response(ErrorCode.VALIDATION_ERROR, status_code=422)
        except ValueError:
            return error_response(ErrorCode.VALIDATION_ERROR, status_code=422)

        try:
            payload = validated_payload(operation.opType, operation.payload)
        except ValidationError as error:
            if any(issue["type"] == "extra_forbidden" for issue in error.errors(include_input=False)):
                return error_response(ErrorCode.VALIDATION_ERROR, status_code=422)
            payload = None
        validated.append((operation, operation_id, operation_type, payload))

    # Serialize pushes for this device and cursor allocations across devices.
    await db.execute(select(Device.id).where(Device.id == device.id).with_for_update())
    await db.execute(text("LOCK TABLE change_log IN SHARE ROW EXCLUSIVE MODE"))
    cursor = await db.scalar(select(func.max(ChangeLog.cursor))) or 0
    sequence = await db.scalar(select(func.max(SyncOperation.seq)).where(SyncOperation.device_id == device.id)) or 0
    expected = sequence + 1
    results = []
    deferred = False

    for operation, operation_id, operation_type, payload in validated:
        result_fields = {"clientOpId": operation.clientOpId, "seq": operation.seq}
        if deferred:
            results.append(SyncOpResult(**result_fields, status=SyncOpStatus.deferred))
            continue

        existing = await db.scalar(select(SyncOperation).where(
            SyncOperation.device_id == device.id, SyncOperation.client_op_id == operation_id,
        ))
        if existing:
            previous = existing.result_status
            status = SyncOpStatus.duplicate if previous == SyncOpStatus.applied else previous
            saved_error = (existing.result_payload or {}).get("error")
            results.append(SyncOpResult(**result_fields, status=status or SyncOpStatus.deferred,
                                        error=saved_error if isinstance(saved_error, dict) else None))
            continue

        if operation.seq != expected:
            deferred = True
            results.append(SyncOpResult(**result_fields, status=SyncOpStatus.deferred))
            continue

        op = SyncOperation(
            device_id=device.id, client_op_id=operation_id, seq=operation.seq,
            op_type=operation_type, payload=payload or {},
        )
        db.add(op)
        await db.flush()
        outcome = SyncOpStatus.rejected
        details = {}
        error = None
        if payload is not None:
            try:
                async with db.begin_nested():
                    details = await OP_HANDLERS[operation_type](db, device, payload, operation_id)
                    if details.get("status") == "sent_for_review":
                        outcome = SyncOpStatus.sent_for_review
                    elif "error" not in details:
                        outcome = SyncOpStatus.applied
            except (IntegrityError, KeyError, ValueError, TypeError):
                details = {}

        if outcome == SyncOpStatus.rejected:
            error = {
                "code": details.get("error") if details.get("error") in {"OUTSIDE_ZONE", "NOT_FOUND", "VERSION_CONFLICT"} else ErrorCode.VALIDATION_ERROR,
                "message": "This operation could not be applied. Review the capture and try again.",
                "requestId": str(uuid.uuid4()),
            }
            op.payload = {}
            details = {"error": error}
        elif outcome == SyncOpStatus.applied:
            cursor += 1
            db.add(ChangeLog(
                cursor=cursor, table_name="sync_operations", record_id=op.id, operation="INSERT",
                new_data={"opType": operation_type.value, "payload": payload},
                device_id=device.id, sync_op_id=op.id,
            ))
        op.result_status = outcome
        op.result_payload = details
        op.processed_at = func.now()
        results.append(SyncOpResult(**result_fields, status=outcome, error=error))
        expected += 1

    await db.commit()
    return SyncPushResponse(results=results, nextExpectedSeq=expected)


@router.post("/pull", response_model=SyncPullResponse)
async def sync_pull(
    request: SyncPullRequest,
    db: AsyncSession = Depends(get_registry_db),
    device: Device = Depends(mapper_sync_device),
):
    """Pull the requesting device's changes after its cursor."""
    try:
        cursor = int(request.cursor) if request.cursor is not None else 0
        if not 0 <= cursor < 2**63:
            raise ValueError
    except ValueError:
        return error_response("CURSOR_INVALID", status_code=422)
    limit = request.limit

    # Get changes since cursor
    query = select(ChangeLog).where(ChangeLog.cursor > cursor, ChangeLog.device_id == device.id).order_by(ChangeLog.cursor).limit(limit + 1)
    result = await db.execute(query)
    changes = result.scalars().all()

    has_more = len(changes) > limit
    if has_more:
        changes = changes[:limit]
        next_cursor = str(changes[-1].cursor)
    else:
        next_cursor = str(changes[-1].cursor) if changes else str(cursor)

    operations = []
    for change in changes:
        operations.append({
            "cursor": change.cursor,
            "table": change.table_name,
            "recordId": str(change.record_id),
            "operation": change.operation,
            "data": change.new_data,
        })

    return SyncPullResponse(
        operations=operations,
        nextCursor=next_cursor if has_more else None,
        hasMore=has_more,
    )


SYNC_ENTITIES = {
    "structure.create": ("structure", Structure, structure_data),
    "structure.update": ("structure", Structure, structure_data),
    "structure.delete": ("structure", Structure, structure_data),
    "entrance.upsert": ("entrance", Entrance, entrance_data),
    "entrance.create": ("entrance", Entrance, entrance_data),
    "entrance.update": ("entrance", Entrance, entrance_data),
    "entrance.delete": ("entrance", Entrance, entrance_data),
    "photo.attach": ("photo", Photo, photo_data),
}


@router.get("/pull")
async def pull_changes(
    cursor: str,
    limit: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(get_registry_db),
    device: Device = Depends(mapper_sync_device),
):
    try:
        after = int(cursor)
        if not 0 <= after < 2**63:
            raise ValueError
    except ValueError:
        return error_response("CURSOR_INVALID", status_code=422)

    rows = (await db.execute(
        select(ChangeLog.cursor, SyncOperation.op_type, SyncOperation.result_payload)
        .join(SyncOperation, ChangeLog.sync_op_id == SyncOperation.id)
        .where(
            ChangeLog.cursor > after, ChangeLog.device_id == device.id,
            SyncOperation.op_type.in_([SyncOpType(name) for name in SYNC_ENTITIES]),
        )
        .order_by(ChangeLog.cursor).limit(limit + 1)
    )).all()

    changes = []
    for sequence, operation, result in rows[:limit]:
        entity_type, model, serialize = SYNC_ENTITIES[operation.value]
        entity_id = uuid.UUID(result["id"])
        record = await db.get(model, entity_id)
        archived = record is None or operation == SyncOpType.structure_delete or (
            isinstance(record, Photo) and record.deleted_at is not None
        )
        change = {"cursor": str(sequence), "entityType": entity_type, "entityId": entity_id,
                  "action": "archive" if archived else "upsert"}
        if not archived:
            change["data"] = serialize(record)
        changes.append(change)
    return {"changes": changes, "nextCursor": changes[-1]["cursor"] if changes else str(after),
            "hasMore": len(rows) > limit}


class DevicePendingCounts(BaseModel):
    pendingOps: int = Field(ge=0)
    pendingPhotos: int = Field(ge=0)
    pendingConsents: int = Field(ge=0)
    reportedAt: datetime


@router.post("/status")
async def report_sync_status(
    counts: DevicePendingCounts,
    db: AsyncSession = Depends(get_registry_db),
    device: Device = Depends(mapper_sync_device),
):
    device.pending_ops_count = counts.pendingOps
    device.pending_photos_count = counts.pendingPhotos
    device.pending_consents_count = counts.pendingConsents
    device.pending_reported_at = counts.reportedAt
    device.last_seen_at = func.now()
    latest_seq = await db.scalar(select(func.max(SyncOperation.seq)).where(SyncOperation.device_id == device.id))
    cursor = await db.scalar(select(func.max(ChangeLog.cursor)).where(ChangeLog.device_id == device.id))
    await db.commit()
    return {"deviceStatus": "active", "lastAppliedSeq": latest_seq or 0, "serverCursor": str(cursor or 0)}
