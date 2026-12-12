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


class PublicReportRequest(BaseModel):
    code: str
    position: Optional[dict] = None
    photoId: Optional[str] = None
    description: Optional[str] = None


class PublicReportResponse(BaseModel):
    status: str
    message: str
    grievanceId: Optional[str] = None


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