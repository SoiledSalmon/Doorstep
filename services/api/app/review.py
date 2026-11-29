from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, or_, and_
from pydantic import BaseModel, Field
from typing import Optional, List
import uuid
from datetime import datetime, timezone

from app.database import get_registry_db
from app.security import get_current_account, require_reviewer
from app.models import (
    Structure, StructureStatus, DuplicateCandidate, DuplicateDecision,
    Account, AccountRole, AuditLog, Entrance, Unit, Photo, ServiceRecord,
    RetiredCode,
)
from app.code_module import retire_code
from app.errors import ErrorCode, error_response

router = APIRouter(prefix="/review", tags=["review"])


class ReviewItemResponse(BaseModel):
    id: str
    structureA: dict
    structureB: Optional[dict] = None
    lane: str  # "clear" or "duplicate"
    signals: List[dict]
    capturedByMe: bool
    createdAt: str


class ReviewListResponse(BaseModel):
    data: List[ReviewItemResponse]
    nextCursor: Optional[str] = None


class ApproveRequest(BaseModel):
    itemIds: List[str]


class ApproveResponse(BaseModel):
    results: List[dict]  # {itemId, status, code?, error?}


class DuplicateDecisionRequest(BaseModel):
    itemId: str
    decision: str  # merge, distinct, defer
    survivorId: Optional[str] = None  # Required for merge


class EditReviewRequest(BaseModel):
    editId: str
    decision: str  # apply, discard


@router.get("/items", response_model=ReviewListResponse)
async def list_review_items(
    lane: Optional[str] = Query(None, regex="^(clear|duplicate)$"),
    cursor: Optional[str] = Query(None),
    limit: int = Query(50, le=200),
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_reviewer),
):
    """Get review items (clear lane + duplicate lane)."""
    query = select(Structure).where(
        Structure.status == StructureStatus.pending_review,
    ).order_by(Structure.created_at.desc())

    if cursor:
        query = query.where(Structure.id < uuid.UUID(cursor))

    query = query.limit(limit + 1)
    result = await db.execute(query)
    structures = result.scalars().all()

    has_more = len(structures) > limit
    if has_more:
        structures = structures[:limit]
        next_cursor = str(structures[-1].id)
    else:
        next_cursor = None

    items = []
    for s in structures:
        # Check if this structure has a duplicate candidate
        dup_result = await db.execute(
            select(DuplicateCandidate).where(
                (DuplicateCandidate.structure_a_id == s.id) |
                (DuplicateCandidate.structure_b_id == s.id)
            )
        )
        duplicate = dup_result.scalar_one_or_none()

        if duplicate and duplicate.decision is None:
            # Duplicate lane
            other_id = duplicate.structure_b_id if duplicate.structure_a_id == s.id else duplicate.structure_a_id
            other_result = await db.execute(select(Structure).where(Structure.id == other_id))
            other = other_result.scalar_one_or_none()

            items.append(ReviewItemResponse(
                id=str(duplicate.id),
                structureA={
                    "id": str(s.id),
                    "footprint": s.footprint,
                    "centroid": s.centroid,
                    "material": s.material,
                    "floors": s.floors,
                    "colour": s.colour,
                    "landmarkName": s.landmark_name,
                    "createdBy": str(s.created_by) if s.created_by else None,
                },
                structureB={
                    "id": str(other.id),
                    "footprint": other.footprint,
                    "centroid": other.centroid,
                    "material": other.material,
                    "floors": other.floors,
                    "colour": other.colour,
                    "landmarkName": other.landmark_name,
                    "createdBy": str(other.created_by) if other.created_by else None,
                } if other else None,
                lane="duplicate",
                signals=duplicate.signals,
                capturedByMe=s.created_by == account.id,
                createdAt=s.created_at.isoformat(),
            ))
        else:
            # Clear lane
            items.append(ReviewItemResponse(
                id=str(s.id),
                structureA={
                    "id": str(s.id),
                    "footprint": s.footprint,
                    "centroid": s.centroid,
                    "material": s.material,
                    "floors": s.floors,
                    "colour": s.colour,
                    "landmarkName": s.landmark_name,
                    "createdBy": str(s.created_by) if s.created_by else None,
                },
                lane="clear",
                signals=[],
                capturedByMe=s.created_by == account.id,
                createdAt=s.created_at.isoformat(),
            ))

    return ReviewListResponse(data=items, nextCursor=next_cursor)


@router.post("/approve", response_model=ApproveResponse)
async def bulk_approve(
    request: ApproveRequest,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_reviewer),
):
    """Bulk approve clear lane items (duplicate lane items need individual decisions)."""
    results = []

    for item_id_str in request.itemIds:
        try:
            item_id = uuid.UUID(item_id_str)

            # Check if it's a structure (clear lane) or duplicate candidate
            struct_result = await db.execute(select(Structure).where(Structure.id == item_id))
            structure = struct_result.scalar_one_or_none()

            if structure:
                # Clear lane item - check not own capture (AC-03)
                if structure.created_by == account.id:
                    results.append({"itemId": item_id_str, "status": "failed", "error": "CANNOT_APPROVE_OWN_CAPTURE"})
                    continue

                # Issue code
                from app.code_module import issue_code
                code = await issue_code(db, "RV", structure.id)
                structure.code = code
                structure.status = StructureStatus.confirmed
                structure.last_verified = func.now()
                structure.verification_method = "reviewer_approval"

                # Audit
                audit = AuditLog(
                    account_id=account.id,
                    action="structure.approve",
                    target_type="structure",
                    target_id=structure.id,
                    details={"code": code, "lane": "clear"},
                )
                db.add(audit)

                results.append({"itemId": item_id_str, "status": "approved", "code": code})
            else:
                # Check if it's a duplicate candidate
                dup_result = await db.execute(select(DuplicateCandidate).where(DuplicateCandidate.id == item_id))
                duplicate = dup_result.scalar_one_or_none()
                if duplicate:
                    results.append({"itemId": item_id_str, "status": "failed", "error": "DUPLICATE_REQUIRES_INDIVIDUAL_DECISION"})
                else:
                    results.append({"itemId": item_id_str, "status": "failed", "error": "NOT_FOUND"})

        except Exception as e:
            results.append({"itemId": item_id_str, "status": "failed", "error": str(e)})

    await db.commit()
    return ApproveResponse(results=results)


@router.post("/decide")
async def decide_duplicate(
    request: DuplicateDecisionRequest,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_reviewer),
):
    """Decide on a duplicate candidate: merge, distinct, or defer."""
    dup_id = uuid.UUID(request.itemId)

    result = await db.execute(select(DuplicateCandidate).where(DuplicateCandidate.id == dup_id))
    duplicate = result.scalar_one_or_none()

    if not duplicate:
        raise HTTPException(status_code=404, detail="Duplicate candidate not found")

    if duplicate.decision is not None:
        return {"status": "already_decided", "decision": duplicate.decision.value}

    if request.decision == "merge":
        if not request.survivorId:
            raise HTTPException(status_code=422, detail="survivorId required for merge")

        survivor_id = uuid.UUID(request.survivorId)
        loser_id = duplicate.structure_b_id if duplicate.structure_a_id == survivor_id else duplicate.structure_a_id

        if survivor_id not in (duplicate.structure_a_id, duplicate.structure_b_id):
            raise HTTPException(status_code=422, detail="survivorId must be one of the duplicate pair")

        # Get structures
        survivor_result = await db.execute(select(Structure).where(Structure.id == survivor_id))
        survivor = survivor_result.scalar_one_or_none()
        loser_result = await db.execute(select(Structure).where(Structure.id == loser_id))
        loser = loser_result.scalar_one_or_none()

        if not survivor or not loser:
            raise HTTPException(status_code=404, detail="Structure not found")

        # Merge: move all children to survivor
        await merge_structures(db, loser, survivor, account)

        duplicate.decision = DuplicateDecision.merge
        duplicate.decided_by = account.id
        duplicate.decided_at = func.now()

        # Retire loser's code if it had one
        if loser.code:
            await retire_code(db, loser.code, "merged", survivor.code, loser.id)
            loser.code = None

        loser.status = StructureStatus.retired
        loser.merged_into = survivor.id
        survivor.updated_at = func.now()

        audit = AuditLog(
            account_id=account.id,
            action="duplicate.merge",
            target_type="duplicate_candidate",
            target_id=duplicate.id,
            details={"survivorId": str(survivor_id), "loserId": str(loser_id)},
        )
        db.add(audit)

    elif request.decision == "distinct":
        duplicate.decision = DuplicateDecision.distinct
        duplicate.decided_by = account.id
        duplicate.decided_at = func.now()

        audit = AuditLog(
            account_id=account.id,
            action="duplicate.distinct",
            target_type="duplicate_candidate",
            target_id=duplicate.id,
            details={},
        )
        db.add(audit)

    elif request.decision == "defer":
        duplicate.decision = DuplicateDecision.defer
        duplicate.decided_by = account.id
        duplicate.decided_at = func.now()

        audit = AuditLog(
            account_id=account.id,
            action="duplicate.defer",
            target_type="duplicate_candidate",
            target_id=duplicate.id,
            details={},
        )
        db.add(audit)

    else:
        raise HTTPException(status_code=422, detail="Invalid decision")

    await db.commit()
    return {"status": "decided", "decision": request.decision}


async def merge_structures(db: AsyncSession, loser: Structure, survivor: Structure, account: Account):
    """Move all children from loser to survivor."""
    # Move entrances
    entrance_result = await db.execute(select(Entrance).where(Entrance.structure_id == loser.id))
    for entrance in entrance_result.scalars().all():
        entrance.structure_id = survivor.id

    # Move units
    unit_result = await db.execute(select(Unit).where(Unit.structure_id == loser.id))
    for unit in unit_result.scalars().all():
        unit.structure_id = survivor.id

    # Move photos
    photo_result = await db.execute(select(Photo).where(Photo.structure_id == loser.id))
    for photo in photo_result.scalars().all():
        photo.structure_id = survivor.id

    # Move service records
    svc_result = await db.execute(select(ServiceRecord).where(ServiceRecord.structure_id == loser.id))
    for svc in svc_result.scalars().all():
        svc.structure_id = survivor.id

    # Move traces
    from app.models import Trace
    trace_result = await db.execute(select(Trace).where(Trace.structure_id == loser.id))
    for trace in trace_result.scalars().all():
        trace.structure_id = survivor.id

    # Move resident bindings
    from app.models import ResidentBinding
    binding_result = await db.execute(select(ResidentBinding).join(Unit).where(Unit.structure_id == loser.id))
    for binding in binding_result.scalars().all():
        # Binding's unit is already moved, so binding follows automatically
        pass

    # Move claim codes
    from app.models import ClaimCode
    claim_result = await db.execute(select(ClaimCode).join(Unit).where(Unit.structure_id == loser.id))
    for claim in claim_result.scalars().all():
        pass  # Unit already moved


@router.post("/edits")
async def decide_edit(
    request: EditReviewRequest,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_reviewer),
):
    """Decide on an edit review (B3.7)."""
    # This would handle edits to already-confirmed structures
    # For now, return placeholder
    return {"status": "not_implemented"}


@router.get("/codes/{code}/card")
async def get_code_card(
    code: str,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_reviewer),
):
    """Get code card for printing (B3.8)."""
    from app.code_module import normalize_code, spoken_form, code_card_data

    normalized, unit, error = normalize_code(code)
    if error:
        raise HTTPException(status_code=422, detail=error)

    # Check retired
    result = await db.execute(select(RetiredCode).where(RetiredCode.code == normalized))
    retired = result.scalar_one_or_none()
    if retired:
        return {
                "code": normalized,
                "status": "retired",
                "reason": retired.reason,
                "replacementCode": retired.replacement_code,
                "spoken": spoken_form(normalized, None),
            }

    # Check active
    result = await db.execute(select(Structure).where(Structure.code == normalized))
    structure = result.scalar_one_or_none()
    if not structure:
        raise HTTPException(status_code=404, detail="Code not found")

    return {
        "code": normalized,
        "status": "valid",
        "structure": {
            "id": str(structure.id),
            "footprint": structure.footprint,
            "landmarkName": structure.landmark_name,
        },
        "spoken": spoken_form(normalized, None),
        "qrData": f"doorstep://code/{normalized}",
    }