"""Dispatcher queue and its incident summary."""
from datetime import datetime, timedelta, timezone
import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy import UUID, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import RegistrySessionLocal, get_registry_db
from app.errors import error_response
from app.models import Account, AccountRole, Entrance, Incident, IncidentStatus, IncidentTimeline, Structure, Unit
from app.live import append_event
from app.walk_graph import meters
from app.security import require_dispatcher

router = APIRouter(prefix="/incidents", tags=["incidents"])
SOS_ESCALATION_SECONDS = 300
LOCK_TTL_SECONDS = 600
SUSPECT_POSITION_METRES = 100


DISPLAY_STATUS = {
    IncidentStatus.incoming: "new", IncidentStatus.acknowledged: "claimed",
    IncidentStatus.assigned: "assigned", IncidentStatus.en_route: "assigned",
    IncidentStatus.reached: "reached", IncidentStatus.couldnt_find: "failed",
    IncidentStatus.cancelled: "cancelled", IncidentStatus.closed: "closed",
}


def position_distance(incident, entrance, structure):
    raw = incident.sos_device_position or {}
    coordinates = raw.get("coordinates")
    if "lon" in raw:
        coordinates = (raw["lon"], raw["lat"])
    point = entrance.location if entrance else structure.centroid if structure else None
    if coordinates and point:
        return meters(coordinates, point["coordinates"])
    return None


def incident_summary(incident, unit, structure, now, entrance=None):
    lock = None
    if incident.locked_by and incident.lock_expires_at and incident.lock_expires_at > now:
        lock = {"holder": {"kind": "account", "id": incident.locked_by},
                "acquiredAt": incident.locked_at, "expiresAt": incident.lock_expires_at}
    flags = []
    if incident.source == "sos" and not incident.sos_gps_available:
        flags.append("position_unavailable")
    distance = position_distance(incident, entrance, structure)
    if distance is not None and distance > SUSPECT_POSITION_METRES:
        flags.append("far_from_registered_location")
    if structure and (structure.status.value == "retired" or (unit and unit.status != "active")):
        flags.append("registered_location_retired")
    status = DISPLAY_STATUS[incident.status]
    if status in {"new", "claimed"} and (incident.resolved_location or incident.pinned_route):
        status = "located"
    source = "call" if incident.source == "manual_call" else incident.source
    return {"id": incident.id, "source": source if source in {"call", "sos", "resident"} else "manual",
            "publicCode": incident.public_code,
            "status": status, "flags": flags, "createdAt": incident.created_at,
            "acknowledged": incident.acknowledged_at is not None, "acknowledgedAt": incident.acknowledged_at,
            "escalationLevel": escalation_level(incident),
            "code": structure.code if structure else None, "unitNumber": unit.number if unit else None, "lock": lock}


@router.get("")
async def list_incidents(
    status: str | None = None, unacknowledged: bool | None = None, cursor: str | None = None,
    limit: int = Query(50, ge=1, le=200), db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_dispatcher),
):
    priority = case((
        (Incident.source == "sos") & Incident.acknowledged_at.is_(None)
        & (Incident.status == IncidentStatus.incoming), 0
    ), else_=1)
    query = (select(Incident, Unit, Structure, Entrance, priority).outerjoin(Unit, Incident.unit_id == Unit.id)
             .outerjoin(Structure, func.coalesce(
                 Incident.resolved_location["structureId"].astext.cast(UUID), Unit.structure_id) == Structure.id).outerjoin(Entrance, Unit.entrance_id == Entrance.id))
    query = query.where(Incident.deleted_at.is_(None))
    if status:
        requested = set(status.split(","))
        canonical = set(DISPLAY_STATUS.values()) | {"located"}
        if not requested <= canonical:
            return error_response("VALIDATION_ERROR", status_code=422)
        db_statuses = [value for value, name in DISPLAY_STATUS.items() if name in requested]
        route_present = or_(
            func.coalesce(func.jsonb_typeof(Incident.pinned_route) == "object", False),
            func.coalesce(func.jsonb_typeof(Incident.resolved_location) == "object", False),
        )
        query = query.where(or_(
            Incident.status.in_([value for value in db_statuses if value not in
                                 (IncidentStatus.incoming, IncidentStatus.acknowledged)]),
            Incident.status.in_([value for value in db_statuses if value in
                                 (IncidentStatus.incoming, IncidentStatus.acknowledged)]) & ~route_present,
            Incident.status.in_([IncidentStatus.incoming, IncidentStatus.acknowledged])
            & route_present if "located" in requested else False,
        ))
    if unacknowledged is not None:
        query = query.where(Incident.acknowledged_at.is_(None) if unacknowledged else Incident.acknowledged_at.is_not(None))
    if cursor:
        try:
            rank, at, key = cursor.split("|")
            rank, at, key = int(rank), datetime.fromisoformat(at), uuid.UUID(key)
            if rank not in {0, 1} or at.tzinfo is None:
                raise ValueError
        except ValueError:
            return error_response("CURSOR_INVALID", status_code=422)
        query = query.where(or_(priority > rank, (priority == rank) & or_(
            Incident.created_at < at, (Incident.created_at == at) & (Incident.id < key)
        )))
    rows = (await db.execute(query.order_by(priority, Incident.created_at.desc(), Incident.id.desc()).limit(limit + 1))).all()
    next_cursor = None
    if len(rows) > limit:
        last, _, _, _, rank = rows[limit - 1]
        next_cursor = f"{rank}|{last.created_at.isoformat()}|{last.id}"
    now = datetime.now(timezone.utc)
    return {"data": [incident_summary(item, unit, structure, now, entrance) for item, unit, structure, entrance, _ in rows[:limit]],
            "nextCursor": next_cursor}


def escalation_level(incident):
    if not incident.escalated_at or incident.acknowledged_at:
        return 0
    return max(1, int((incident.escalated_at - incident.created_at).total_seconds()) // SOS_ESCALATION_SECONDS)


async def escalate_sos():
    now = datetime.now(timezone.utc)
    due = now - timedelta(seconds=SOS_ESCALATION_SECONDS)
    async with RegistrySessionLocal.begin() as db:
        eligible = (await db.scalars(select(Incident).where(
            Incident.source == "sos", Incident.acknowledged_at.is_(None), Incident.status == IncidentStatus.incoming,
            Incident.created_at <= due, or_(Incident.escalated_at.is_(None), Incident.escalated_at <= due)
        ).order_by(Incident.created_at).limit(50).with_for_update(skip_locked=True))).all()
        for incident in eligible:
            incident.escalated_at = now
            db.add(IncidentTimeline(incident_id=incident.id, event_type="incident.escalated", actor_type="system",
                                    details={"level": escalation_level(incident)}))
            await append_event(db, "incident.escalated", {"incidentId": str(incident.id),
                               "escalationLevel": escalation_level(incident)}, (AccountRole.admin, AccountRole.dispatcher))
