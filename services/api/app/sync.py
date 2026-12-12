from app.task_records import evidence_event, evidence_for, package_task
from fastapi import APIRouter, Depends, HTTPException, status, Header, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, or_, text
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
    Account, AccountRole, Zone, AccessPoint,
)
from app.errors import ErrorCode, error_response
from app.grievances import Report, resolve_staff_target, write_report
from app.dispatch import sign
from app.sync_payloads import validated_payload
from app.code_module import detect_duplicates, create_duplicate_candidate
from app.live import append_event
from app.zone_scope import assigned_zones
from app.registry_edits import apply_mapper_edit
from app.service_records import locate_service, upsert_service, verify_service
from app.registry_data import access_point_data, zone_data, service_data, retired_code_data, entrance_data, photo_data, structure_data, unit_data, version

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
        photo_missing=payload.get("photoMissing", False),
        created_by=device.account_id,
    )
    db.add(structure)
    await db.flush()
    await flag_duplicate_signals(db, structure)
    await append_event(db, "review.item_added", {"structureId": str(structure.id)})
    return {"id": str(structure.id), "status": structure.status.value}


async def flag_duplicate_signals(db, structure):
    by_structure = {}
    for signal in await detect_duplicates(db, structure):
        other_id = uuid.UUID(signal.pop("structureId"))
        by_structure.setdefault(other_id, []).append(signal)
    for other_id, signals in by_structure.items():
        await create_duplicate_candidate(db, structure.id, other_id, signals)


async def handle_candidate_confirm(db, device, payload, client_op_id):
    candidate = await db.get(Structure, uuid.UUID(payload["structureId"]), with_for_update=True)
    if candidate is None:
        return {"error": "NOT_FOUND"}
    if candidate.source != "bootstrap" or candidate.status != StructureStatus.candidate:
        return {"error": "VERSION_CONFLICT"}
    footprint = payload.get("adjustedFootprint")
    if footprint:
        geometry = shape(footprint)
        zone = await db.get(Zone, candidate.zone_id)
        if not geometry.is_valid or geometry.is_empty or not shape(zone.boundary).covers(geometry):
            return {"error": "OUTSIDE_ZONE"}
        candidate.footprint = footprint
        candidate.centroid = {"type": "Point", "coordinates": [geometry.centroid.x, geometry.centroid.y]}
    for field in ("material", "floors", "colour"):
        if payload.get(field) is not None:
            setattr(candidate, field, payload[field])
    if "landmarkName" in payload:
        candidate.landmark_name = payload["landmarkName"]
    candidate.photo_missing = payload.get("photoMissing", False)
    candidate.bootstrap_outcome = "adjusted" if footprint else "confirmed"
    candidate.status = StructureStatus.pending_review
    candidate.created_by = device.account_id
    await db.flush()
    await flag_duplicate_signals(db, candidate)
    await append_event(db, "review.item_added", {"structureId": str(candidate.id)})
    return {"id": str(candidate.id)}


async def handle_candidate_reject(db, device, payload, client_op_id):
    candidate = await db.get(Structure, uuid.UUID(payload["structureId"]), with_for_update=True)
    if candidate is None:
        return {"error": "NOT_FOUND"}
    if candidate.source != "bootstrap" or candidate.status != StructureStatus.candidate:
        return {"error": "VERSION_CONFLICT"}
    candidate.status = StructureStatus.retired
    candidate.bootstrap_outcome = "rejected"
    db.add(AuditLog(account_id=device.account_id, action="candidate.reject", target_type="structure",
                    target_id=candidate.id, details={"reason": payload["reason"]}))
    await db.flush()
    return {"id": str(candidate.id)}


async def handle_structure_update(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    return await apply_mapper_edit(db, device, payload)


async def handle_structure_delete(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    """Handle structure.delete operation."""
    structure_id = uuid.UUID(payload["id"])
    result = await db.execute(select(Structure).where(Structure.id == structure_id))
    structure = result.scalar_one_or_none()

    if not structure:
        return {"error": "Structure not found"}

    if structure.code or structure.status == StructureStatus.confirmed:
        return {"error": "VERSION_CONFLICT"}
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
    entry.photo_missing = payload.get("photoMissing", False)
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
        photo_missing=payload.get("photoMissing", False),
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


async def handle_unit_upsert(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    structure_id = uuid.UUID(payload["structureId"])
    structure = await db.get(Structure, structure_id)
    if not structure or structure.status == StructureStatus.retired:
        return {"error": "NOT_FOUND"}
    entrance_id = uuid.UUID(payload["entranceId"]) if payload.get("entranceId") else None
    if entrance_id is not None:
        entrance = await db.get(Entrance, entrance_id)
        if not entrance or entrance.structure_id != structure_id:
            return {"error": "VALIDATION_ERROR"}
    unit_id = uuid.UUID(payload["unitId"])
    unit = await db.get(Unit, unit_id, with_for_update=True)
    if unit is not None and (
        unit.structure_id != structure_id or unit.status != "active" or payload.get("baseVersion") != version(unit)
    ):
        return {"error": "VERSION_CONFLICT"}
    if unit is None:
        if payload.get("baseVersion") is not None:
            return {"error": "NOT_FOUND"}
        unit = Unit(id=unit_id, structure_id=structure_id)
        db.add(unit)
    unit.number = payload["number"]
    unit.label = payload.get("label") or ""
    unit.entrance_id = entrance_id
    await db.flush()
    return {"id": str(unit.id)}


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
    unit = await db.get(Unit, uuid.UUID(payload["unitId"]))
    if not unit or unit.structure_id != uuid.UUID(payload["structureId"]) or unit.status != "active":
        return {"error": "NOT_FOUND"}
    service = ServiceRecord(
        id=uuid.UUID(payload["id"]),
        structure_id=uuid.UUID(payload["structureId"]),
        unit_id=uuid.UUID(payload["unitId"]),
        type=payload["type"],
        source="mapper",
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

    service.archived_at = datetime.now(timezone.utc)
    await db.flush()
    return {"id": str(service_id), "status": "deleted"}


async def handle_trace_submit(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    structure_id = uuid.UUID(payload["structureId"]) if payload.get("structureId") else None
    structure = await db.get(Structure, structure_id) if structure_id else None
    zone_id = uuid.UUID(payload["zoneId"]) if "zoneId" in payload else structure.zone_id if structure else None
    if zone_id is None or not await db.get(Zone, zone_id):
        return {"error": "NOT_FOUND"}
    start_access_id = uuid.UUID(payload["startAccessPointId"]) if payload.get("startAccessPointId") else None
    entrance_id = uuid.UUID(payload["endEntranceId"]) if payload.get("endEntranceId") else None
    if start_access_id:
        gate = await db.get(AccessPoint, start_access_id)
        if gate is None or gate.zone_id != zone_id:
            return {"error": "VALIDATION_ERROR"}
    if entrance_id:
        entrance = await db.get(Entrance, entrance_id)
        building = await db.get(Structure, entrance.structure_id) if entrance else None
        if building is None or building.zone_id != zone_id:
            return {"error": "VALIDATION_ERROR"}
    fixes = payload["fixes"]
    start = datetime.fromisoformat(payload["startedAt"]) if payload.get("startedAt") else None
    end = datetime.fromisoformat(payload["endedAt"]) if payload.get("endedAt") else None
    if any(time and time.tzinfo is None for time in (start, end)) or (start and end and end < start):
        return {"error": "VALIDATION_ERROR"}
    trace = Trace(
        id=uuid.UUID(payload.get("traceId") or payload["id"]), zone_id=zone_id, structure_id=structure_id,
        device_id=device.id, start_access_point_id=start_access_id, end_entrance_id=entrance_id,
        purpose=payload.get("purpose", "walk"), started_at=start, ended_at=end, complete=payload.get("complete", True),
        geometry=payload.get("geometry") or {"type": "LineString", "coordinates": [[fix["lon"], fix["lat"]] for fix in fixes]},
        fixes=fixes, gaps=payload.get("gaps", []),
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
        entrance.photo_missing = False
    else:
        structure = await db.get(Structure, photo.structure_id)
        if structure:
            structure.photo_missing = False
    return {"id": str(photo.id), "uploadUrl": f"/photos/{photo.id}/upload"}


async def handle_grievance_create(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    """Handle grievance.create operation."""
    if "input" in payload:
        body = Report.model_validate(payload["input"])
        structure, unit, error = await resolve_staff_target(db, body.target)
        if error:
            return {"error": "NOT_FOUND"}
        if structure.zone_id not in await assigned_zones(db, device.account_id):
            return {"error": "ZONE_NOT_ASSIGNED"}
        if await db.get(Grievance, uuid.UUID(payload["grievanceId"])):
            return {"error": "VERSION_CONFLICT"}
        report, error = await write_report(db, body, structure, unit, client_op_id, "mapper",
            sign("report-actor", device.account_id), account_id=device.account_id, device_id=device.id,
            report_id=uuid.UUID(payload["grievanceId"]))
        return {"id": str(report.id), "zoneId": structure.zone_id} if report else {"error": "VALIDATION_ERROR"}

    grievance = Grievance(
        id=uuid.UUID(payload["id"]),
        structure_id=uuid.UUID(payload["structureId"]),
        client_id=uuid.UUID(payload["clientId"]),
        source=payload["source"],
        source_device_id=device.id,
        source_account_id=device.account_id,
        weight=0.1,
        position=payload.get("position"),
        photo_ids=payload.get("photoIds", []),
        description=payload.get("description"),
    )
    db.add(grievance)
    await db.flush()
    return {"id": str(grievance.id)}


async def handle_task_complete(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    task = await db.get(Task, uuid.UUID(payload["taskId"]), with_for_update=True)
    if not task or task.assigned_to not in (None, device.account_id):
        return {"error": "NOT_FOUND"}
    if task.status in (TaskStatus.completed, TaskStatus.cancelled):
        return {"error": "VERSION_CONFLICT"}
    structure = await db.get(Structure, task.structure_id) if task.structure_id else None
    if (not structure and not task.zone_id) or (structure and structure.status == StructureStatus.retired):
        return {"error": "VERSION_CONFLICT"}
    outcome = payload.get("result", "verified_unchanged")
    photo_ids = set(payload.get("evidencePhotoIds") or [])
    if len(payload.get("note") or "") > 1000 or len(photo_ids) > 10:
        return {"error": "VALIDATION_ERROR"}
    if photo_ids:
        actual = await db.scalars(select(Photo.id).where(Photo.id.in_([uuid.UUID(key) for key in photo_ids]),
                                                        Photo.structure_id == (structure.id if structure else None), Photo.deleted_at.is_(None)))
        if {str(key) for key in actual.all()} != photo_ids:
            return {"error": "VALIDATION_ERROR"}
    event = evidence_event("mapper_observation", {"refId": str(task.id), "refType": "task",
                           **{key: payload[key] for key in ("position", "note") if payload.get(key)},
                           "photoIds": sorted(photo_ids)}, event_id=client_op_id)
    existing = [{**item, "createdAt": item["createdAt"].isoformat()} if isinstance(item["createdAt"], datetime) else item
                for item in evidence_for(task)]
    task.evidence = {**(task.evidence or {}), "result": outcome, "events": [*existing, event]}
    task.status = TaskStatus.completed
    task.completed_at = func.now()
    task.completed_by = device.account_id
    task.verification_method = "mapper_visit"
    if structure and outcome in {"verified_unchanged", "corrected"}:
        structure.last_verified = func.now()
        structure.verification_method = "mapper_visit"
        structure.needs_verification = False
    elif structure and outcome in {"not_found", "demolished"}:
        structure.needs_verification = True
    await db.flush()
    return {"id": str(task.id), "structureId": str(structure.id) if structure else None}


OP_HANDLERS = {
    SyncOpType.structure_create: handle_structure_create,
    SyncOpType.candidate_confirm: handle_candidate_confirm,
    SyncOpType.candidate_reject: handle_candidate_reject,
    SyncOpType.structure_update: handle_structure_update,
    SyncOpType.structure_delete: handle_structure_delete,
    SyncOpType.entrance_upsert: handle_entrance_upsert,
    SyncOpType.entrance_create: handle_entrance_create,
    SyncOpType.entrance_update: handle_entrance_update,
    SyncOpType.entrance_delete: handle_entrance_delete,
    SyncOpType.unit_upsert: handle_unit_upsert,
    SyncOpType.unit_create: handle_unit_create,
    SyncOpType.unit_update: handle_unit_update,
    SyncOpType.unit_delete: handle_unit_delete,
    SyncOpType.service_record_upsert: lambda db, device, payload, op_id: upsert_service(db, payload),
    SyncOpType.service_record_verify: lambda db, device, payload, op_id: verify_service(db, payload),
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

    zones = set(await assigned_zones(db, device.account_id))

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
        zone_id = None
        if payload is not None:
            try:
                async with db.begin_nested():
                    zone_id = await capture_zone(db, operation_type, payload)
                    if zone_id is not None and zone_id not in zones:
                        details = {"error": "ZONE_NOT_ASSIGNED"}
                    else:
                        callbacks_payload = {**payload, "recordedAt": operation.capturedAt.isoformat()} if (
                            operation_type == SyncOpType.structure_update and operation.capturedAt and operation.capturedAt.tzinfo
                        ) else payload
                        details = await OP_HANDLERS[operation_type](db, device, callbacks_payload, operation_id)
                    if details.get("status") == "sent_for_review":
                        outcome = SyncOpStatus.sent_for_review
                    elif "error" not in details:
                        outcome = SyncOpStatus.applied
            except (IntegrityError, KeyError, ValueError, TypeError):
                details = {}

        if outcome == SyncOpStatus.rejected:
            error = {
                "code": details.get("error") if details.get("error") in {"OUTSIDE_ZONE", "NOT_FOUND", "VERSION_CONFLICT", "ZONE_NOT_ASSIGNED"} else ErrorCode.VALIDATION_ERROR,
                "message": "This operation could not be applied. Review the capture and try again.",
                "requestId": str(uuid.uuid4()),
            }
            op.payload = {}
            details = {"error": error}
        elif outcome == SyncOpStatus.applied:
            if operation_type == SyncOpType.grievance_create and details.get("zoneId"):
                zone_id = details.pop("zoneId")
                await db.flush()
                cursor = await db.scalar(select(func.max(ChangeLog.cursor))) or 0
            cursor += 1
            db.add(ChangeLog(
                cursor=cursor, zone_id=zone_id, table_name="sync_operations", record_id=op.id, operation="INSERT",
                new_data={"opType": operation_type.value, "payload": payload},
                device_id=device.id, sync_op_id=op.id,
            ))
            if operation_type in (SyncOpType.task_complete, SyncOpType.service_record_verify) and details.get("structureId"):
                cursor += 1
                db.add(ChangeLog(cursor=cursor, zone_id=zone_id, table_name="structures",
                                 record_id=uuid.UUID(details["structureId"]), operation="UPDATE", device_id=device.id))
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


async def capture_zone(db, operation, payload):
    kind = operation.value.split(".", 1)[0]
    if operation in {SyncOpType.structure_create, SyncOpType.trace_submit} and "zoneId" in payload:
        return uuid.UUID(payload["zoneId"])
    if operation == SyncOpType.photo_attach and "ownerType" in payload:
        owner_id = uuid.UUID(payload["ownerId"])
        if payload["ownerType"] == "structure":
            structure = await db.get(Structure, owner_id)
            return structure.zone_id if structure else None
        if payload["ownerType"] == "entrance":
            entrance = await db.get(Entrance, owner_id)
            structure = await db.get(Structure, entrance.structure_id) if entrance else None
            return structure.zone_id if structure else None
        return None
    if operation == SyncOpType.service_record_upsert:
        structure, _ = await locate_service(db, payload)
        return structure.zone_id if structure else None
    if operation == SyncOpType.service_record_verify or kind == "service" and operation != SyncOpType.service_create:
        record = await db.get(ServiceRecord, uuid.UUID(payload.get("serviceRecordId") or payload["id"]))
        structure = await db.get(Structure, record.structure_id) if record else None
        return structure.zone_id if structure else None
    if operation == SyncOpType.task_complete:
        task = await db.get(Task, uuid.UUID(payload["taskId"]))
        if task and task.zone_id:
            return task.zone_id
        structure = await db.get(Structure, task.structure_id) if task and task.structure_id else None
        return structure.zone_id if structure else None
    structure_id = payload.get("structureId")
    if not structure_id and kind == "structure":
        structure_id = payload.get("id")
    if not structure_id and kind in {"entrance", "unit"}:
        item = await db.get(Entrance if kind == "entrance" else Unit, uuid.UUID(payload["id"]))
        structure_id = str(item.structure_id) if item else None
    structure = await db.get(Structure, uuid.UUID(structure_id)) if structure_id else None
    return structure.zone_id if structure else None


DIRECT_ENTITIES = {
    "zones": ("zone", Zone, zone_data),
    "access_points": ("access_point", AccessPoint, access_point_data),
    "structures": ("structure", Structure, structure_data),
    "entrances": ("entrance", Entrance, entrance_data),
    "units": ("unit", Unit, unit_data),
    "photos": ("photo", Photo, photo_data),
    "tasks": ("task", Task, package_task),
    "retired_codes": ("retired_code", RetiredCode, retired_code_data),
    "service_records": ("service_record", ServiceRecord, service_data),
}


SYNC_ENTITIES = {
    "structure.create": ("structure", Structure, structure_data),
    "candidate.confirm": ("structure", Structure, structure_data),
    "candidate.reject": ("structure", Structure, structure_data),
    "structure.update": ("structure", Structure, structure_data),
    "structure.delete": ("structure", Structure, structure_data),
    "entrance.upsert": ("entrance", Entrance, entrance_data),
    "entrance.create": ("entrance", Entrance, entrance_data),
    "entrance.update": ("entrance", Entrance, entrance_data),
    "entrance.delete": ("entrance", Entrance, entrance_data),
    "unit.upsert": ("unit", Unit, unit_data),
    "unit.create": ("unit", Unit, unit_data),
    "unit.update": ("unit", Unit, unit_data),
    "unit.delete": ("unit", Unit, unit_data),
    "photo.attach": ("photo", Photo, photo_data),
    "task.complete": ("task", Task, package_task),
    "service_record.upsert": ("service_record", ServiceRecord, service_data),
    "service_record.verify": ("service_record", ServiceRecord, service_data),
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
        select(ChangeLog, SyncOperation.op_type, SyncOperation.result_payload)
        .outerjoin(SyncOperation, ChangeLog.sync_op_id == SyncOperation.id)
        .where(
            ChangeLog.cursor > after, ChangeLog.zone_id.in_(await assigned_zones(db, device.account_id)),
            or_(SyncOperation.op_type.in_([SyncOpType(name) for name in SYNC_ENTITIES]),
                and_(ChangeLog.sync_op_id.is_(None), ChangeLog.table_name.in_(DIRECT_ENTITIES))),
        )
        .order_by(ChangeLog.cursor).limit(limit + 1)
    )).all()

    changes = []
    for entry, operation, result in rows[:limit]:
        if operation:
            entity_type, model, serialize = SYNC_ENTITIES[operation.value]
            entity_id = uuid.UUID(result["id"])
        else:
            entity_type, model, serialize = DIRECT_ENTITIES[entry.table_name]
            entity_id = entry.record_id
        record = await db.get(model, entity_id)
        archived = entry.operation == "DELETE" or record is None or operation in {SyncOpType.structure_delete, SyncOpType.unit_delete, SyncOpType.candidate_reject} or (
            isinstance(record, Photo) and record.deleted_at is not None
        ) or (isinstance(record, ServiceRecord) and record.archived_at is not None) or (isinstance(record, Task) and record.assigned_to not in (None, device.account_id))
        change = {"cursor": str(entry.cursor), "entityType": entity_type, "entityId": entity_id,
                  "action": "archive" if archived else "upsert"}
        if isinstance(record, RetiredCode):
            change["entityId"] = record.code
        if not archived:
            if isinstance(record, Task):
                structure = await db.get(Structure, record.structure_id) if record.structure_id else None
                change["data"] = serialize(record, entry.zone_id, structure)
            else:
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
    cursor = await db.scalar(select(func.max(ChangeLog.cursor)).where(
        ChangeLog.zone_id.in_(await assigned_zones(db, device.account_id))
    ))
    await db.commit()
    return {"deviceStatus": "active", "lastAppliedSeq": latest_seq or 0, "serverCursor": str(cursor or 0)}
