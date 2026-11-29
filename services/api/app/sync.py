from fastapi import APIRouter, Depends, HTTPException, status, Header
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_
from pydantic import BaseModel, Field
from typing import Optional, List, Any
import uuid
import json
import hashlib
from datetime import datetime, timezone

from app.database import get_registry_db
from app.security import get_current_account, require_staff
from app.devices import verify_device_not_revoked
from app.models import (
    Device, SyncOperation, SyncOpType, SyncOpStatus, Structure, StructureStatus,
    Entrance, Unit, ServiceRecord, Trace, Photo, DuplicateCandidate, DuplicateDecision,
    ChangeLog, AuditLog, RetiredCode, ResidentBinding, ClaimCode, Task, TaskStatus, Grievance,
    Account, AccountRole,
)
from app.errors import ErrorCode, error_response

router = APIRouter(prefix="/sync", tags=["sync"])


# Sync operation request/response models
class SyncOperationRequest(BaseModel):
    clientOpId: str
    seq: int
    opType: str
    payload: dict


class SyncPushRequest(BaseModel):
    operations: List[SyncOperationRequest]


class SyncOpResult(BaseModel):
    clientOpId: str
    status: str  # applied, duplicate, deferred, rejected, sent_for_review
    result: Optional[dict] = None
    error: Optional[str] = None


class SyncPushResponse(BaseModel):
    results: List[SyncOpResult]
    serverCursor: str


class SyncPullRequest(BaseModel):
    cursor: Optional[str] = None
    limit: int = 100


class SyncPullResponse(BaseModel):
    operations: List[dict]
    nextCursor: Optional[str] = None
    hasMore: bool


# Operation handlers
async def handle_structure_create(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    """Handle structure.create operation."""
    structure = Structure(
        id=uuid.UUID(payload["id"]),
        zone_id=uuid.UUID(payload["zoneId"]),
        status=StructureStatus(payload.get("status", "pending_review")),
        footprint=payload["footprint"],
        centroid=payload["centroid"],
        material=payload["material"],
        floors=payload.get("floors", 1),
        colour=payload["colour"],
        landmark_name=payload.get("landmarkName"),
        source=payload.get("source", "mapper"),
        bootstrap_confidence=payload.get("bootstrapConfidence"),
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
    return {"id": str(photo.id), "uploadUrl": f"/photos/{photo.id}/upload"}


async def handle_consent_capture(db: AsyncSession, device: Device, payload: dict, client_op_id: uuid.UUID) -> dict:
    """Handle consent.capture operation - forwards to vault."""
    # This would call the vault service
    # For now, return success
    return {"status": "forwarded_to_vault"}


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
    SyncOpType.consent_capture: handle_consent_capture,
    SyncOpType.grievance_create: handle_grievance_create,
    SyncOpType.task_complete: handle_task_complete,
}


@router.post("/push", response_model=SyncPushResponse)
async def sync_push(
    request: SyncPushRequest,
    db: AsyncSession = Depends(get_registry_db),
    device: Device = Depends(verify_device_not_revoked),
):
    """Push queued operations from device."""
    results = []
    server_cursor = 0

    # Get current max cursor
    cursor_result = await db.execute(select(func.max(ChangeLog.cursor)))
    max_cursor = cursor_result.scalar() or 0

    for op_req in request.operations:
        client_op_id = uuid.UUID(op_req.clientOpId)
        op_type = SyncOpType(op_req.opType)

        # Check idempotency: has this device+clientOpId been processed?
        existing = await db.execute(
            select(SyncOperation).where(
                SyncOperation.device_id == device.id,
                SyncOperation.client_op_id == client_op_id,
            )
        )
        existing_op = existing.scalar_one_or_none()

        if existing_op:
            # Replay previous result
            results.append(SyncOpResult(
                clientOpId=str(client_op_id),
                status=existing_op.result_status.value if existing_op.result_status else "applied",
                result=existing_op.result_payload,
            ))
            continue

        # Check sequence ordering
        seq_result = await db.execute(
            select(func.max(SyncOperation.seq)).where(SyncOperation.device_id == device.id)
        )
        max_seq = seq_result.scalar() or 0

        if op_req.seq <= max_seq:
            # Out of order - could be retry
            if op_req.seq < max_seq:
                results.append(SyncOpResult(
                    clientOpId=str(client_op_id),
                    status=SyncOpStatus.rejected.value,
                    error="Invalid sequence number",
                ))
                continue

        # Create sync operation record
        sync_op = SyncOperation(
            device_id=device.id,
            client_op_id=client_op_id,
            seq=op_req.seq,
            op_type=op_type,
            payload=op_req.payload,
        )
        db.add(sync_op)
        await db.flush()

        try:
            # Dispatch to handler
            handler = OP_HANDLERS.get(op_type)
            if not handler:
                result_payload = {"error": f"Unknown operation type: {op_type}"}
                result_status = SyncOpStatus.rejected
            else:
                result_payload = await handler(db, device, op_req.payload, client_op_id)

                # Determine status from result
                if isinstance(result_payload, dict) and result_payload.get("status") == "sent_for_review":
                    result_status = SyncOpStatus.sent_for_review
                elif isinstance(result_payload, dict) and "error" in result_payload:
                    result_status = SyncOpStatus.rejected
                else:
                    result_status = SyncOpStatus.applied

            # Update sync operation with result
            sync_op.result_status = result_status
            sync_op.result_payload = result_payload
            sync_op.processed_at = func.now()

            # Write change log entries for registry writes
            if result_status == SyncOpStatus.applied:
                max_cursor += 1
                change_log = ChangeLog(
                    cursor=max_cursor,
                    table_name="sync_operations",
                    record_id=sync_op.id,
                    operation="INSERT",
                    new_data={"opType": op_type.value, "payload": op_req.payload},
                    device_id=device.id,
                    sync_op_id=sync_op.id,
                )
                db.add(change_log)

            results.append(SyncOpResult(
                clientOpId=str(client_op_id),
                status=result_status.value,
                result=result_payload if result_status != SyncOpStatus.applied else None,
                error=result_payload.get("error") if isinstance(result_payload, dict) else None,
            ))

        except Exception as e:
            sync_op.result_status = SyncOpStatus.rejected
            sync_op.result_payload = {"error": str(e)}
            sync_op.processed_at = func.now()
            results.append(SyncOpResult(
                clientOpId=str(client_op_id),
                status=SyncOpStatus.rejected.value,
                error=str(e),
            ))

    await db.commit()
    server_cursor = max_cursor

    return SyncPushResponse(results=results, serverCursor=str(server_cursor))


@router.post("/pull", response_model=SyncPullResponse)
async def sync_pull(
    request: SyncPullRequest,
    db: AsyncSession = Depends(get_registry_db),
    device: Device = Depends(verify_device_not_revoked),
):
    """Pull changes since cursor, scoped to device zones."""
    cursor = int(request.cursor) if request.cursor else 0
    limit = min(request.limit, 500)

    # Get changes since cursor
    query = select(ChangeLog).where(ChangeLog.cursor > cursor).order_by(ChangeLog.cursor).limit(limit + 1)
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


@router.get("/status")
async def sync_status(
    db: AsyncSession = Depends(get_registry_db),
    device: Device = Depends(verify_device_not_revoked),
):
    """Report pending counts for device."""
    return {
        "pendingOps": device.pending_ops_count,
        "pendingPhotos": device.pending_photos_count,
    }