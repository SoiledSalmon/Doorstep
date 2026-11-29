from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from pydantic import BaseModel, Field
from typing import Optional, List
import uuid
from datetime import datetime, timezone

from app.database import get_registry_db
from app.security import get_current_account, require_reviewer
from app.models import Grievance, GrievanceStatus, Structure, Account, Device
from app.errors import ErrorCode

router = APIRouter(prefix="/grievances", tags=["grievances"])


class GrievanceResponse(BaseModel):
    id: str
    structureId: str
    source: str
    status: str
    weight: float
    position: Optional[dict]
    photoIds: List[str]
    description: Optional[str]
    corroboratedBy: List[str]
    decidedAt: Optional[str]
    createdAt: str


class GrievanceListResponse(BaseModel):
    data: List[GrievanceResponse]
    nextCursor: Optional[str] = None


class GrievanceDecisionRequest(BaseModel):
    decision: str  # confirm, reject


WEIGHTS = {
    "dispatch_outcome": 1.0,
    "corroborated_report": 0.7,
    "mapper_observation": 0.6,
    "imagery_candidate": 0.4,
    "single_report": 0.1,
}

CORROBORATION_THRESHOLD = 1.0


@router.get("", response_model=GrievanceListResponse)
async def list_grievances(
    status: Optional[str] = Query(None, regex="^(received|corroborating|confirmed|rejected)$"),
    structure_id: Optional[str] = Query(None),
    cursor: Optional[str] = Query(None),
    limit: int = Query(50, le=200),
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_reviewer),
):
    """List grievances with filters."""
    query = select(Grievance).order_by(Grievance.weight.desc(), Grievance.created_at.desc())

    if status:
        query = query.where(Grievance.status == GrievanceStatus(status))
    if structure_id:
        query = query.where(Grievance.structure_id == uuid.UUID(structure_id))
    if cursor:
        query = query.where(Grievance.id < uuid.UUID(cursor))

    query = query.limit(limit + 1)
    result = await db.execute(query)
    grievances = result.scalars().all()

    has_more = len(grievances) > limit
    if has_more:
        grievances = grievances[:limit]
        next_cursor = str(grievances[-1].id)
    else:
        next_cursor = None

    return GrievanceListResponse(
        data=[
            GrievanceResponse(
                id=str(g.id),
                structureId=str(g.structure_id),
                source=g.source,
                status=g.status.value,
                weight=g.weight,
                position=g.position,
                photoIds=g.photo_ids or [],
                description=g.description,
                corroboratedBy=g.corroborated_by or [],
                decidedAt=g.decided_at.isoformat() if g.decided_at else None,
                createdAt=g.created_at.isoformat(),
            )
            for g in grievances
        ],
        nextCursor=next_cursor,
    )


@router.post("/{grievance_id}/decide")
async def decide_grievance(
    grievance_id: str,
    request: GrievanceDecisionRequest,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_reviewer),
):
    """Decide on a grievance: confirm or reject."""
    result = await db.execute(select(Grievance).where(Grievance.id == uuid.UUID(grievance_id)))
    grievance = result.scalar_one_or_none()
    if not grievance:
        raise HTTPException(status_code=404, detail="Grievance not found")

    if request.decision == "confirm":
        grievance.status = GrievanceStatus.confirmed
    elif request.decision == "reject":
        grievance.status = GrievanceStatus.rejected
    else:
        raise HTTPException(status_code=422, detail="Invalid decision")

    grievance.decided_at = func.now()
    grievance.decided_by = account.id

    # If confirmed, create P1 task for structure
    if request.decision == "confirm":
        from app.models import Task, TaskPriority
        task = Task(
            structure_id=grievance.structure_id,
            priority=TaskPriority.P1,
            title=f"Verify grievance on {grievance.structure_id}",
            description=grievance.description or "Corroborated grievance confirmed",
            evidence={"grievanceId": str(grievance.id), "type": "grievance_confirmed"},
        )
        db.add(task)

    # Audit
    from app.models import AuditLog
    audit = AuditLog(
        account_id=account.id,
        action=f"grievance.{request.decision}",
        target_type="grievance",
        target_id=grievance.id,
        details={},
    )
    db.add(audit)

    await db.commit()

    return {"status": "decided", "decision": request.decision}


async def create_grievance(
    db: AsyncSession,
    structure_id: uuid.UUID,
    source: str,
    client_id: uuid.UUID,
    source_device_id: Optional[uuid.UUID] = None,
    source_account_id: Optional[uuid.UUID] = None,
    position: Optional[dict] = None,
    photo_ids: Optional[List[str]] = None,
    description: Optional[str] = None,
) -> Grievance:
    """Create a grievance with appropriate weight and corroboration check (GV-03)."""
    # Determine weight based on source
    weight = WEIGHTS.get(source, WEIGHTS["single_report"])

    grievance = Grievance(
        structure_id=structure_id,
        client_id=client_id,
        source=source,
        source_device_id=source_device_id,
        source_account_id=source_account_id,
        weight=weight,
        position=position,
        photo_ids=photo_ids or [],
        description=description,
        corroborated_by=[],
    )
    db.add(grievance)
    await db.flush()

    # Check for corroboration (GV-03)
    if weight < CORROBORATION_THRESHOLD:
        # Look for other grievances on same structure
        other_result = await db.execute(
            select(Grievance).where(
                Grievance.structure_id == structure_id,
                Grievance.id != grievance.id,
                Grievance.status.in_([GrievanceStatus.received, GrievanceStatus.corroborating]),
            )
        )
        others = other_result.scalars().all()

        total_weight = weight + sum(o.weight for o in others)
        if total_weight >= CORROBORATION_THRESHOLD:
            # Move to corroborating
            grievance.status = GrievanceStatus.corroborating
            for o in others:
                o.status = GrievanceStatus.corroborating
                grievance.corroborated_by.append(str(o.id))
                o.corroborated_by.append(str(grievance.id))

    await db.commit()
    return grievance


# Rate limiting helper (GV-01)
async def check_grievance_rate_limit(
    db: AsyncSession,
    device_id: Optional[uuid.UUID] = None,
    account_id: Optional[uuid.UUID] = None,
    ip: Optional[str] = None,
) -> bool:
    """Check if grievance submission is rate limited."""
    # In production, implement rate limiting per device/account/IP
    # For now, allow all
    return True


# Location cross-check (GV-02)
def check_location_cross_check(structure_centroid: dict, report_position: Optional[dict]) -> bool:
    """Check if report location is far from structure."""
    if not report_position:
        return True

    from app.code_module import haversine_distance
    struct_coords = structure_centroid["coordinates"]
    distance = haversine_distance(
        struct_coords[1], struct_coords[0],
        report_position["coordinates"][1], report_position["coordinates"][0],
    )

    # Flag if > 50m (configurable)
    return distance <= 50