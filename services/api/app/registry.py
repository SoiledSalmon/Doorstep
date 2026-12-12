from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, or_
from pydantic import BaseModel, Field
from typing import Optional, List
import uuid

from app.database import get_registry_db
from app.security import get_current_account, require_staff, require_dispatcher
from app.models import Structure, StructureStatus, Entrance, Unit, ServiceRecord, RetiredCode, Zone, Account, AccountRole
from app.errors import ErrorCode, error_response

router = APIRouter(prefix="/registry", tags=["registry"])


class StructureLookupResponse(BaseModel):
    id: str
    code: Optional[str]
    status: str
    footprint: dict
    centroid: dict
    material: str
    floors: int
    colour: str
    landmarkName: Optional[str]
    entrances: List[dict]
    units: List[dict]
    serviceRecords: List[dict]


class CodeLookupResponse(BaseModel):
    code: str
    status: str  # valid, retired, not_found
    structure: Optional[StructureLookupResponse] = None
    retiredInfo: Optional[dict] = None


class CodeValidateRequest(BaseModel):
    code: str


class CodeValidateResponse(BaseModel):
    valid: bool
    normalized: Optional[str] = None
    error: Optional[str] = None


# Code normalization (from fixtures/build_fixtures.py)
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
VAL = {c: i for i, c in enumerate(ALPHABET)}
N = len(ALPHABET)


def normalize_code(raw: str):
    """Returns (canonical_code, unit_or_None) or (None, error_code)."""
    code_part, _, unit_part = raw.partition("/")
    s = "".join(ch for ch in code_part.upper() if ch not in " -\t")
    s = s.replace("O", "0").replace("I", "1").replace("L", "1")
    if len(s) != 7 or any(ch not in VAL for ch in s):
        return None, "CODE_FORMAT_INVALID"
    unit = None
    if unit_part.strip():
        u = unit_part.strip()
        if not u.isdigit() or not 1 <= int(u) <= 999:
            return None, "CODE_FORMAT_INVALID"
        unit = int(u)

    # Check Luhn mod 32
    factor, total = 1, 0
    for ch in reversed(s):
        addend = factor * VAL[ch]
        factor = 1 if factor == 2 else 2
        total += addend // N + addend % N
    if total % N != 0:
        return None, "CODE_CHECKSUM_INVALID"

    return f"{s[:2]}-{s[2:6]}-{s[6]}", unit


@router.post("/codes/validate", response_model=CodeValidateResponse)
async def validate_code(
    request: CodeValidateRequest,
    account: Account = Depends(require_dispatcher),
):
    """Validate a code's check character before lookup (ID-09)."""
    normalized, error = normalize_code(request.code)
    if error:
        return CodeValidateResponse(valid=False, error=error)
    return CodeValidateResponse(valid=True, normalized=normalized)


@router.get("/codes/{code}", response_model=CodeLookupResponse)
async def lookup_code(
    code: str,
    account: Account = Depends(require_dispatcher),
    db: AsyncSession = Depends(get_registry_db),
):
    """Look up a structure by code (ID-09, ID-10, ID-11, ID-12)."""
    normalized, error = normalize_code(code)
    if error:
        # ID-09: Check character fails
        return CodeLookupResponse(
            code=code,
            status="invalid",
            retiredInfo={"error": "CODE_CHECKSUM_INVALID" if error == "CODE_CHECKSUM_INVALID" else "CODE_FORMAT_INVALID"},
        )

    # Check retired codes first (ID-11)
    result = await db.execute(select(RetiredCode).where(RetiredCode.code == normalized))
    retired = result.scalar_one_or_none()
    if retired:
        return CodeLookupResponse(
            code=normalized,
            status="retired",
            retiredInfo={
                "reason": retired.reason,
                "replacementCode": retired.replacement_code,
                "retiredAt": retired.retired_at.isoformat() if retired.retired_at else None,
            },
        )

    # Look up active structure
    result = await db.execute(
        select(Structure).where(Structure.code == normalized, Structure.status != StructureStatus.retired)
    )
    structure = result.scalar_one_or_none()

    if not structure:
        # ID-12: Never issued - log for review
        return CodeLookupResponse(
            code=normalized,
            status="not_found",
            retiredInfo={"error": "CODE_NEVER_ISSUED"},
        )

    # ID-10: Valid code - return structure details
    # Get entrances
    entrance_result = await db.execute(select(Entrance).where(Entrance.structure_id == structure.id))
    entrances = entrance_result.scalars().all()

    # Get units
    unit_result = await db.execute(select(Unit).where(Unit.structure_id == structure.id))
    units = unit_result.scalars().all()

    # Get service records
    services = []
    if account.role in (AccountRole.reviewer, AccountRole.admin):
        services = (await db.scalars(select(ServiceRecord).where(ServiceRecord.structure_id == structure.id,
                                                 ServiceRecord.archived_at.is_(None)))).all()

    return CodeLookupResponse(
        code=normalized,
        status="valid",
        structure=StructureLookupResponse(
            id=str(structure.id),
            code=structure.code,
            status=structure.status.value,
            footprint=structure.footprint,
            centroid=structure.centroid,
            material=structure.material,
            floors=structure.floors,
            colour=structure.colour,
            landmarkName=structure.landmark_name,
            entrances=[
                {
                    "id": str(e.id),
                    "label": e.label,
                    "isPrimary": e.is_primary,
                    "location": e.location,
                    "snappedNodeId": e.snapped_node_id,
                    "snappedDistance": e.snapped_distance,
                }
                for e in entrances
            ],
            units=[
                {
                    "id": str(u.id),
                    "number": u.number,
                    "label": u.label,
                    "entranceId": str(u.entrance_id) if u.entrance_id else None,
                    "status": u.status,
                }
                for u in units
            ],
            serviceRecords=[
                {
                    "id": str(s.id),
                    "unitId": str(s.unit_id),
                    "type": s.type,
                    "source": s.source,
                    "supplyHours": s.supply_hours,
                    "quality": s.quality,
                    "sharedWithCount": s.shared_with_count,
                    "lastVerified": s.last_verified.isoformat() if s.last_verified else None,
                    "verificationMethod": s.verification_method,
                }
                for s in services
            ],
        ),
    )


@router.get("/structures/{structure_id}", response_model=StructureLookupResponse)
async def get_structure(
    structure_id: str,
    account: Account = Depends(require_staff),
    db: AsyncSession = Depends(get_registry_db),
):
    """Get structure by ID."""
    result = await db.execute(select(Structure).where(Structure.id == uuid.UUID(structure_id)))
    structure = result.scalar_one_or_none()
    if not structure:
        raise HTTPException(status_code=404, detail="Structure not found")

    # Get entrances, units, services (similar to lookup_code)
    entrance_result = await db.execute(select(Entrance).where(Entrance.structure_id == structure.id))
    entrances = entrance_result.scalars().all()

    unit_result = await db.execute(select(Unit).where(Unit.structure_id == structure.id))
    units = unit_result.scalars().all()

    services = []
    if account.role in (AccountRole.reviewer, AccountRole.admin):
        services = (await db.scalars(select(ServiceRecord).where(ServiceRecord.structure_id == structure.id,
                                                 ServiceRecord.archived_at.is_(None)))).all()

    return StructureLookupResponse(
        id=str(structure.id),
        code=structure.code,
        status=structure.status.value,
        footprint=structure.footprint,
        centroid=structure.centroid,
        material=structure.material,
        floors=structure.floors,
        colour=structure.colour,
        landmarkName=structure.landmark_name,
        entrances=[
            {
                "id": str(e.id),
                "label": e.label,
                "isPrimary": e.is_primary,
                "location": e.location,
                "snappedNodeId": e.snapped_node_id,
                "snappedDistance": e.snapped_distance,
            }
            for e in entrances
        ],
        units=[
            {
                "id": str(u.id),
                "number": u.number,
                "label": u.label,
                "entranceId": str(u.entrance_id) if u.entrance_id else None,
                "status": u.status,
            }
            for u in units
        ],
        serviceRecords=[
            {
                "id": str(s.id),
                "unitId": str(s.unit_id),
                "type": s.type,
                "source": s.source,
                "supplyHours": s.supply_hours,
                "quality": s.quality,
                "sharedWithCount": s.shared_with_count,
                "lastVerified": s.last_verified.isoformat() if s.last_verified else None,
                "verificationMethod": s.verification_method,
            }
            for s in services
        ],
    )


@router.get("/zones/{zone_id}/structures")
async def list_structures(
    zone_id: str,
    status: Optional[str] = Query(None),
    cursor: Optional[str] = Query(None),
    limit: int = Query(100, le=500),
    account: Account = Depends(require_staff),
    db: AsyncSession = Depends(get_registry_db),
):
    """List structures in a zone with pagination."""
    query = select(Structure).where(Structure.zone_id == uuid.UUID(zone_id))

    if status:
        query = query.where(Structure.status == StructureStatus(status))

    if cursor:
        query = query.where(Structure.id < uuid.UUID(cursor))

    query = query.order_by(Structure.created_at.desc()).limit(limit + 1)
    result = await db.execute(query)
    structures = result.scalars().all()

    has_more = len(structures) > limit
    if has_more:
        structures = structures[:limit]
        next_cursor = str(structures[-1].id)
    else:
        next_cursor = None

    return {
        "data": [
            {
                "id": str(s.id),
                "code": s.code,
                "status": s.status.value,
                "footprint": s.footprint,
                "centroid": s.centroid,
                "material": s.material,
                "floors": s.floors,
                "colour": s.colour,
                "landmarkName": s.landmark_name,
            }
            for s in structures
        ],
        "nextCursor": next_cursor,
        "hasMore": has_more,
    }