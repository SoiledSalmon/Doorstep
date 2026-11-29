from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from pydantic import BaseModel, Field
from typing import Optional, List
import uuid
from datetime import datetime, timezone

from app.database import get_registry_db
from app.models import Incident, ResponderToken, ResponderOutcome, LocationShareToken, Structure, Entrance, Photo, Unit
from app.errors import ErrorCode

router = APIRouter(prefix="/public", tags=["public"])


class ResponderRouteResponse(BaseModel):
    incidentId: str
    code: str
    unit: str
    route: List[List[float]]  # [[lon, lat], ...]
    steps: List[dict]
    entrancePhoto: Optional[str]
    outcomeButtons: List[dict]


class LocationShareSubmitRequest(BaseModel):
    position: dict
    landmarkText: Optional[str] = None


class LocationShareResponse(BaseModel):
    status: str
    message: str


class PublicReportRequest(BaseModel):
    code: str
    position: Optional[dict] = None
    photoId: Optional[str] = None
    description: Optional[str] = None


class PublicReportResponse(BaseModel):
    status: str
    message: str
    grievanceId: Optional[str] = None


@router.get("/responder/{token}", response_model=ResponderRouteResponse)
async def get_responder_route(
    token: str,
    db: AsyncSession = Depends(get_registry_db),
):
    """Responder route page (cached for offline - DS-16)."""
    result = await db.execute(select(ResponderToken).where(ResponderToken.token == token))
    responder_token = result.scalar_one_or_none()
    if not responder_token:
        raise HTTPException(status_code=404, detail="Token not found")

    if responder_token.revoked_at or responder_token.expires_at < func.now():
        raise HTTPException(status_code=410, detail="Token expired or revoked")

    incident_result = await db.execute(select(Incident).where(Incident.id == responder_token.incident_id))
    incident = incident_result.scalar_one_or_none()
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")

    if incident.status in ("closed", "cancelled"):
        raise HTTPException(status_code=410, detail="This dispatch has ended")

    # Get unit and structure
    unit_result = await db.execute(select(Unit).where(Unit.id == incident.unit_id))
    unit = unit_result.scalar_one_or_none()

    code = "UNKNOWN"
    if unit:
        struct_result = await db.execute(select(Structure).where(Structure.id == unit.structure_id))
        structure = struct_result.scalar_one_or_none()
        if structure:
            code = structure.code or "UNKNOWN"

    # Get route from incident (would be computed at assignment)
    # For now, return placeholder
    route = []
    steps = []

    # Get entrance photo
    entrance_photo = None
    if unit and unit.entrance_id:
        entrance_result = await db.execute(select(Entrance).where(Entrance.id == unit.entrance_id))
        entrance = entrance_result.scalar_one_or_none()
        if entrance and entrance.photo_id:
            photo_result = await db.execute(select(Photo).where(Photo.id == entrance.photo_id))
            photo = photo_result.scalar_one_or_none()
            if photo:
                entrance_photo = f"/photos/{photo.id}?thumbnail=true"

    return ResponderRouteResponse(
        incidentId=str(incident.id),
        code=code,
        unit=unit.label if unit else "Unknown",
        route=route,
        steps=steps,
        entrancePhoto=entrance_photo,
        outcomeButtons=[
            {"type": "reached", "label": "Reached"},
            {"type": "couldnt_find", "label": "Couldn't Find"},
        ],
    )


@router.post("/responder/{token}/outcome")
async def submit_responder_outcome(
    token: str,
    outcome: str,
    pressedAt: str,
    position: Optional[dict] = None,
    note: Optional[str] = None,
    photoIds: Optional[List[str]] = None,
    db: AsyncSession = Depends(get_registry_db),
):
    """Responder outcome submission (queued offline with pressedAt - DS-16)."""
    result = await db.execute(select(ResponderToken).where(ResponderToken.token == token))
    responder_token = result.scalar_one_or_none()
    if not responder_token:
        raise HTTPException(status_code=404, detail="Token not found")

    if responder_token.revoked_at or responder_token.expires_at < func.now():
        raise HTTPException(status_code=410, detail="Token expired or revoked")

    incident_result = await db.execute(select(Incident).where(Incident.id == responder_token.incident_id))
    incident = incident_result.scalar_one_or_none()
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")

    if incident.status in ("closed", "cancelled"):
        raise HTTPException(status_code=410, detail="This dispatch has ended")

    # Verify this token is for this device (would need device ID from context)
    # For public endpoint, we trust the token

    try:
        pressed_at = datetime.fromisoformat(pressedAt.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid pressedAt format")

    from app.models import ResponderOutcome as ResponderOutcomeEnum
    outcome_enum = ResponderOutcomeEnum.reached if outcome == "reached" else ResponderOutcomeEnum.couldnt_find

    outcome_record = ResponderOutcome(
        incident_id=incident.id,
        responder_token_id=responder_token.id,
        outcome=outcome_enum,
        pressed_at=pressed_at,
        position=position,
        note=note,
        photo_ids=photoIds or [],
    )
    db.add(outcome_record)

    if outcome_enum == ResponderOutcomeEnum.reached:
        incident.status = "reached"
        incident.reached_at = func.now()
        incident.reached_position = position
        incident.reached_note = note
    else:
        incident.status = "couldnt_find"
        incident.couldnt_find_at = func.now()
        incident.couldnt_find_position = position
        incident.couldnt_find_note = note

        # Create P1 task
        if incident.unit_id:
            from app.models import Task, TaskPriority
            task = Task(
                structure_id=incident.unit_id,
                priority=TaskPriority.P1,
                title="Responder couldn't find location",
                description=note or "Responder reported could not find location",
                evidence={"type": "dispatch_outcome", "outcome": "couldnt_find", "responderPosition": position},
            )
            db.add(task)

    # Timeline
    from app.models import IncidentTimeline
    timeline = IncidentTimeline(
        incident_id=incident.id,
        event_type=f"incident.{outcome}",
        actor_type="responder",
        actor_id=responder_token.responder_device_id,
        details={"pressedAt": pressedAt, "position": position, "note": note},
    )
    db.add(timeline)

    responder_token.revoked_at = func.now()

    await db.commit()

    return {"status": "recorded", "outcome": outcome}


@router.get("/location-share/{token}", response_model=LocationShareResponse)
async def get_location_share_page(
    token: str,
    db: AsyncSession = Depends(get_registry_db),
):
    """Caller location-share page (DS-12, DS-13)."""
    result = await db.execute(select(LocationShareToken).where(LocationShareToken.token == token))
    ls_token = result.scalar_one_or_none()
    if not ls_token:
        raise HTTPException(status_code=404, detail="Token not found")

    if ls_token.expires_at < func.now():
        return LocationShareResponse(status="expired", message="This location share link has expired")

    if ls_token.submitted_at:
        return LocationShareResponse(status="submitted", message="Location already sent")

    return LocationShareResponse(status="valid", message="Share your location with the dispatcher")


@router.post("/location-share/{token}/submit", response_model=LocationShareResponse)
async def submit_location_share_page(
    token: str,
    request: LocationShareSubmitRequest,
    db: AsyncSession = Depends(get_registry_db),
):
    """Submit caller location (DS-12, DS-13)."""
    result = await db.execute(select(LocationShareToken).where(LocationShareToken.token == token))
    ls_token = result.scalar_one_or_none()
    if not ls_token:
        raise HTTPException(status_code=404, detail="Token not found")

    if ls_token.expires_at < func.now():
        raise HTTPException(status_code=410, detail="Token expired")

    ls_token.position = request.position
    ls_token.landmark_text = request.landmarkText
    ls_token.submitted_at = func.now()
    ls_token.submission_count += 1

    # Update incident
    incident_result = await db.execute(select(Incident).where(Incident.id == ls_token.incident_id))
    incident = incident_result.scalar_one_or_none()
    if incident:
        incident.location_method = "location_share"

    await db.commit()

    return LocationShareResponse(status="submitted", message="Location sent to dispatcher")


@router.post("/report", response_model=PublicReportResponse)
async def submit_public_report(
    request: PublicReportRequest,
    db: AsyncSession = Depends(get_registry_db),
):
    """Public report form (GV-04, GV-05)."""
    from app.code_module import normalize_code
    normalized, unit, error = normalize_code(request.code)
    if error:
        return PublicReportResponse(status="error", message=f"Invalid code: {error}")

    # Check retired
    from app.models import RetiredCode
    retired_result = await db.execute(select(RetiredCode).where(RetiredCode.code == normalized))
    retired = retired_result.scalar_one_or_none()
    if retired:
        return PublicReportResponse(
            status="retired",
            message=f"Code {normalized} is retired. Replacement: {retired.replacement_code}",
        )

    # Check active
    struct_result = await db.execute(select(Structure).where(Structure.code == normalized, Structure.status != "retired"))
    structure = struct_result.scalar_one_or_none()
    if not structure:
        # GV-05: Never issued - log for review
        return PublicReportResponse(status="not_found", message="No such code")

    # Create grievance
    from app.grievances import create_grievance
    grievance = await create_grievance(
        db=db,
        structure_id=structure.id,
        source="public",
        client_id=uuid.uuid4(),
        position=request.position,
        photo_ids=[request.photoId] if request.photoId else [],
        description=request.description,
    )

    return PublicReportResponse(
        status="submitted",
        message="Report submitted for review",
        grievanceId=str(grievance.id),
    )


# Import RetiredCode for the report endpoint
from app.models import RetiredCode