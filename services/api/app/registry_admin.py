"""Canonical zone, access point, and audit administration."""
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from shapely.errors import GEOSException
from shapely.geometry import shape
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_registry_db
from app.errors import error_response
from app.models import AccessPoint, Account, AuditLog, Entrance, Structure, StructureStatus, Zone
from app.registry_data import access_point_data, zone_data
from app.registry_edits import lock_cursor, log_entities
from app.registry_query import can_view
from app.security import require_admin, require_staff
from app.sync_payloads import Point, Polygon

router = APIRouter(tags=["admin"])


class ZonePatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    boundary: Polygon | None = None


class AccessInput(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    kind: Literal["gate", "drop_off", "other"]
    location: Point


def valid_boundary(value):
    try:
        geo = shape(value)
        if geo.is_empty or not geo.is_valid or geo.geom_type != "Polygon" or geo.area <= 0:
            return None
        x, y, x2, y2 = geo.bounds
        return geo if -180 <= x <= x2 <= 180 and -90 <= y <= y2 <= 90 else None
    except (TypeError, ValueError, GEOSException):
        return None


@router.get("/zones/{zone_id}")
async def get_zone(zone_id: UUID, db: AsyncSession = Depends(get_registry_db), actor: Account = Depends(require_staff)):
    zone = await db.get(Zone, zone_id)
    if not zone or not await can_view(db, actor, zone.id):
        raise HTTPException(404)
    return zone_data(zone)


@router.patch("/zones/{zone_id}")
async def update_zone(zone_id: UUID, body: ZonePatch, db: AsyncSession = Depends(get_registry_db),
                      actor: Account = Depends(require_admin)):
    await lock_cursor(db)
    zone = await db.get(Zone, zone_id, with_for_update=True)
    if not zone:
        raise HTTPException(404)
    if body.boundary:
        boundary = body.boundary.model_dump(mode="json")
        polygon = valid_boundary(boundary)
        if not polygon:
            return error_response("VALIDATION_ERROR", status_code=422)
        structures = (await db.execute(select(Structure.centroid, Structure.footprint).where(
            Structure.zone_id == zone.id, Structure.status != StructureStatus.retired,
        ))).all()
        locations = (await db.scalars(select(Entrance.location).join(Structure).where(
            Structure.zone_id == zone.id, Structure.status != StructureStatus.retired,
        ))).all()
        gates = (await db.scalars(select(AccessPoint.location).where(
            AccessPoint.zone_id == zone.id, AccessPoint.archived_at.is_(None),
        ))).all()
        points = [value for row in structures for value in row if value] + [*locations, *gates]
        if any(not polygon.covers(shape(value)) for value in points):
            return error_response("OUTSIDE_ZONE", "The boundary must cover active buildings, entrances and access points.",
                                  status_code=422)
        zone.boundary = boundary
    if body.name is not None:
        if not body.name.strip():
            return error_response("VALIDATION_ERROR", status_code=422)
        zone.name = body.name.strip()
    zone.updated_at = datetime.now(timezone.utc)
    await log_entities(db, zone.id, actor.id, [("zones", zone.id, "UPDATE")])
    db.add(AuditLog(account_id=actor.id, action="zone.updated", target_type="zone", target_id=zone.id,
                    details={"fields": sorted(body.model_fields_set)}))
    result = zone_data(zone)
    await db.commit()
    return result


@router.patch("/access-points/{access_id}")
async def update_access(access_id: UUID, body: AccessInput, db: AsyncSession = Depends(get_registry_db),
                        actor: Account = Depends(require_admin)):
    await lock_cursor(db)
    point = await db.get(AccessPoint, access_id, with_for_update=True)
    if not point or point.archived_at:
        raise HTTPException(404)
    zone = await db.get(Zone, point.zone_id)
    location = body.location.model_dump(mode="json")
    if not shape(zone.boundary).covers(shape(location)):
        return error_response("OUTSIDE_ZONE", status_code=422)
    if not body.label.strip():
        return error_response("VALIDATION_ERROR", status_code=422)
    point.label, point.kind, point.location = body.label.strip(), body.kind, location
    await log_entities(db, point.zone_id, actor.id, [("access_points", point.id, "UPDATE")])
    result = access_point_data(point)
    await db.commit()
    return result


@router.delete("/access-points/{access_id}", status_code=204)
async def archive_access(access_id: UUID, db: AsyncSession = Depends(get_registry_db), actor: Account = Depends(require_admin)):
    await lock_cursor(db)
    point = await db.get(AccessPoint, access_id, with_for_update=True)
    if not point:
        raise HTTPException(404)
    if not point.archived_at:
        point.archived_at = datetime.now(timezone.utc)
        await log_entities(db, point.zone_id, actor.id, [("access_points", point.id, "DELETE")])
        db.add(AuditLog(account_id=actor.id, action="access_point.archived", target_type="access_point",
                        target_id=point.id, details={}))
    await db.commit()
    return Response(status_code=204)


@router.get("/audit")
async def audit(actor_id: UUID | None = Query(None, alias="actorId"), target: UUID | None = Query(None, alias="targetId"),
                action: str | None = Query(None, max_length=64), cursor: UUID | None = None,
                limit: int = Query(50, ge=1, le=200), db: AsyncSession = Depends(get_registry_db),
                actor: Account = Depends(require_admin)):
    query = select(AuditLog)
    for field, value in ((AuditLog.account_id, actor_id), (AuditLog.target_id, target), (AuditLog.action, action)):
        if value is not None:
            query = query.where(field == value)
    if cursor:
        row = await db.get(AuditLog, cursor)
        if not row:
            return error_response("CURSOR_INVALID", status_code=422)
        query = query.where(or_(AuditLog.created_at < row.created_at,
                                 (AuditLog.created_at == row.created_at) & (AuditLog.id < row.id)))
    rows = (await db.scalars(query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit + 1))).all()
    return {"data": [{"id": row.id, "at": row.created_at, "action": row.action, "targetType": row.target_type,
                      "targetId": row.target_id,
                      "actor": {"id": row.account_id or row.id, "kind": "account" if row.account_id else "system"},
                      "details": {key: value for key, value in (row.details or {}).items() if key in {
                          "pendingOpsCount", "pendingPhotosCount", "pendingConsentsCount", "reason", "count", "fields"
                      }}} for row in rows[:limit]],
            "nextCursor": str(rows[limit - 1].id) if len(rows) > limit else None}