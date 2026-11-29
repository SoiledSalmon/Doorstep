from fastapi import APIRouter, Depends, HTTPException, status, Query, Header
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, or_
from pydantic import BaseModel, Field
from typing import Optional, List
import uuid
from datetime import datetime, timezone, timedelta

from app.database import get_registry_db
from app.security import get_current_account, require_dispatcher, require_staff
from app.devices import verify_device_not_revoked
from app.models import (
    Incident, IncidentStatus, IncidentTimeline, IncidentLock, LockStatus,
    LocationShareToken, ResponderToken, ResponderOutcome as ResponderOutcomeRecord, ResponderOutcome as ResponderOutcomeEnum,
    Unit, Device, Account, Structure, AuditLog,
)
from app.errors import ErrorCode, error_response
from app.code_module import normalize_code

router = APIRouter(prefix="/incidents", tags=["incidents"])


class IncidentResponse(BaseModel):
    id: str
    clientId: str
    status: str
    unitId: Optional[str]
    source: str
    sosDevicePosition: Optional[dict]
    sosGpsAvailable: bool
    locationMethod: Optional[str]
    lockedBy: Optional[str]
    lockedAt: Optional[str]
    assignedResponderDeviceId: Optional[str]
    acknowledgedAt: Optional[str]
    escalatedAt: Optional[str]
    reachedAt: Optional[str]
    reachedPosition: Optional[dict]
    reachedNote: Optional[str]
    couldntFindAt: Optional[str]
    couldntFindPosition: Optional[dict]
    couldntFindNote: Optional[str]
    cancelledAt: Optional[str]
    cancelledReason: Optional[str]
    closedAt: Optional[str]
    publicAddressAtCreation: Optional[str]
    createdAt: str


class IncidentListResponse(BaseModel):
    data: List[IncidentResponse]
    nextCursor: Optional[str] = None


class IncidentCreateRequest(BaseModel):
    clientId: str
    unitId: Optional[str] = None
    source: str  # sos, manual_call
    sosDevicePosition: Optional[dict] = None
    sosGpsAvailable: bool = False


class IncidentAcknowledgeRequest(BaseModel):
    incidentId: str


class IncidentLockRequest(BaseModel):
    incidentId: str


class IncidentAssignRequest(BaseModel):
    incidentId: str
    responderDeviceId: str


class IncidentOutcomeRequest(BaseModel):
    incidentId: str
    responderTokenId: str
    outcome: str  # reached, couldnt_find
    pressedAt: str  # Client-reported time (ISO)
    position: Optional[dict] = None
    note: Optional[str] = None
    photoIds: Optional[List[str]] = None


class LocationShareCreateRequest(BaseModel):
    incidentId: str
    expiresInMinutes: int = 30


class ResponderTokenCreateRequest(BaseModel):
    incidentId: str
    expiresInMinutes: int = 60


ESCALATION_TIMEOUT_MINUTES = 5
LOCK_TIMEOUT_MINUTES = 10


@router.post("", response_model=IncidentResponse, status_code=201)
async def create_incident(
    request: IncidentCreateRequest,
    db: AsyncSession = Depends(get_registry_db),
    device: Device = Depends(verify_device_not_revoked),
):
    """Create an incident (SOS or manual call) - idempotent on clientId (DS-01)."""
    client_id = uuid.UUID(request.clientId)

    # Check for existing incident with same clientId (DS-01)
    existing = await db.execute(select(Incident).where(Incident.client_id == client_id))
    existing_incident = existing.scalar_one_or_none()
    if existing_incident:
        return IncidentResponse(
            id=str(existing_incident.id),
            clientId=str(existing_incident.client_id),
            status=existing_incident.status.value,
            unitId=str(existing_incident.unit_id) if existing_incident.unit_id else None,
            source=existing_incident.source,
            sosDevicePosition=existing_incident.sos_device_position,
            sosGpsAvailable=existing_incident.sos_gps_available,
            locationMethod=existing_incident.location_method,
            lockedBy=str(existing_incident.locked_by) if existing_incident.locked_by else None,
            lockedAt=existing_incident.locked_at.isoformat() if existing_incident.locked_at else None,
            assignedResponderDeviceId=str(existing_incident.assigned_responder_device_id) if existing_incident.assigned_responder_device_id else None,
            acknowledgedAt=existing_incident.acknowledged_at.isoformat() if existing_incident.acknowledged_at else None,
            escalatedAt=existing_incident.escalated_at.isoformat() if existing_incident.escalated_at else None,
            reachedAt=existing_incident.reached_at.isoformat() if existing_incident.reached_at else None,
            reachedPosition=existing_incident.reached_position,
            reachedNote=existing_incident.reached_note,
            couldntFindAt=existing_incident.couldnt_find_at.isoformat() if existing_incident.couldnt_find_at else None,
            couldntFindPosition=existing_incident.couldnt_find_position,
            couldntFindNote=existing_incident.couldnt_find_note,
            cancelledAt=existing_incident.cancelled_at.isoformat() if existing_incident.cancelled_at else None,
            cancelledReason=existing_incident.cancelled_reason,
            closedAt=existing_incident.closed_at.isoformat() if existing_incident.closed_at else None,
            publicAddressAtCreation=existing_incident.public_address_at_creation,
            createdAt=existing_incident.created_at.isoformat(),
        )

    # Verify unit if provided
    unit = None
    if request.unitId:
        unit_result = await db.execute(select(Unit).where(Unit.id == uuid.UUID(request.unitId)))
        unit = unit_result.scalar_one_or_none()
        if not unit:
            raise HTTPException(status_code=404, detail="Unit not found")

    incident = Incident(
        client_id=client_id,
        unit_id=unit.id if unit else None,
        source=request.source,
        sos_device_position=request.sosDevicePosition,
        sos_gps_available=request.sosGpsAvailable,
        location_method="sos" if request.source == "sos" else "manual_call",
        public_address_at_creation=None,  # Would be set from config
    )
    db.add(incident)
    await db.flush()

    # Create timeline event
    timeline = IncidentTimeline(
        incident_id=incident.id,
        event_type="incident.created",
        actor_type="resident" if request.source == "sos" else "dispatcher",
        actor_id=device.account_id,
        details={"source": request.source, "unitId": str(unit.id) if unit else None},
    )
    db.add(timeline)

    # Create lock for dispatcher
    lock = IncidentLock(
        incident_id=incident.id,
        dispatcher_id=device.account_id,
        expires_at=func.now() + timedelta(minutes=LOCK_TIMEOUT_MINUTES),
    )
    db.add(lock)
    incident.locked_by = device.account_id
    incident.locked_at = func.now()
    incident.lock_expires_at = lock.expires_at

    await db.commit()

    return IncidentResponse(
        id=str(incident.id),
        clientId=str(incident.client_id),
        status=incident.status.value,
        unitId=str(incident.unit_id) if incident.unit_id else None,
        source=incident.source,
        sosDevicePosition=incident.sos_device_position,
        sosGpsAvailable=incident.sos_gps_available,
        locationMethod=incident.location_method,
        lockedBy=str(incident.locked_by) if incident.locked_by else None,
        lockedAt=incident.locked_at.isoformat() if incident.locked_at else None,
        assignedResponderDeviceId=str(incident.assigned_responder_device_id) if incident.assigned_responder_device_id else None,
        acknowledgedAt=incident.acknowledged_at.isoformat() if incident.acknowledged_at else None,
        escalatedAt=incident.escalated_at.isoformat() if incident.escalated_at else None,
        reachedAt=incident.reached_at.isoformat() if incident.reached_at else None,
        reachedPosition=incident.reached_position,
        reachedNote=incident.reached_note,
        couldntFindAt=incident.couldnt_find_at.isoformat() if incident.couldnt_find_at else None,
        couldntFindPosition=incident.couldnt_find_position,
        couldntFindNote=incident.couldnt_find_note,
        cancelledAt=incident.cancelled_at.isoformat() if incident.cancelled_at else None,
        cancelledReason=incident.cancelled_reason,
        closedAt=incident.closed_at.isoformat() if incident.closed_at else None,
        publicAddressAtCreation=incident.public_address_at_creation,
        createdAt=incident.created_at.isoformat(),
    )


@router.get("", response_model=IncidentListResponse)
async def list_incidents(
    status: Optional[str] = Query(None),
    cursor: Optional[str] = Query(None),
    limit: int = Query(50, le=200),
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_dispatcher),
):
    """List incidents (dispatcher sees all)."""
    query = select(Incident).order_by(Incident.created_at.desc())

    if status:
        query = query.where(Incident.status == IncidentStatus(status))
    if cursor:
        query = query.where(Incident.id < uuid.UUID(cursor))

    query = query.limit(limit + 1)
    result = await db.execute(query)
    incidents = result.scalars().all()

    has_more = len(incidents) > limit
    if has_more:
        incidents = incidents[:limit]
        next_cursor = str(incidents[-1].id)
    else:
        next_cursor = None

    return IncidentListResponse(
        data=[
            IncidentResponse(
                id=str(i.id),
                clientId=str(i.client_id),
                status=i.status.value,
                unitId=str(i.unit_id) if i.unit_id else None,
                source=i.source,
                sosDevicePosition=i.sos_device_position,
                sosGpsAvailable=i.sos_gps_available,
                locationMethod=i.location_method,
                lockedBy=str(i.locked_by) if i.locked_by else None,
                lockedAt=i.locked_at.isoformat() if i.locked_at else None,
                assignedResponderDeviceId=str(i.assigned_responder_device_id) if i.assigned_responder_device_id else None,
                acknowledgedAt=i.acknowledged_at.isoformat() if i.acknowledged_at else None,
                escalatedAt=i.escalated_at.isoformat() if i.escalated_at else None,
                reachedAt=i.reached_at.isoformat() if i.reached_at else None,
                reachedPosition=i.reached_position,
                reachedNote=i.reached_note,
                couldntFindAt=i.couldnt_find_at.isoformat() if i.couldnt_find_at else None,
                couldntFindPosition=i.couldnt_find_position,
                couldntFindNote=i.couldnt_find_note,
                cancelledAt=i.cancelled_at.isoformat() if i.cancelled_at else None,
                cancelledReason=i.cancelled_reason,
                closedAt=i.closed_at.isoformat() if i.closed_at else None,
                publicAddressAtCreation=i.public_address_at_creation,
                createdAt=i.created_at.isoformat(),
            )
            for i in incidents
        ],
        nextCursor=next_cursor,
    )


@router.get("/{incident_id}", response_model=IncidentResponse)
async def get_incident(
    incident_id: str,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_dispatcher),
):
    """Get incident details."""
    result = await db.execute(select(Incident).where(Incident.id == uuid.UUID(incident_id)))
    incident = result.scalar_one_or_none()
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")

    return IncidentResponse(
        id=str(incident.id),
        clientId=str(incident.client_id),
        status=incident.status.value,
        unitId=str(incident.unit_id) if incident.unit_id else None,
        source=incident.source,
        sosDevicePosition=incident.sos_device_position,
        sosGpsAvailable=incident.sos_gps_available,
        locationMethod=incident.location_method,
        lockedBy=str(incident.locked_by) if incident.locked_by else None,
        lockedAt=incident.locked_at.isoformat() if incident.locked_at else None,
        assignedResponderDeviceId=str(incident.assigned_responder_device_id) if incident.assigned_responder_device_id else None,
        acknowledgedAt=incident.acknowledged_at.isoformat() if incident.acknowledged_at else None,
        escalatedAt=incident.escalated_at.isoformat() if incident.escalated_at else None,
        reachedAt=incident.reached_at.isoformat() if incident.reached_at else None,
        reachedPosition=incident.reached_position,
        reachedNote=incident.reached_note,
        couldntFindAt=incident.couldnt_find_at.isoformat() if incident.couldnt_find_at else None,
        couldntFindPosition=incident.couldnt_find_position,
        couldntFindNote=incident.couldnt_find_note,
        cancelledAt=incident.cancelled_at.isoformat() if incident.cancelled_at else None,
        cancelledReason=incident.cancelled_reason,
        closedAt=incident.closed_at.isoformat() if incident.closed_at else None,
        publicAddressAtCreation=incident.public_address_at_creation,
        createdAt=incident.created_at.isoformat(),
    )


@router.post("/{incident_id}/acknowledge")
async def acknowledge_incident(
    incident_id: str,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_dispatcher),
):
    """Acknowledge an incident (DS-04: escalation timer)."""
    result = await db.execute(select(Incident).where(Incident.id == uuid.UUID(incident_id)))
    incident = result.scalar_one_or_none()
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")

    incident.status = IncidentStatus.acknowledged
    incident.acknowledged_at = func.now()

    # Cancel escalation timer
    incident.escalated_at = None

    # Extend lock
    lock_result = await db.execute(select(IncidentLock).where(IncidentLock.incident_id == incident.id))
    lock = lock_result.scalar_one_or_none()
    if lock:
        lock.expires_at = func.now() + timedelta(minutes=LOCK_TIMEOUT_MINUTES)
        incident.lock_expires_at = lock.expires_at

    # Timeline
    timeline = IncidentTimeline(
        incident_id=incident.id,
        event_type="incident.acknowledged",
        actor_type="dispatcher",
        actor_id=account.id,
        details={},
    )
    db.add(timeline)

    await db.commit()

    return {"status": "acknowledged"}


@router.post("/{incident_id}/lock")
async def lock_incident(
    incident_id: str,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_dispatcher),
):
    """Lock/claim an incident (DS-09)."""
    result = await db.execute(select(Incident).where(Incident.id == uuid.UUID(incident_id)))
    incident = result.scalar_one_or_none()
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")

    # Check existing lock
    lock_result = await db.execute(select(IncidentLock).where(IncidentLock.incident_id == incident.id))
    lock = lock_result.scalar_one_or_none()

    if lock and lock.status == LockStatus.active:
        if lock.dispatcher_id == account.id:
            # Already locked by this dispatcher - renew
            lock.expires_at = func.now() + timedelta(minutes=LOCK_TIMEOUT_MINUTES)
            incident.lock_expires_at = lock.expires_at
        else:
            # Locked by another dispatcher
            raise HTTPException(status_code=409, detail="INCIDENT_LOCKED_BY_OTHER")

    # Create or update lock
    if lock:
        lock.dispatcher_id = account.id
        lock.status = LockStatus.active
        lock.claimed_at = func.now()
        lock.expires_at = func.now() + timedelta(minutes=LOCK_TIMEOUT_MINUTES)
    else:
        lock = IncidentLock(
            incident_id=incident.id,
            dispatcher_id=account.id,
            expires_at=func.now() + timedelta(minutes=LOCK_TIMEOUT_MINUTES),
        )
        db.add(lock)

    incident.locked_by = account.id
    incident.locked_at = func.now()
    incident.lock_expires_at = lock.expires_at

    # Timeline
    timeline = IncidentTimeline(
        incident_id=incident.id,
        event_type="incident.locked",
        actor_type="dispatcher",
        actor_id=account.id,
        details={},
    )
    db.add(timeline)

    await db.commit()

    return {"status": "locked", "expiresAt": lock.expires_at.isoformat()}


@router.post("/{incident_id}/takeover")
async def takeover_incident(
    incident_id: str,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_dispatcher),
):
    """Take over a locked incident (DS-10)."""
    result = await db.execute(select(Incident).where(Incident.id == uuid.UUID(incident_id)))
    incident = result.scalar_one_or_none()
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")

    lock_result = await db.execute(select(IncidentLock).where(IncidentLock.incident_id == incident.id))
    lock = lock_result.scalar_one_or_none()
    if not lock or lock.status != LockStatus.active:
        raise HTTPException(status_code=422, detail="No active lock to take over")

    if lock.dispatcher_id == account.id:
        raise HTTPException(status_code=422, detail="Already locked by you")

    # Take over
    old_dispatcher = lock.dispatcher_id
    lock.dispatcher_id = account.id
    lock.taken_over_at = func.now()
    lock.taken_over_by = account.id
    lock.status = LockStatus.taken_over
    lock.expires_at = func.now() + timedelta(minutes=LOCK_TIMEOUT_MINUTES)

    incident.locked_by = account.id
    incident.locked_at = func.now()
    incident.lock_expires_at = lock.expires_at

    # Timeline
    timeline = IncidentTimeline(
        incident_id=incident.id,
        event_type="incident.taken_over",
        actor_type="dispatcher",
        actor_id=account.id,
        details={"previousDispatcher": str(old_dispatcher)},
    )
    db.add(timeline)

    # Audit
    audit = AuditLog(
        account_id=account.id,
        action="incident.takeover",
        target_type="incident",
        target_id=incident.id,
        details={"previousDispatcher": str(old_dispatcher)},
    )
    db.add(audit)

    await db.commit()

    return {"status": "taken_over"}


@router.post("/{incident_id}/assign")
async def assign_responder(
    incident_id: str,
    responder_device_id: str = Query(...),
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_dispatcher),
):
    """Assign a responder to an incident (DS-08)."""
    result = await db.execute(select(Incident).where(Incident.id == uuid.UUID(incident_id)))
    incident = result.scalar_one_or_none()
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")

    # Verify lock
    if incident.locked_by != account.id:
        raise HTTPException(status_code=403, detail="Not locked by you")

    responder_result = await db.execute(select(Device).where(Device.id == uuid.UUID(responder_device_id)))
    responder = responder_result.scalar_one_or_none()
    if not responder:
        raise HTTPException(status_code=404, detail="Responder device not found")

    incident.assigned_responder_device_id = responder.id
    incident.assigned_at = func.now()
    incident.status = IncidentStatus.assigned

    # Create responder token
    token = ResponderToken(
        incident_id=incident.id,
        token=uuid.uuid4().hex[:32],
        responder_device_id=responder.id,
        expires_at=func.now() + timedelta(minutes=60),
    )
    db.add(token)

    # Timeline
    timeline = IncidentTimeline(
        incident_id=incident.id,
        event_type="incident.assigned",
        actor_type="dispatcher",
        actor_id=account.id,
        details={"responderDeviceId": responder_device_id},
    )
    db.add(timeline)

    await db.commit()
    await db.refresh(token)

    return {
        "status": "assigned",
        "responderToken": token.token,
        "responderTokenId": str(token.id),
        "expiresAt": token.expires_at.isoformat(),
    }


@router.post("/{incident_id}/outcome")
async def record_outcome(
    incident_id: str,
    request: IncidentOutcomeRequest,
    db: AsyncSession = Depends(get_registry_db),
    device: Device = Depends(verify_device_not_revoked),
):
    """Record responder outcome (DS-16: queued with pressedAt)."""
    result = await db.execute(select(Incident).where(Incident.id == uuid.UUID(incident_id)))
    incident = result.scalar_one_or_none()
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")

    # Verify responder token
    token_result = await db.execute(
        select(ResponderToken).where(
            ResponderToken.id == uuid.UUID(request.responderTokenId),
            ResponderToken.incident_id == incident.id,
        )
    )
    token = token_result.scalar_one_or_none()
    if not token or token.revoked_at or token.expires_at < func.now():
        raise HTTPException(status_code=403, detail="Invalid or expired responder token")

    if token.responder_device_id != device.id:
        raise HTTPException(status_code=403, detail="Token not for this device")

    # Parse pressedAt (client-reported time)
    try:
        pressed_at = datetime.fromisoformat(request.pressedAt.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid pressedAt format")

    outcome_enum = ResponderOutcomeEnum.reached if request.outcome == "reached" else ResponderOutcomeEnum.couldnt_find

    outcome = ResponderOutcomeRecord(
        incident_id=incident.id,
        responder_token_id=token.id,
        outcome=outcome_enum,
        pressed_at=pressed_at,
        position=request.position,
        note=request.note,
        photo_ids=request.photoIds or [],
    )
    db.add(outcome)

    if outcome_enum == ResponderOutcomeEnum.reached:
        incident.status = IncidentStatus.reached
        incident.reached_at = func.now()
        incident.reached_position = request.position
        incident.reached_note = request.note
    else:
        incident.status = IncidentStatus.couldnt_find
        incident.couldnt_find_at = func.now()
        incident.couldnt_find_position = request.position
        incident.couldnt_find_note = request.note

        # Create P1 verification task (B7.2)
        if incident.unit_id:
            from app.models import Task, TaskPriority
            task = Task(
                structure_id=incident.unit_id,  # This should be structure_id
                priority=TaskPriority.P1,
                title=f"Responder couldn't find {incident.unit_id}",
                description=request.note or "Responder reported could not find location",
                evidence={
                    "type": "dispatch_outcome",
                    "outcome": "couldnt_find",
                    "responderPosition": request.position,
                    "note": request.note,
                },
            )
            db.add(task)

    # Timeline
    timeline = IncidentTimeline(
        incident_id=incident.id,
        event_type=f"incident.{request.outcome}",
        actor_type="responder",
        actor_id=device.id,
        details={"pressedAt": request.pressedAt, "position": request.position, "note": request.note},
    )
    db.add(timeline)

    # Revoke token
    token.revoked_at = func.now()

    await db.commit()

    return {"status": "recorded", "outcome": request.outcome}


@router.post("/{incident_id}/cancel")
async def cancel_incident(
    incident_id: str,
    reason: str = Query(...),
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_dispatcher),
):
    """Cancel an incident (DS-19)."""
    result = await db.execute(select(Incident).where(Incident.id == uuid.UUID(incident_id)))
    incident = result.scalar_one_or_none()
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")

    incident.status = IncidentStatus.cancelled
    incident.cancelled_at = func.now()
    incident.cancelled_reason = reason

    # Revoke tokens
    await db.execute(
        ResponderToken.__table__.update()
        .where(ResponderToken.incident_id == incident.id)
        .values(revoked_at=func.now())
    )
    await db.execute(
        LocationShareToken.__table__.update()
        .where(LocationShareToken.incident_id == incident.id)
        .values(submitted_at=func.now())
    )

    # Timeline
    timeline = IncidentTimeline(
        incident_id=incident.id,
        event_type="incident.cancelled",
        actor_type="dispatcher",
        actor_id=account.id,
        details={"reason": reason},
    )
    db.add(timeline)

    await db.commit()

    return {"status": "cancelled"}


# Location share tokens
@router.post("/location-share", response_model=dict)
async def create_location_share(
    request: LocationShareCreateRequest,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_dispatcher),
):
    """Create a location share token for caller (DS-11)."""
    result = await db.execute(select(Incident).where(Incident.id == uuid.UUID(request.incidentId)))
    incident = result.scalar_one_or_none()
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")

    token = LocationShareToken(
        incident_id=incident.id,
        token=uuid.uuid4().hex[:32],
        expires_at=func.now() + timedelta(minutes=request.expiresInMinutes),
    )
    db.add(token)
    await db.commit()

    return {"token": token.token, "expiresAt": token.expires_at.isoformat()}


@router.get("/location-share/{token}")
async def get_location_share(
    token: str,
    db: AsyncSession = Depends(get_registry_db),
):
    """Get location share token details (for caller page)."""
    result = await db.execute(select(LocationShareToken).where(LocationShareToken.token == token))
    ls_token = result.scalar_one_or_none()
    if not ls_token:
        raise HTTPException(status_code=404, detail="Token not found")

    if ls_token.expires_at < func.now():
        return {"status": "expired"}

    return {
        "status": "valid",
        "incidentId": str(ls_token.incident_id),
        "submittedAt": ls_token.submitted_at.isoformat() if ls_token.submitted_at else None,
        "submissionCount": ls_token.submission_count,
    }


@router.post("/location-share/{token}/submit")
async def submit_location_share(
    token: str,
    position: dict,
    landmarkText: Optional[str] = None,
    db: AsyncSession = Depends(get_registry_db),
):
    """Submit caller location (DS-12)."""
    result = await db.execute(select(LocationShareToken).where(LocationShareToken.token == token))
    ls_token = result.scalar_one_or_none()
    if not ls_token:
        raise HTTPException(status_code=404, detail="Token not found")

    if ls_token.expires_at < func.now():
        raise HTTPException(status_code=410, detail="Token expired")

    ls_token.position = position
    ls_token.landmark_text = landmarkText
    ls_token.submitted_at = func.now()
    ls_token.submission_count += 1

    # Update incident location method
    incident_result = await db.execute(select(Incident).where(Incident.id == ls_token.incident_id))
    incident = incident_result.scalar_one_or_none()
    if incident:
        incident.location_method = "location_share"

    await db.commit()

    return {"status": "submitted", "resubmission": ls_token.submission_count > 1}