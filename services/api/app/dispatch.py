"""The dispatcher and public responder views of a dispatch incident."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
import json
import secrets
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid5

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.code_module import normalize_code
from app.config import settings
from app.database import get_registry_db
from app.errors import error_response
from app.incidents import LOCK_TTL_SECONDS, incident_summary, position_distance
from app.live import append_event
from app.models import (Account, AccountRole, AuditLog, Entrance, Incident, IncidentStatus, IncidentTimeline,
                        LocationShareToken, Photo, ResponderOutcome, ResponderOutcomeRecord, ResponderToken, Structure, Task,
                        RetiredCode, StructureStatus, TaskPriority, Unit)
from app.photos import MAX_PHOTO_SIZE, store_declared_jpeg
from app.public_address import current_address
from app.residents import Fix
from app.security import require_dispatcher
from app.walk_graph import meters
from app.task_records import log_tasks

router = APIRouter(tags=["incidents"])
Intent = Annotated[UUID, Header(alias="Idempotency-Key")]
DISPATCH_ROLES = (AccountRole.admin, AccountRole.dispatcher)
ENDED = (IncidentStatus.closed, IncidentStatus.cancelled)
RESOLVED = (IncidentStatus.reached, IncidentStatus.couldnt_find)
PRIVATE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
LOCK_TTL = timedelta(seconds=LOCK_TTL_SECONDS)
ASSIGNMENT_TTL = timedelta(hours=1)


class ManualCall(BaseModel):
    source: Literal["call", "manual"]
    note: str | None = Field(None, max_length=1000)


class LockRequest(BaseModel):
    takeover: bool = False


class Location(BaseModel):
    method: Literal["sos_registered", "code", "location_share", "search"]
    structureId: UUID
    unitId: UUID | None = None
    entranceId: UUID | None = None
    locationShareId: UUID | None = None


class Assignment(BaseModel):
    responderLabel: str = Field(min_length=1, max_length=40, pattern=r"\S")
    replacesAssignmentId: UUID | None = None


class Evidence(BaseModel):
    photoId: UUID
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    sizeBytes: int = Field(ge=1, le=MAX_PHOTO_SIZE)
    capturedAt: AwareDatetime
    kind: str


class Outcome(BaseModel):
    outcome: Literal["reached", "couldnt_find"]
    pressedAt: AwareDatetime
    note: str | None = Field(None, max_length=1000)
    position: Fix | None = None
    tags: list[Literal["path_problem", "wrong_entrance", "structure_missing", "access_blocked"]] = Field(
        default_factory=list, max_length=4)
    photos: list[Evidence] = Field(default_factory=list, max_length=3)


class DispatchOutcome(BaseModel):
    outcome: Literal["reached", "failed"]
    note: str | None = Field(None, max_length=1000)


class Cancellation(BaseModel):
    reason: Literal["false_alarm", "duplicate", "test", "other"]
    note: str | None = Field(None, max_length=500)


def utc_now():
    return datetime.now(timezone.utc)


CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


async def unique_job_code(db) -> str:
    """Short code a resident or responder can read out over the phone."""
    for _ in range(12):
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
        if not await db.scalar(select(Incident.id).where(Incident.public_code == code)):
            return code
    raise HTTPException(status_code=503, detail="Could not allocate a job code")


def private(payload, status_code=200):
    return JSONResponse(jsonable_encoder(payload), status_code=status_code, headers=PRIVATE)


def problem(code, status, details=None):
    response = error_response(code, status_code=status, details=details)
    response.headers.update(PRIVATE)
    return response


def sign(prefix, key):
    return hmac.new(settings.secret_key.encode(), f"{prefix}:{key}".encode(), sha256).hexdigest()


def capability(assignment):
    return sign("responder", assignment.id)


def fingerprint(value):
    return sha256(value.encode()).hexdigest()


async def get_incident(db, incident_id, *, for_update=False):
    incident = await db.get(Incident, incident_id, with_for_update=for_update, populate_existing=for_update)
    # A deleted incident is gone from every surface, including responder links.
    if incident is None or incident.deleted_at is not None:
        raise HTTPException(404)
    return incident


def live_lock(incident, now):
    if incident.locked_by and incident.lock_expires_at and incident.lock_expires_at > now:
        return {"holder": {"id": incident.locked_by, "kind": "account"},
                "acquiredAt": incident.locked_at, "expiresAt": incident.lock_expires_at}
    return None


def lock_error(incident, actor, *, acquire=False, takeover=False):
    if incident.status in ENDED:
        return problem("INCIDENT_CLOSED", 409)
    now = utc_now()
    current = live_lock(incident, now)
    if (current and incident.locked_by != actor.id and not takeover) or (not current and not acquire):
        return problem("INCIDENT_LOCKED", 409, jsonable_encoder(current or {}))
    if not current or incident.locked_by != actor.id:
        incident.locked_by, incident.locked_at = actor.id, now
    incident.lock_expires_at = now + LOCK_TTL
    return None


async def note_event(db, incident, kind, actor=None, *, event_type="incident.updated", details=None):
    db.add(IncidentTimeline(incident_id=incident.id, event_type="incident." + kind,
                            actor_type="dispatcher" if actor else "system", actor_id=actor.id if actor else None,
                            details=details or {}))
    await append_event(db, event_type, {"incidentId": str(incident.id)}, DISPATCH_ROLES)


async def records(db, incident):
    location = incident.resolved_location or {}
    unit = await db.get(Unit, incident.unit_id) if incident.unit_id else None
    structure_id = location.get("structureId") or (unit.structure_id if unit else None)
    structure = await db.get(Structure, UUID(str(structure_id))) if structure_id else None
    return unit, structure


async def selected_entrance(db, unit, structure, entrance_id=None):
    if entrance_id:
        return await db.get(Entrance, UUID(str(entrance_id)))
    if unit and unit.entrance_id:
        return await db.get(Entrance, unit.entrance_id)
    return await db.scalar(select(Entrance).where(Entrance.structure_id == structure.id, Entrance.is_primary.is_(True))
                           .order_by(Entrance.id).limit(1))


def assignment_data(token, incident, outcome=None, *, include_url=False):
    snapshot = token.assignment
    ended = incident.status in ENDED
    status = "ended" if ended or token.expires_at <= utc_now() else "revoked" if token.revoked_at else "active"
    data = {"id": token.id, "incidentId": incident.id, "responderLabel": snapshot["label"], "status": status,
            "expiresAt": token.expires_at, "createdAt": token.created_at,
            "issuedForBaseUrl": snapshot["baseUrl"], "replacesAssignmentId": snapshot["replaces"]}
    if outcome:
        data.update(outcome=outcome.outcome.value, outcomeAt=outcome.received_at, outcomePressedAt=outcome.pressed_at,
                    outcomeNote=outcome.note, outcomePosition=outcome.position, outcomePhotoIds=outcome.photo_ids)
    if include_url and status == "active":
        # Prefer the short job code so the link is readable out loud.
        url = snapshot["baseUrl"] + "/responder/" + (incident.public_code or capability(token))
        data.update(url=url, qrPayload=url)
    return data


async def outcome_for(db, token_id):
    return await db.scalar(select(ResponderOutcomeRecord).where(ResponderOutcomeRecord.responder_token_id == token_id)
                           .order_by(ResponderOutcomeRecord.received_at.desc()).limit(1))


async def published_origin(db, request):
    public_url, _ = await current_address(db)
    if public_url == "http://localhost:8080" and not settings.public_address:
        return str(request.base_url).rstrip("/")
    return public_url.rstrip("/")


def location_share_data(share, incident):
    info = share.share_info
    return {"id": share.id, "expiresAt": share.expires_at, "issuedForBaseUrl": info["baseUrl"],
            "status": "revoked" if incident.status in ENDED else "expired" if share.expires_at <= utc_now() else "active",
            "positions": [{k: v for k, v in item.items() if k not in {"intent", "hash"}} for item in info["submissions"]]}


async def details(db, incident):
    unit, structure = await records(db, incident)
    history = (await db.scalars(select(IncidentTimeline).where(IncidentTimeline.incident_id == incident.id)
                                .order_by(IncidentTimeline.created_at, IncidentTimeline.id))).all()
    kinds = {"created", "acknowledged", "escalated", "claimed", "released", "taken_over", "located", "routed",
             "location_share_sent", "location_received", "assigned", "assignment_revoked", "outcome_reported",
             "occupant_context_viewed", "cancelled", "closed"}
    timeline = []
    for entry in history:
        kind = entry.event_type.removeprefix("incident.")
        if kind not in kinds:
            continue
        at = (entry.details or {}).get("pressedAt")
        actor = {"kind": "account", "id": entry.actor_id} if entry.actor_id else {"kind": "system", "id": incident.id}
        timeline.append({"at": entry.created_at, "kind": kind, "actor": actor, "reportedAt": at})
    tokens = (await db.scalars(select(ResponderToken).where(ResponderToken.incident_id == incident.id,
                              ResponderToken.assignment.is_not(None)).order_by(ResponderToken.created_at.desc()))).all()
    shares = (await db.scalars(select(LocationShareToken).where(
        LocationShareToken.incident_id == incident.id, LocationShareToken.share_info.is_not(None))
        .order_by(LocationShareToken.created_at.desc()))).all()
    location = incident.resolved_location
    entrance = await selected_entrance(db, unit, structure) if structure else None
    if not location and incident.source == "sos" and structure:
        location = {"method": "sos_registered", "structureId": structure.id, "unitId": unit.id,
                    "entranceId": entrance.id if entrance else None, "locatedAt": incident.created_at,
                    "point": entrance.location if entrance else structure.centroid}
    raw_position = incident.sos_device_position or {}
    distance = position_distance(incident, entrance, structure)
    return {**incident_summary(incident, unit, structure, utc_now(), entrance), "note": incident.dispatch_note,
            "sosPosition": raw_position if incident.source == "sos" and "lon" in raw_position else None,
            "requestPosition": raw_position if incident.source == "resident" and "lon" in raw_position else None,
            "sosDistanceFromUnitM": round(distance, 1) if distance is not None else None,
            "location": {key: value for key, value in location.items() if key != "routeRequest"} if location else None, "routes": [incident.pinned_route] if incident.pinned_route else [],
            "assignments": [assignment_data(token, incident, await outcome_for(db, token.id)) for token in tokens],
            "locationShares": [location_share_data(share, incident) for share in shares], "timeline": timeline,
            "outcome": "reached" if incident.reached_at else "failed" if incident.couldnt_find_at else None,
            "cancelReason": incident.cancelled_reason}


@router.post("/incidents", status_code=201)
async def create(body: ManualCall, intent: Intent, actor: Account = Depends(require_dispatcher),
                 db: AsyncSession = Depends(get_registry_db)):
    now = utc_now()
    client_id = uuid5(actor.id, f"incident:{intent}")
    new = insert(Incident).values(client_id=client_id, source=body.source, dispatch_note=body.note,
                                 public_code=await unique_job_code(db),
                                 locked_by=actor.id, locked_at=now, lock_expires_at=now + LOCK_TTL)
    incident = await db.scalar(new.on_conflict_do_nothing(index_elements=[Incident.client_id]).returning(Incident))
    if incident:
        await note_event(db, incident, "created", actor, event_type="incident.created")
    else:
        incident = await db.scalar(select(Incident).where(Incident.client_id == client_id))
        if incident.source != body.source or incident.dispatch_note != body.note:
            return problem("IDEMPOTENCY_KEY_REUSED", 422)
    payload = await details(db, incident)
    await db.commit()
    return private(payload, 201)


@router.get("/incidents/{incident_id}")
async def view_incident(incident_id: UUID, actor: Account = Depends(require_dispatcher),
                        db: AsyncSession = Depends(get_registry_db)):
    return private(await details(db, await get_incident(db, incident_id)))


@router.post("/incidents/{incident_id}/acknowledgement")
async def acknowledge(incident_id: UUID, intent: Intent, actor: Account = Depends(require_dispatcher),
                      db: AsyncSession = Depends(get_registry_db)):
    incident = await get_incident(db, incident_id, for_update=True)
    if incident.status in ENDED:
        return problem("INCIDENT_CLOSED", 409)
    if not incident.acknowledged_at:
        incident.acknowledged_at = utc_now()
        await note_event(db, incident, "acknowledged", actor)
    return await updated(db, incident)


@router.post("/incidents/{incident_id}/lock")
async def claim_lock(incident_id: UUID, intent: Intent, body: LockRequest = LockRequest(),
                     actor: Account = Depends(require_dispatcher), db: AsyncSession = Depends(get_registry_db)):
    incident = await get_incident(db, incident_id, for_update=True)
    old = live_lock(incident, utc_now())
    error = lock_error(incident, actor, acquire=True, takeover=body.takeover)
    if error:
        return error
    if not old or old["holder"]["id"] != actor.id:
        await note_event(db, incident, "taken_over" if old else "claimed", actor, event_type="incident.lock_changed")
        if old:
            db.add(AuditLog(account_id=actor.id, action="incident.lock_takeover", target_type="incident",
                            target_id=incident.id, details={"previousHolder": str(old["holder"]["id"])}))
    result = live_lock(incident, utc_now())
    await db.commit()
    return private(result)


@router.delete("/incidents/{incident_id}/lock", status_code=204)
async def release_lock(incident_id: UUID, actor: Account = Depends(require_dispatcher),
                       db: AsyncSession = Depends(get_registry_db)):
    incident = await get_incident(db, incident_id, for_update=True)
    current = live_lock(incident, utc_now())
    if current and incident.locked_by != actor.id:
        return problem("INCIDENT_LOCKED", 409, jsonable_encoder(current))
    if current:
        incident.locked_by = incident.locked_at = incident.lock_expires_at = None
        await note_event(db, incident, "released", actor, event_type="incident.lock_changed")
        await db.commit()
    return Response(status_code=204)


@router.post("/incidents/{incident_id}/location")
async def locate(incident_id: UUID, body: Location, intent: Intent, actor: Account = Depends(require_dispatcher),
                 db: AsyncSession = Depends(get_registry_db)):
    incident = await get_incident(db, incident_id, for_update=True)
    error = lock_error(incident, actor)
    if error:
        return error
    if incident.status in (*RESOLVED, IncidentStatus.assigned, IncidentStatus.en_route):
        return problem("CONFLICT", 409)
    if body.method == "location_share":
        share = await db.get(LocationShareToken, body.locationShareId) if body.locationShareId else None
        if not share or share.incident_id != incident.id or not share.submitted_at:
            return problem("VALIDATION_ERROR", 422)
    structure = await db.get(Structure, body.structureId)
    unit = await db.get(Unit, body.unitId) if body.unitId else None
    if not structure or (body.unitId and (not unit or unit.structure_id != structure.id or unit.status != "active")):
        return problem("VALIDATION_ERROR", 422)
    entrance = await selected_entrance(db, unit, structure, body.entranceId)
    if body.entranceId and (not entrance or entrance.structure_id != structure.id):
        return problem("VALIDATION_ERROR", 422)
    location = {"method": body.method, "structureId": str(structure.id), "unitId": str(unit.id) if unit else None,
                "entranceId": str(entrance.id) if entrance else None, "point": entrance.location if entrance else structure.centroid}
    if any((incident.resolved_location or {}).get(key) != value for key, value in location.items()):
        incident.resolved_location = {**location, "locatedAt": utc_now().isoformat()}
        incident.unit_id = unit.id if unit else None
        incident.pinned_route = incident.route_refusal = None
        await note_event(db, incident, "located", actor)
    return await updated(db, incident)


async def updated(db, incident):
    result = await details(db, incident)
    await db.commit()
    return private(result)


@router.post("/incidents/{incident_id}/assignments", status_code=201)
async def assign(incident_id: UUID, body: Assignment, intent: Intent, request: Request,
                 actor: Account = Depends(require_dispatcher), db: AsyncSession = Depends(get_registry_db)):
    incident = await get_incident(db, incident_id, for_update=True)
    error = lock_error(incident, actor, acquire=True)
    if error:
        return error
    token_id = uuid5(actor.id, f"assignment:{incident.id}:{intent}")
    token = await db.get(ResponderToken, token_id)
    if token:
        if token.assignment["label"] != body.responderLabel.strip() or token.assignment["replaces"] != (
            str(body.replacesAssignmentId) if body.replacesAssignmentId else None
        ):
            return problem("IDEMPOTENCY_KEY_REUSED", 422)
        return private(assignment_data(token, incident, await outcome_for(db, token.id), include_url=True), 201)
    if incident.status in RESOLVED:
        return problem("CONFLICT", 409)
    unit, structure = await records(db, incident)
    if not structure or not structure.code or structure.status.value == "retired":
        return problem("INCIDENT_NOT_LOCATED", 422)
    route = incident.pinned_route
    if not route and incident.route_refusal not in {"OUTSIDE_NETWORK", "NO_ROUTE", "NO_GRAPH_PUBLISHED"}:
        return problem("TOKEN_ROUTE_UNAVAILABLE", 422)
    now = utc_now()
    if body.replacesAssignmentId:
        previous = await db.get(ResponderToken, body.replacesAssignmentId)
        if not previous or previous.incident_id != incident.id or not previous.assignment:
            return problem("NOT_FOUND", 404)
        previous.revoked_at = previous.revoked_at or now
    public_url = await published_origin(db, request)
    entrance_id = route["target"]["entranceId"] if route else (incident.resolved_location or {}).get("entranceId")
    entrance = await selected_entrance(db, unit, structure, entrance_id)
    destination = route["target"]["endPoint"] if route else entrance.location if entrance else structure.centroid
    snapshot = {"label": body.responderLabel.strip(), "baseUrl": public_url.rstrip("/"), "route": route,
                "refusal": incident.route_refusal if not route else None, "destination": destination,
                "replaces": str(body.replacesAssignmentId) if body.replacesAssignmentId else None,
                "structureId": str(structure.id), "code": structure.code, "unitNumber": unit.number if unit else None,
                "unitLabel": unit.label if unit else None, "entranceLabel": entrance.label if entrance else None,
                "photoId": str(entrance.photo_id) if entrance and entrance.photo_id else None}
    token = ResponderToken(id=token_id, incident_id=incident.id, token=fingerprint(sign("responder", token_id)),
                           expires_at=now + ASSIGNMENT_TTL, assignment=snapshot)
    db.add(token)
    incident.status = IncidentStatus.assigned
    incident.assigned_at = now
    await note_event(db, incident, "assigned", actor)
    result = assignment_data(token, incident, include_url=True)
    await db.commit()
    return private(result, 201)


@router.post("/assignments/{assignment_id}/revocation")
async def revoke(assignment_id: UUID, intent: Intent, actor: Account = Depends(require_dispatcher),
                 db: AsyncSession = Depends(get_registry_db)):
    token = await db.get(ResponderToken, assignment_id)
    if not token or not token.assignment:
        return problem("NOT_FOUND", 404)
    incident = await get_incident(db, token.incident_id, for_update=True)
    error = lock_error(incident, actor)
    if error:
        return error
    await db.refresh(token)
    if not token.revoked_at:
        token.revoked_at = utc_now()
        await note_event(db, incident, "assignment_revoked", actor)
    result = assignment_data(token, incident, await outcome_for(db, token.id))
    await db.commit()
    return private(result)


async def valid_link(db, secret, *, mutate=False):
    secret = (secret or "").strip()
    token = await db.scalar(select(ResponderToken).where(ResponderToken.token == fingerprint(secret)))
    if token is None and secret:
        # A short job code opens the newest live assignment for that incident.
        incident = await db.scalar(select(Incident).where(func.upper(Incident.public_code) == secret.upper()))
        if incident is None:
            return None, None, problem("LINK_INVALID", 404)
        # A deleted or finished job says so, rather than pretending a team is still coming.
        if incident.deleted_at is not None or incident.status in ENDED:
            return None, None, problem("DISPATCH_ENDED", 410)
        token = await db.scalar(select(ResponderToken).where(
            ResponderToken.incident_id == incident.id, ResponderToken.revoked_at.is_(None),
            ResponderToken.assignment.is_not(None)).order_by(ResponderToken.created_at.desc()).limit(1))
        if token is None:
            return None, None, problem("ASSIGNMENT_PENDING", 409)
    if not token or not token.assignment:
        return None, None, problem("LINK_INVALID", 404)
    incident = await get_incident(db, token.incident_id, for_update=mutate)
    if mutate:
        await db.refresh(token)
    if incident.status in ENDED:
        return None, None, problem("DISPATCH_ENDED", 410)
    if token.revoked_at:
        return None, None, problem("LINK_REVOKED", 410)
    if token.expires_at <= utc_now():
        return None, None, problem("LINK_EXPIRED", 410)
    structure = await db.get(Structure, UUID(token.assignment["structureId"]))
    if not structure or structure.status.value == "retired":
        return None, None, problem("LINK_REVOKED", 410)
    return token, incident, None


@router.get("/public/campus-buildings")
async def campus_buildings(db: AsyncSession = Depends(get_registry_db)):
    # Only the public OSM snapshot may be displayed on the anonymous request map.
    snapshot = json.loads(Path("/app/fixtures/seed/rvce.json").read_bytes())
    buildings = {UUID(row["id"]): row for row in snapshot["structures"]}
    query = select(Structure.id, Structure.code).where(
        Structure.id.in_(buildings.keys()), Structure.status == StructureStatus.confirmed,
        Structure.code.is_not(None))
    return private([{**{key: buildings[key_id][key] for key in ("id", "landmarkName", "footprint", "centroid")},
                     "code": code, "status": "confirmed"} for key_id, code in await db.execute(query)])


async def request_location(db, raw):
    code, number, error = normalize_code(raw)
    if error:
        return None
    structure = await db.scalar(select(Structure).where(
        Structure.code == code, Structure.status == StructureStatus.confirmed,
        ~select(RetiredCode).where(RetiredCode.code == code).exists()))
    if not structure:
        return None
    unit = None
    if number is not None:
        unit = await db.scalar(select(Unit).where(Unit.structure_id == structure.id,
                                                 Unit.number == number, Unit.status == "active"))
        if not unit:
            return None
    entrance = await selected_entrance(db, unit, structure)
    return {"method": "code", "structureId": str(structure.id), "unitId": str(unit.id) if unit else None,
            "entranceId": str(entrance.id) if entrance else None, "locatedAt": utc_now().isoformat(),
            "point": entrance.location if entrance else structure.centroid}


class ResidentRequest(BaseModel):
    buildingCode: str | None = Field(default=None, max_length=40)
    name: str = Field(min_length=1, max_length=80)
    phone: str = Field(min_length=6, max_length=20)
    kind: Literal["medical", "fire", "security", "other"] = "other"
    note: str | None = Field(default=None, max_length=400)
    position: Fix | None = None


@router.post("/public/requests", status_code=201)
async def public_request(body: ResidentRequest, intent: Intent, request: Request,
                         db: AsyncSession = Depends(get_registry_db)):
    """A resident asks for help without an account; it lands in the dispatch queue."""
    note = f"Resident request · {body.kind} · {body.name} · {body.phone}"
    if body.note:
        note += f" · {body.note}"
    location = await request_location(db, body.buildingCode) if body.buildingCode else None
    if body.buildingCode and not location:
        note += f" - Unverified building code: {body.buildingCode}"
    client_id = uuid5(UUID(int=0), f"resident-request:{intent}")
    incident = await db.scalar(
        insert(Incident).values(client_id=client_id, source="resident", dispatch_note=note[:1000],
                                resolved_location=location, unit_id=location and location["unitId"],
                                sos_device_position=body.position.model_dump(mode="json") if body.position else None,
                                public_code=await unique_job_code(db))
        .on_conflict_do_nothing(index_elements=[Incident.client_id]).returning(Incident))
    if incident is None:
        incident = await db.scalar(select(Incident).where(Incident.client_id == client_id))
        if incident is None:
            return problem("VALIDATION_ERROR", 422)
    else:
        await append_event(db, "incident.created", {"incidentId": str(incident.id)}, DISPATCH_ROLES)
    await db.commit()
    return private({"incidentId": incident.id, "reference": incident.public_code or str(incident.id)[-6:].upper()}, 201)


@router.get("/public/responder/{token}")
async def responder_view(token: str, db: AsyncSession = Depends(get_registry_db)):
    link, incident, error = await valid_link(db, token)
    if error:
        return error
    snapshot = link.assignment
    photo = await db.get(Photo, UUID(snapshot["photoId"])) if snapshot["photoId"] else None
    outcome = await outcome_for(db, link.id)
    return private({"incidentNumber": incident.id.int % 1_000_000_000, "code": snapshot["code"],
                    "unitNumber": snapshot["unitNumber"], "unitLabel": snapshot["unitLabel"], "route": snapshot["route"],
                    "routeUnavailableReason": snapshot["refusal"], "entranceLabel": snapshot["entranceLabel"],
                    "destination": snapshot["destination"], "expiresAt": link.expires_at,
                    "hasEntrancePhoto": bool(photo and photo.uploaded_at and not photo.deleted_at),
                    "outcomeRecorded": outcome.outcome.value if outcome else None})


@router.get("/public/responder/{token}/entrance-photo")
async def responder_photo(token: str, db: AsyncSession = Depends(get_registry_db)):
    link, _, error = await valid_link(db, token)
    if error:
        return error
    photo_id = link.assignment["photoId"]
    photo = await db.get(Photo, UUID(photo_id)) if photo_id else None
    if not photo or not photo.uploaded_at or photo.deleted_at or not Path(photo.thumbnail_path).is_file():
        return problem("NOT_FOUND", 404)
    return FileResponse(photo.thumbnail_path, media_type="image/jpeg", headers=PRIVATE)


async def record_outcome(db, incident, outcome, structure_id, *, actor=None, note=None,
                         tags=(), position=None, destination=None, pressed=None, evidence_ids=()):
    now = utc_now()
    failed = outcome == "couldnt_find"
    incident.status = IncidentStatus.couldnt_find if failed else IncidentStatus.reached
    if failed:
        incident.couldnt_find_at, incident.couldnt_find_note, incident.couldnt_find_position = now, note, position
    else:
        incident.reached_at, incident.reached_note, incident.reached_position = now, note, position
    point = (position["lon"], position["lat"]) if position else None
    far = bool(point and destination and position["accuracyM"] <= 25 and meters(point, destination["coordinates"]) > 50)
    evidence = {"type": "dispatch_outcome", "incidentId": str(incident.id), "tags": list(tags),
                "photoIds": list(evidence_ids), "position": position}
    tasks = []
    if structure_id and (failed or far):
        tasks.append(Task(structure_id=structure_id, priority=TaskPriority.P1 if failed else TaskPriority.P2,
                    title="Responder could not find location" if failed else "Responder reached a different location",
                    description=note, evidence=evidence))
    if structure_id and "path_problem" in tags:
        tasks.append(Task(structure_id=structure_id, priority=TaskPriority.P4, title="Check reported graph problem",
                    evidence=evidence))
    if tasks:
        structure = await db.get(Structure, structure_id)
        db.add_all(tasks)
        await log_tasks(db, tasks, structure.zone_id, actor.id if actor else None)
    await note_event(db, incident, "outcome_reported", actor, event_type="incident.outcome_reported",
                     details={"outcome": outcome, "pressedAt": pressed.isoformat() if pressed else None})


@router.post("/public/responder/{token}/outcome", status_code=201)
async def responder_outcome(token: str, body: Outcome, intent: Intent, db: AsyncSession = Depends(get_registry_db)):
    link, incident, error = await valid_link(db, token, mutate=True)
    if error:
        return error
    digest = sign("outcome", body.model_dump_json())
    previous = await outcome_for(db, link.id)
    if previous:
        if previous.intent_id != intent or previous.request_hash != digest:
            return problem("IDEMPOTENCY_KEY_REUSED" if previous.intent_id == intent else "CONFLICT", 422)
        return private({"recordedAt": previous.received_at, "photoIds": previous.photo_ids}, 201)
    if incident.status in RESOLVED:
        return problem("INCIDENT_CLOSED", 410)
    ids = [str(photo.photoId) for photo in body.photos]
    if len(ids) != len(set(ids)):
        return problem("PHOTO_ID_CONFLICT", 422)
    structure_id = UUID(link.assignment["structureId"])
    for photo in body.photos:
        created = await db.scalar(insert(Photo).values(
            id=photo.photoId, sha256=photo.sha256, size_bytes=photo.sizeBytes, structure_id=structure_id,
            content_type="image/jpeg", original_path="", thumbnail_path="",
        ).on_conflict_do_nothing().returning(Photo.id))
        if not created:
            return problem("PHOTO_ID_CONFLICT", 422)
    position = body.position.model_dump(mode="json") if body.position else None
    record = ResponderOutcomeRecord(incident_id=incident.id, responder_token_id=link.id, intent_id=intent,
                                    request_hash=digest, outcome=ResponderOutcome(body.outcome), pressed_at=body.pressedAt,
                                    note=body.note, position=position, photo_ids=ids)
    db.add(record)
    await record_outcome(db, incident, body.outcome, structure_id, note=body.note, tags=body.tags,
                         position=position, destination=link.assignment["destination"], pressed=body.pressedAt, evidence_ids=ids)
    result = {"recordedAt": record.received_at, "photoIds": ids}
    await db.commit()
    return private(result, 201)


@router.put("/public/responder/{token}/photos/{photo_id}", status_code=201)
async def responder_upload(token: str, photo_id: UUID, request: Request,
                           digest: str = Header(alias="X-Content-Sha256", pattern=r"^[a-f0-9]{64}$"),
                           db: AsyncSession = Depends(get_registry_db)):
    link, _, error = await valid_link(db, token, mutate=True)
    if error:
        return error
    outcome = await outcome_for(db, link.id)
    if not outcome or str(photo_id) not in (outcome.photo_ids or []):
        return problem("PHOTO_NOT_DECLARED", 409)
    photo = await db.get(Photo, photo_id, with_for_update=True)
    if not photo:
        return problem("PHOTO_NOT_DECLARED", 409)
    response = await store_declared_jpeg(db, photo, request, digest)
    response.headers.update(PRIVATE)
    return response


@router.post("/incidents/{incident_id}/outcome")
async def dispatcher_outcome(incident_id: UUID, body: DispatchOutcome, intent: Intent,
                             actor: Account = Depends(require_dispatcher), db: AsyncSession = Depends(get_registry_db)):
    incident = await get_incident(db, incident_id, for_update=True)
    error = lock_error(incident, actor)
    if error:
        return error
    kind = "reached" if body.outcome == "reached" else "couldnt_find"
    if incident.status not in RESOLVED:
        _, structure = await records(db, incident)
        if not structure:
            return problem("INCIDENT_NOT_LOCATED", 422)
        await record_outcome(db, incident, kind, structure.id, actor=actor, note=body.note)
    elif incident.status.value != kind:
        return problem("CONFLICT", 409)
    return await updated(db, incident)


async def finish(db, incident, actor, kind, cancellation=None):
    if incident.status.value == kind:
        return await updated(db, incident)
    error = lock_error(incident, actor)
    if error:
        return error
    now = utc_now()
    if kind == "closed":
        if incident.status not in RESOLVED:
            return problem("CONFLICT", 409)
        incident.closed_at = now
    else:
        if incident.status in RESOLVED:
            return problem("CONFLICT", 409)
        incident.cancelled_at, incident.cancelled_reason = now, cancellation.reason
    incident.status = IncidentStatus(kind)
    incident.locked_by = incident.locked_at = incident.lock_expires_at = None
    tokens = (await db.scalars(select(ResponderToken).where(ResponderToken.incident_id == incident.id,
                                                           ResponderToken.revoked_at.is_(None)))).all()
    for token in tokens:
        token.revoked_at = now
    await note_event(db, incident, kind, actor)
    return await updated(db, incident)


@router.post("/incidents/{incident_id}/cancellation")
async def cancel(incident_id: UUID, body: Cancellation, intent: Intent, actor: Account = Depends(require_dispatcher),
                 db: AsyncSession = Depends(get_registry_db)):
    return await finish(db, await get_incident(db, incident_id, for_update=True), actor, "cancelled", body)


@router.post("/incidents/{incident_id}/closure")
async def close(incident_id: UUID, intent: Intent, actor: Account = Depends(require_dispatcher),
                db: AsyncSession = Depends(get_registry_db)):
    return await finish(db, await get_incident(db, incident_id, for_update=True), actor, "closed")


@router.delete("/incidents/{incident_id}", status_code=204)
async def remove(incident_id: UUID, intent: Intent, actor: Account = Depends(require_dispatcher),
                 db: AsyncSession = Depends(get_registry_db)):
    """Take a request out of the queue.

    The row stays behind: dispatch history is evidence, and a responder link that
    was already handed out must resolve to 'gone' rather than to a live job.
    """
    incident = await get_incident(db, incident_id, for_update=True)
    now = utc_now()

    tokens = (await db.scalars(select(ResponderToken).where(
        ResponderToken.incident_id == incident.id, ResponderToken.revoked_at.is_(None)))).all()
    for token in tokens:
        token.revoked_at = now

    if incident.status not in RESOLVED and incident.status is not IncidentStatus.cancelled:
        incident.status = IncidentStatus.cancelled
        incident.cancelled_at, incident.cancelled_reason = now, "deleted"
    incident.locked_by = incident.locked_at = incident.lock_expires_at = None
    incident.deleted_at = now

    await note_event(db, incident, "deleted", actor)
    await append_event(db, "incident.deleted", {"incidentId": str(incident.id)},
                       (AccountRole.admin, AccountRole.dispatcher))
    await db.commit()
    return Response(status_code=204)
