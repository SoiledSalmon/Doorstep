"""Scoped service measurements, verification, and privacy-preserving archive."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from statistics import median
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_registry_db
from app.errors import error_response
from app.models import Account, AuditLog, Grievance, GrievanceStatus, ServiceRecord, Structure, StructureStatus, Unit, Zone
from app.registry_data import service_data
from app.registry_edits import Intent, lock_cursor, log_entities
from app.security import require_reviewer

router = APIRouter(tags=["registry"])


async def locate_service(db, body):
    unit = await db.get(Unit, UUID(body["unitId"])) if body.get("unitId") else None
    if body.get("unitId") and (not unit or unit.status != "active"):
        return None, None
    structure_id = UUID(body["structureId"]) if body.get("structureId") else unit.structure_id if unit else None
    structure = await db.get(Structure, structure_id) if structure_id else None
    if not structure or structure.status == StructureStatus.retired or (unit and unit.structure_id != structure.id):
        return None, None
    return structure, unit


async def upsert_service(db, body):
    structure, unit = await locate_service(db, body)
    if not structure:
        return {"error": "NOT_FOUND"}
    source = body["source"].strip()
    if not source:
        return {"error": "VALIDATION_ERROR"}
    key = UUID(body["serviceRecordId"])
    record = await db.get(ServiceRecord, key, with_for_update=True)
    unit_id = unit.id if unit else None
    if record and (record.archived_at or record.unit_id != unit_id or record.structure_id != structure.id):
        return {"error": "VERSION_CONFLICT"}
    if not record:
        record = ServiceRecord(id=key, structure_id=structure.id, unit_id=unit_id)
        db.add(record)
    record.type = body["type"]
    record.source = source
    for wire, attr in {"supplyHours": "supply_hours", "quality": "quality", "sharedWithCount": "shared_with_count"}.items():
        if wire in body:
            setattr(record, attr, body[wire])
    record.last_verified = datetime.now(timezone.utc)
    record.verification_method = "mapper_visit"
    await db.flush()
    return {"id": str(key)}


async def verify_service(db, body):
    record = await db.get(ServiceRecord, UUID(body["serviceRecordId"]), with_for_update=True)
    if not record or record.archived_at:
        return {"error": "NOT_FOUND"}
    structure = await db.get(Structure, record.structure_id)
    if not structure or structure.status == StructureStatus.retired:
        return {"error": "VERSION_CONFLICT"}
    if body["stillTrue"]:
        record.last_verified = datetime.now(timezone.utc)
        record.verification_method = "still_true_check"
    else:
        had_flag = structure.needs_verification
        structure.needs_verification = True
        if not had_flag:
            return {"id": str(record.id), "structureId": str(structure.id)}
    await db.flush()
    return {"id": str(record.id)}


@router.get("/structures/{structure_id}/service-records")
async def list_service_records(structure_id: UUID, db: AsyncSession = Depends(get_registry_db),
                               actor: Account = Depends(require_reviewer)):
    if not await db.get(Structure, structure_id):
        raise HTTPException(404)
    records = (await db.scalars(select(ServiceRecord).where(ServiceRecord.structure_id == structure_id)
                                .order_by(ServiceRecord.created_at.desc(), ServiceRecord.id))).all()
    return [service_data(record) for record in records]


class Archive(BaseModel):
    grievanceId: UUID


@router.post("/structures/{structure_id}/service-records/archive")
async def archive(structure_id: UUID, body: Archive, intent: Intent, db: AsyncSession = Depends(get_registry_db),
                  actor: Account = Depends(require_reviewer)):
    await lock_cursor(db)
    structure = await db.get(Structure, structure_id)
    grievance = await db.get(Grievance, body.grievanceId)
    if not structure or not grievance or grievance.structure_id != structure.id:
        raise HTTPException(404)
    if (grievance.report_info or {}).get("category") != "removal_request" or grievance.status != GrievanceStatus.confirmed:
        return error_response("VALIDATION_ERROR", status_code=422)
    records = (await db.scalars(select(ServiceRecord).where(ServiceRecord.structure_id == structure.id,
                      ServiceRecord.archived_at.is_(None), ServiceRecord.unit_id.is_not(None)).with_for_update())).all()
    now = datetime.now(timezone.utc)
    for record in records:
        record.archived_at = now
    if records:
        await log_entities(db, structure.zone_id, actor.id, [("service_records", row.id, "DELETE") for row in records])
        db.add(AuditLog(account_id=actor.id, action="service.detail_archived", target_type="structure", target_id=structure.id,
                        details={"grievanceId": str(grievance.id), "count": len(records)}))
    await db.commit()
    return {"archived": len(records)}


@router.get("/stats/services")
async def stats(zone_id: UUID = Query(alias="zoneId"), db: AsyncSession = Depends(get_registry_db),
                actor: Account = Depends(require_reviewer)):
    if not await db.get(Zone, zone_id):
        raise HTTPException(404)
    rows = (await db.scalars(select(ServiceRecord).join(Structure).where(
        Structure.zone_id == zone_id, Structure.status == StructureStatus.confirmed, ServiceRecord.archived_at.is_(None),
    ))).all()
    groups = defaultdict(list)
    for row in rows:
        groups[row.type].append(row)
    values = []
    for name, records in sorted(groups.items()):
        hours = [item.supply_hours for item in records if item.supply_hours is not None]
        values.append({"type": name, "unitCount": len({item.unit_id for item in records if item.unit_id}),
                       "medianSupplyHours": median(hours) if hours else None,
                       "qualityCounts": dict(Counter(item.quality for item in records if item.quality))})
    return {"zoneId": zone_id, "byType": values}