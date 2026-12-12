"""Import zone-clipped building footprints as candidates."""
from uuid import UUID, uuid5

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from shapely.geometry import mapping, shape
from shapely.errors import GEOSException
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_registry_db
from app.errors import error_response
from app.models import Account, AuditLog, ChangeLog, Structure, StructureStatus, Zone
from app.security import require_admin

router = APIRouter(tags=["registry"])


class Footprint(BaseModel):
    sourceId: str = Field(min_length=1, max_length=160)
    confidence: float = Field(ge=0, le=1, allow_inf_nan=False)
    footprint: dict


class ImportRequest(BaseModel):
    footprints: list[Footprint] = Field(min_length=1, max_length=500)


def clipped_polygon(geometry, boundary):
    if geometry.get("type") not in {"Polygon", "MultiPolygon"}:
        raise ValueError("Expected a polygon")
    polygon = shape(geometry)
    if polygon.is_empty or polygon.has_z or not polygon.is_valid:
        raise ValueError("Invalid footprint")
    west, south, east, north = polygon.bounds
    if not (-180 <= west <= east <= 180 and -90 <= south <= north <= 90):
        raise ValueError("Footprint coordinates out of range")
    clipped = polygon.intersection(boundary)
    polygons = [clipped] if clipped.geom_type == "Polygon" else [
        item for item in getattr(clipped, "geoms", ()) if item.geom_type == "Polygon"
    ]
    return max((item for item in polygons if item.area > 0),
               key=lambda item: (item.area, item.bounds), default=None)


@router.post("/zones/{zone_id}/bootstrap-imports")
async def import_bootstrap(zone_id: UUID, request: ImportRequest, db: AsyncSession = Depends(get_registry_db),
                           admin: Account = Depends(require_admin)):
    zone = await db.get(Zone, zone_id)
    if not zone:
        raise HTTPException(status_code=404)
    sources = {item.sourceId for item in request.footprints}
    if len(sources) != len(request.footprints):
        return error_response("VALIDATION_ERROR", "Use each source ID once per import.", status_code=422)
    boundary = shape(zone.boundary)
    candidates = {}
    outside = []
    for item in request.footprints:
        try:
            polygon = clipped_polygon(item.footprint, boundary)
        except (ValueError, KeyError, TypeError, IndexError, GEOSException):
            return error_response("VALIDATION_ERROR", "One of the building footprints is invalid.",
                                  status_code=422, details={"sourceId": item.sourceId})
        if polygon is None:
            outside.append(item.sourceId)
            continue
        candidate_id = uuid5(zone_id, "open-buildings-v3:" + item.sourceId)
        candidates[candidate_id] = (item, polygon)

    await db.execute(text("LOCK TABLE change_log IN SHARE ROW EXCLUSIVE MODE"))
    existing = set((await db.scalars(select(Structure.id).where(Structure.id.in_(candidates.keys())))).all())
    cursor = await db.scalar(select(func.max(ChangeLog.cursor))) or 0
    created = []
    skipped = []
    for candidate_id, (item, polygon) in candidates.items():
        if candidate_id in existing:
            skipped.append(item.sourceId)
            continue
        db.add(Structure(id=candidate_id, zone_id=zone_id, status=StructureStatus.candidate,
                         source="bootstrap", footprint=mapping(polygon), centroid=mapping(polygon.representative_point()),
                         material="unknown", floors=1, colour="unknown", bootstrap_confidence=item.confidence))
        cursor += 1
        db.add(ChangeLog(cursor=cursor, zone_id=zone_id, table_name="structures", record_id=candidate_id,
                         operation="INSERT", changed_by=admin.id))
        created.append(candidate_id)
    if created:
        db.add(AuditLog(account_id=admin.id, action="bootstrap.import", target_type="zone", target_id=zone_id,
                        details={"created": len(created), "existing": len(skipped), "outside": len(outside)}))
    await db.commit()
    return {"createdIds": created, "existingSourceIds": skipped, "outsideSourceIds": outside}


@router.get("/zones/{zone_id}/bootstrap-outcomes")
async def bootstrap_outcomes(zone_id: UUID, db: AsyncSession = Depends(get_registry_db),
                             admin: Account = Depends(require_admin)):
    if not await db.get(Zone, zone_id):
        raise HTTPException(status_code=404)
    counts = dict.fromkeys(("confirmed", "adjusted", "rejected", "pending", "missed"), 0)
    for outcome, count in await db.execute(
        select(Structure.bootstrap_outcome, func.count(Structure.id))
        .where(Structure.zone_id == zone_id, Structure.source == "bootstrap")
        .group_by(Structure.bootstrap_outcome)
    ):
        counts[outcome or "pending"] = count
    counts["missed"] = await db.scalar(select(func.count(Structure.id)).where(
        Structure.zone_id == zone_id, Structure.source == "mapper", Structure.status == StructureStatus.confirmed
    ))
    return counts
