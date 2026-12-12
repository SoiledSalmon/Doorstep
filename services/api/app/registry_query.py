"""Canonical code lookup and structure queries."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import Float, and_, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.code_module import normalize_code
from app.database import get_registry_db
from app.errors import error_response
from app.models import Account, AccountRole, RetiredCode, Structure, StructureStatus
from app.registry_data import structure_data, structure_detail, unit_data
from app.security import require_staff
from app.zone_scope import assigned_zones

router = APIRouter(tags=["registry"])
DETAIL = (selectinload(Structure.entrances), selectinload(Structure.units), selectinload(Structure.photos))


async def can_view(db, account, zone_id):
    return account.role != AccountRole.mapper or zone_id in await assigned_zones(db, account.id)


@router.get("/codes/lookup")
async def lookup(q: Annotated[str, Query(min_length=1, max_length=40)], db: AsyncSession = Depends(get_registry_db),
                 account: Account = Depends(require_staff)):
    code, number, error = normalize_code(q)
    if error:
        return error_response(error, status_code=422)
    retired = await db.scalar(select(RetiredCode).where(RetiredCode.code == code))
    if retired:
        structure = await db.get(Structure, retired.structure_id)
        if not structure or not await can_view(db, account, structure.zone_id):
            return error_response("CODE_NOT_ISSUED", status_code=404)
        return {"status": "retired", "code": code, "retired": {
            "code": code, "reason": retired.reason, "replacementCode": retired.replacement_code, "retiredAt": retired.retired_at,
        }}
    structure = await db.scalar(select(Structure).where(Structure.code == code,
                                                        Structure.status == StructureStatus.confirmed).options(*DETAIL))
    if not structure or not await can_view(db, account, structure.zone_id):
        return error_response("CODE_NOT_ISSUED", status_code=404)
    unit = next((item for item in structure.units if item.number == number and item.status == "active"), None)
    result = {"status": "active", "code": code, "unitNumber": number, "structure": structure_detail(structure),
              "unitNotFound": number is not None and unit is None}
    if unit:
        result["unit"] = unit_data(unit)
    return result


@router.get("/structures/{structure_id}")
async def get_structure(structure_id: UUID, db: AsyncSession = Depends(get_registry_db),
                        account: Account = Depends(require_staff)):
    structure = await db.scalar(select(Structure).where(Structure.id == structure_id).options(*DETAIL))
    if not structure or not await can_view(db, account, structure.zone_id):
        raise HTTPException(404)
    return structure_detail(structure)


@router.get("/structures")
async def search(zone_id: UUID | None = Query(None, alias="zoneId"), status: str | None = None,
                 q: str | None = Query(None, max_length=120), material: str | None = None, colour: str | None = None,
                 floors: int | None = Query(None, ge=0), lat: float | None = Query(None, alias="nearLat", ge=-90, le=90),
                 lon: float | None = Query(None, alias="nearLon", ge=-180, le=180),
                 radius: float = Query(100, alias="radiusM", gt=0, le=1000),
                 cursor: str | None = None, limit: int = Query(30, ge=1, le=200),
                 db: AsyncSession = Depends(get_registry_db), account: Account = Depends(require_staff)):
    if (lat is None) != (lon is None):
        return error_response("VALIDATION_ERROR", status_code=422)
    query = select(Structure)
    if account.role == AccountRole.mapper:
        query = query.where(Structure.zone_id.in_(await assigned_zones(db, account.id)))
    if zone_id:
        query = query.where(Structure.zone_id == zone_id)
    if status:
        try:
            requested = [StructureStatus(value) for value in status.split(",")]
        except ValueError:
            return error_response("VALIDATION_ERROR", status_code=422)
        query = query.where(Structure.status.in_(requested))
    else:
        query = query.where(Structure.status != StructureStatus.retired)
    if q:
        query = query.where(or_(Structure.landmark_name.icontains(q, autoescape=True), Structure.colour.icontains(q, autoescape=True)))
    for value, column in ((material, Structure.material), (colour, Structure.colour), (floors, Structure.floors)):
        if value is not None:
            query = query.where(column == value)
    distance = None
    if lon is not None:
        coords = Structure.centroid["coordinates"]
        point = func.ST_SetSRID(func.ST_MakePoint(cast(coords[0].astext, Float), cast(coords[1].astext, Float)), 4326)
        origin = func.ST_SetSRID(func.ST_MakePoint(lon, lat), 4326)
        distance = func.ST_DistanceSphere(point, origin)
        query = query.where(distance <= radius).add_columns(distance)
    if cursor:
        try:
            if distance is None:
                query = query.where(Structure.id > UUID(cursor))
            else:
                raw, key = cursor.split("|")
                length, key = float(raw), UUID(key)
                if not 0 <= length <= radius:
                    raise ValueError
                query = query.where(or_(distance > length, and_(distance == length, Structure.id > key)))
        except ValueError:
            return error_response("CURSOR_INVALID", status_code=422)
    order = (distance, Structure.id) if distance is not None else (Structure.id,)
    rows = (await db.execute(query.order_by(*order).limit(limit + 1))).all()
    page = rows[:limit]
    data = [{**structure_data(row[0]), **({"distanceM": row[1]} if distance is not None else {})} for row in page]
    next_cursor = None
    if len(rows) > limit:
        last = page[-1]
        next_cursor = f"{last[1]}|{last[0].id}" if distance is not None else str(last[0].id)
    return {"data": data, "nextCursor": next_cursor}
