from app.task_records import package_task
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from datetime import datetime, timezone
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload
from app.sync import mapper_sync_device
from app.zone_scope import assigned_zones
from app.registry_data import service_data, structure_detail
from pydantic import BaseModel, Field
from typing import Optional, List
import uuid
from shapely.geometry import shape
from app.registry_admin import AccessInput, valid_boundary
from app.registry_edits import lock_cursor, log_entities
from app.errors import error_response

from app.database import get_registry_db
from app.security import get_current_account, require_admin, require_staff
from app.models import Zone, AccessPoint, Structure, StructureStatus, Account, ChangeLog, Device, RetiredCode, ServiceRecord, Task
from app.errors import ErrorCode

router = APIRouter(prefix="/zones", tags=["zones"])


class ZoneResponse(BaseModel):
    id: str
    name: str
    codePrefix: str
    boundary: dict
    createdAt: datetime
    updatedAt: datetime


class AccessPointResponse(BaseModel):
    id: str
    zoneId: str
    label: str
    kind: str
    location: dict
    status: str = 'active'


class ZonePackageResponse(BaseModel):
    zone: ZoneResponse
    accessPoints: List[AccessPointResponse]
    structures: List[dict]
    tasks: List[dict]
    retiredCodes: List[dict]
    serviceRecords: List[dict]
    generatedAt: datetime
    cursor: str


@router.get("", response_model=List[ZoneResponse])
async def list_zones(
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_staff),
):
    """List all zones."""
    from app.models import Account
    query = select(Zone).order_by(Zone.created_at.desc())
    if account.role.value == "mapper":
        query = query.where(Zone.id.in_(await assigned_zones(db, account.id)))
    result = await db.execute(query)
    zones = result.scalars().all()

    return [
        ZoneResponse(
            id=str(z.id),
            name=z.name,
            codePrefix=z.code_prefix,
            boundary=z.boundary,
            createdAt=z.created_at, updatedAt=z.updated_at or z.created_at,
        )
        for z in zones
    ]


@router.get("/{zone_id}/package", response_model=ZonePackageResponse)
async def get_zone_package(
    zone_id: uuid.UUID,
    db: AsyncSession = Depends(get_registry_db),
    device: Device = Depends(mapper_sync_device),
):
    """Snapshot the zone after taking a cursor from the same change stream."""
    if zone_id not in await assigned_zones(db, device.account_id):
        raise HTTPException(status_code=403, detail="ZONE_NOT_ASSIGNED")
    cursor = str(await db.scalar(select(func.max(ChangeLog.cursor))) or 0)
    zone = await db.get(Zone, zone_id)
    if zone is None:
        raise HTTPException(status_code=404, detail="Zone not found")

    access_points = (await db.scalars(
        select(AccessPoint).where(AccessPoint.zone_id == zone_id, AccessPoint.archived_at.is_(None)).order_by(AccessPoint.id)
    )).all()
    structures = (await db.scalars(
        select(Structure).where(Structure.zone_id == zone_id, Structure.status != StructureStatus.retired)
        .options(selectinload(Structure.entrances), selectinload(Structure.units), selectinload(Structure.photos))
        .order_by(Structure.id)
    )).all()
    retired = (await db.scalars(
        select(RetiredCode).join(Structure).where(Structure.zone_id == zone_id).order_by(RetiredCode.code)
    )).all()
    tasks = (await db.scalars(
        select(Task).outerjoin(Structure).where(
            func.coalesce(Task.zone_id, Structure.zone_id) == zone_id, (Task.assigned_to == device.account_id) | Task.assigned_to.is_(None)
        ).order_by(Task.id)
    )).all()

    structures_by_id = {item.id: item for item in structures}
    services = (await db.scalars(select(ServiceRecord).where(ServiceRecord.structure_id.in_(structures_by_id),
                                ServiceRecord.archived_at.is_(None)).order_by(ServiceRecord.id))).all()
    return ZonePackageResponse(
        zone=ZoneResponse(
            id=str(zone.id), name=zone.name, codePrefix=zone.code_prefix, boundary=zone.boundary,
            createdAt=zone.created_at, updatedAt=zone.updated_at or zone.created_at,
        ),
        accessPoints=[
            AccessPointResponse(id=str(p.id), zoneId=str(p.zone_id), label=p.label, kind=p.kind, location=p.location)
            for p in access_points
        ],
        structures=[structure_detail(structure) for structure in structures],
        retiredCodes=[
            {"code": r.code, "reason": r.reason, "replacementCode": r.replacement_code, "retiredAt": r.retired_at}
            for r in retired
        ],
        serviceRecords=[service_data(record) for record in services],
        tasks=[package_task(t, zone_id, structures_by_id.get(t.structure_id)) for t in tasks],
        cursor=cursor, generatedAt=datetime.now(timezone.utc),
    )


@router.get("/{zone_id}/access-points", response_model=List[AccessPointResponse])
async def list_access_points(
    zone_id: str,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_staff),
):
    """List access points for a zone."""
    zone_uuid = uuid.UUID(zone_id)
    result = await db.execute(select(AccessPoint).where(AccessPoint.zone_id == zone_uuid, AccessPoint.archived_at.is_(None)))
    access_points = result.scalars().all()

    return [
        AccessPointResponse(
            id=str(ap.id),
            zoneId=str(ap.zone_id),
            label=ap.label,
            kind=ap.kind,
            location=ap.location,
        )
        for ap in access_points
    ]


# Admin endpoints for managing zones/access points
class ZoneCreateRequest(BaseModel):
    name: str
    codePrefix: str = Field(..., min_length=2, max_length=2)
    boundary: dict




@router.post("", response_model=ZoneResponse, status_code=201)
async def create_zone(
    request: ZoneCreateRequest,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_admin),
):
    """Create a new zone (admin only)."""
    if not request.name.strip() or not valid_boundary(request.boundary):
        return error_response("VALIDATION_ERROR", status_code=422)
    zone = Zone(
        name=request.name,
        code_prefix=request.codePrefix.upper(),
        boundary=request.boundary,
    )
    db.add(zone)
    await db.commit()
    await db.refresh(zone)

    return ZoneResponse(
        id=str(zone.id),
        name=zone.name,
        codePrefix=zone.code_prefix,
        boundary=zone.boundary,
        createdAt=zone.created_at, updatedAt=zone.updated_at or zone.created_at,
    )


@router.post("/{zone_id}/access-points", response_model=AccessPointResponse, status_code=201)
async def create_access_point(
    zone_id: str,
    request: AccessInput,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_admin),
):
    """Create an access point (admin only)."""
    zone_uuid = uuid.UUID(zone_id)

    await lock_cursor(db)
    # Verify zone exists
    result = await db.execute(select(Zone).where(Zone.id == zone_uuid))
    zone = result.scalar_one_or_none()
    if not zone:
        raise HTTPException(status_code=404, detail="Zone not found")

    point = request.location.model_dump(mode="json")
    if not shape(zone.boundary).covers(shape(point)):
        return error_response("OUTSIDE_ZONE", status_code=422)

    ap = AccessPoint(
        zone_id=zone_uuid,
        label=request.label,
        kind=request.kind,
        location=point,
    )
    db.add(ap)
    await db.flush()
    await log_entities(db, zone.id, account.id, [("access_points", ap.id, "INSERT")])
    await db.commit()
    await db.refresh(ap)

    return AccessPointResponse(
        id=str(ap.id),
        zoneId=str(ap.zone_id),
        label=ap.label,
        kind=ap.kind,
        location=ap.location,
    )
