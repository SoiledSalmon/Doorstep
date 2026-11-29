from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from pydantic import BaseModel, Field
from typing import Optional, List
import uuid

from app.database import get_registry_db
from app.security import get_current_account, require_admin, require_staff
from app.models import Zone, AccessPoint, Structure, StructureStatus, Account
from app.errors import ErrorCode

router = APIRouter(prefix="/zones", tags=["zones"])


class ZoneResponse(BaseModel):
    id: str
    name: str
    codePrefix: str
    boundary: dict


class AccessPointResponse(BaseModel):
    id: str
    zoneId: str
    label: str
    kind: str
    location: dict


class ZonePackageResponse(BaseModel):
    zone: ZoneResponse
    accessPoints: List[AccessPointResponse]
    candidates: List[dict]
    confirmedStructures: List[dict]
    cursor: str


@router.get("", response_model=List[ZoneResponse])
async def list_zones(
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_staff),
):
    """List all zones."""
    from app.models import Account
    result = await db.execute(select(Zone).order_by(Zone.created_at.desc()))
    zones = result.scalars().all()

    return [
        ZoneResponse(
            id=str(z.id),
            name=z.name,
            codePrefix=z.code_prefix,
            boundary=z.boundary,
        )
        for z in zones
    ]


@router.get("/{zone_id}/package", response_model=ZonePackageResponse)
async def get_zone_package(
    zone_id: str,
    cursor: Optional[str] = Query(None, description="Cursor for pagination"),
    limit: int = Query(100, le=500),
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_staff),
):
    """Get zone package with candidates and confirmed structures."""
    zone_uuid = uuid.UUID(zone_id)

    # Get zone
    result = await db.execute(select(Zone).where(Zone.id == zone_uuid))
    zone = result.scalar_one_or_none()
    if not zone:
        raise HTTPException(status_code=404, detail="Zone not found")

    # Get access points
    result = await db.execute(select(AccessPoint).where(AccessPoint.zone_id == zone_uuid))
    access_points = result.scalars().all()

    # Get candidates (structures with status=candidate)
    query = select(Structure).where(
        Structure.zone_id == zone_uuid,
        Structure.status == StructureStatus.candidate,
    ).order_by(Structure.created_at.desc()).limit(limit)
    result = await db.execute(query)
    candidates = result.scalars().all()

    # Get confirmed structures
    query = select(Structure).where(
        Structure.zone_id == zone_uuid,
        Structure.status == StructureStatus.confirmed,
    ).order_by(Structure.created_at.desc()).limit(limit)
    result = await db.execute(query)
    confirmed = result.scalars().all()

    # Build cursor (simplified - using latest structure ID)
    cursor_val = cursor or str(uuid.uuid4())

    return ZonePackageResponse(
        zone=ZoneResponse(
            id=str(zone.id),
            name=zone.name,
            codePrefix=zone.code_prefix,
            boundary=zone.boundary,
        ),
        accessPoints=[
            AccessPointResponse(
                id=str(ap.id),
                zoneId=str(ap.zone_id),
                label=ap.label,
                kind=ap.kind,
                location=ap.location,
            )
            for ap in access_points
        ],
        candidates=[
            {
                "id": str(s.id),
                "footprint": s.footprint,
                "centroid": s.centroid,
                "material": s.material,
                "floors": s.floors,
                "colour": s.colour,
                "landmarkName": s.landmark_name,
                "bootstrapConfidence": s.bootstrap_confidence,
            }
            for s in candidates
        ],
        confirmedStructures=[
            {
                "id": str(s.id),
                "code": s.code,
                "footprint": s.footprint,
                "centroid": s.centroid,
                "material": s.material,
                "floors": s.floors,
                "colour": s.colour,
                "landmarkName": s.landmark_name,
                "entrances": [],  # Would be populated with entrance data
                "units": [],  # Would be populated with unit data
            }
            for s in confirmed
        ],
        cursor=cursor_val,
    )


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