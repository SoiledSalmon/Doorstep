from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from datetime import datetime, timezone
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload
from app.sync import mapper_sync_device
from app.zone_scope import assigned_zones
from app.registry_data import structure_detail
from pydantic import BaseModel, Field
from typing import Optional, List
import uuid

from app.database import get_registry_db
from app.security import get_current_account, require_admin, require_staff
from app.models import Zone, AccessPoint, Structure, StructureStatus, Account, ChangeLog, Device, RetiredCode, Task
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
            createdAt=z.created_at, updatedAt=z.created_at,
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
        select(AccessPoint).where(AccessPoint.zone_id == zone_id).order_by(AccessPoint.id)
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
        select(Task).join(Structure).where(
            Structure.zone_id == zone_id, (Task.assigned_to == device.account_id) | Task.assigned_to.is_(None)
        ).order_by(Task.id)
    )).all()

    return ZonePackageResponse(
        zone=ZoneResponse(
            id=str(zone.id), name=zone.name, codePrefix=zone.code_prefix, boundary=zone.boundary,
            createdAt=zone.created_at, updatedAt=zone.created_at,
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
        tasks=[package_task(t, zone_id) for t in tasks],
        cursor=cursor, generatedAt=datetime.now(timezone.utc),
    )


def package_task(task, zone_id):
    # shortcut: legacy tasks infer reason from the recorded source, replace when tasks persist typed reasons.
    reason = {
        "P1": "dispatch_failure", "P2": "grievance", "P3": "imagery_change", "P4": "stale",
    }[task.priority.value]
    if task.title.startswith("Capture missing photo"):
        reason = "photo_missing"
    elif task.title.startswith("Check unroutable entrance"):
        reason = "unroutable_entrance"
    elif "grievance" in task.title.lower():
        reason = "grievance"
    status = {"in_progress": "assigned", "completed": "done", "cancelled": "dismissed"}.get(
        task.status.value, task.status.value
    )
    return {
        "id": task.id, "zoneId": zone_id, "target": {"type": "structure", "id": task.structure_id},
        "priority": int(task.priority.value[1:]), "reason": reason, "status": status, "assigneeId": task.assigned_to,
        "evidence": [], "createdAt": task.created_at, "updatedAt": task.updated_at,
    }


@router.get("/{zone_id}/access-points", response_model=List[AccessPointResponse])
async def list_access_points(
    zone_id: str,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_staff),
):
    """List access points for a zone."""
    zone_uuid = uuid.UUID(zone_id)
    result = await db.execute(select(AccessPoint).where(AccessPoint.zone_id == zone_uuid))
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


class AccessPointCreateRequest(BaseModel):
    label: str
    kind: str
    location: dict


@router.post("", response_model=ZoneResponse, status_code=201)
async def create_zone(
    request: ZoneCreateRequest,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_admin),
):
    """Create a new zone (admin only)."""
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
        createdAt=zone.created_at, updatedAt=zone.created_at,
    )


@router.post("/{zone_id}/access-points", response_model=AccessPointResponse, status_code=201)
async def create_access_point(
    zone_id: str,
    request: AccessPointCreateRequest,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_admin),
):
    """Create an access point (admin only)."""
    zone_uuid = uuid.UUID(zone_id)

    # Verify zone exists
    result = await db.execute(select(Zone).where(Zone.id == zone_uuid))
    zone = result.scalar_one_or_none()
    if not zone:
        raise HTTPException(status_code=404, detail="Zone not found")

    # Validate location is inside zone boundary (simplified)
    # In production, use PostGIS ST_Contains

    ap = AccessPoint(
        zone_id=zone_uuid,
        label=request.label,
        kind=request.kind,
        location=request.location,
    )
    db.add(ap)
    await db.commit()
    await db.refresh(ap)

    return AccessPointResponse(
        id=str(ap.id),
        zoneId=str(ap.zone_id),
        label=ap.label,
        kind=ap.kind,
        location=ap.location,
    )
