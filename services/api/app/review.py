from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, or_, and_, text
from sqlalchemy.orm import selectinload
from sqlalchemy.exc import IntegrityError
from pydantic import BaseModel, Field
from typing import Literal, Optional, List
import uuid
from datetime import datetime, timezone

from app.database import get_registry_db
from app.security import get_current_account, require_reviewer
from app.models import (
    Structure, StructureStatus, DuplicateCandidate, DuplicateDecision,
    Account, AccountRole, AuditLog, Entrance, Unit, Photo, ServiceRecord,
    RetiredCode, ChangeLog, Zone, ResidentBinding,
)
from app.code_module import issue_code, retire_code
from app.live import append_event
from app.registry_data import structure_detail, version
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


def unresolved_duplicates():
    return select(DuplicateCandidate).where(
        or_(DuplicateCandidate.decision.is_(None), DuplicateCandidate.decision == DuplicateDecision.defer),
    )


@router.get("/items")
async def list_review_items(
    zone_id: uuid.UUID | None = Query(None, alias="zoneId"),
    lane: Literal["clear", "duplicate"] | None = None,
    state: Literal["open", "deferred"] = "open",
    cursor: uuid.UUID | None = None,
    limit: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_reviewer),
):
    matching = unresolved_duplicates().where(or_(
        DuplicateCandidate.structure_a_id == Structure.id,
        DuplicateCandidate.structure_b_id == Structure.id,
    ))
    open_duplicate = matching.where(DuplicateCandidate.decision.is_(None)).exists()
    deferred_duplicate = matching.where(DuplicateCandidate.decision == DuplicateDecision.defer).exists()
    query = select(Structure).where(Structure.status == StructureStatus.pending_review).options(
        selectinload(Structure.entrances), selectinload(Structure.units), selectinload(Structure.photos),
    )
    query = query.where(~open_duplicate & deferred_duplicate) if state == "deferred" else query.where(open_duplicate | ~deferred_duplicate)
    if lane == "clear":
        query = query.where(~matching.exists())
    elif lane == "duplicate":
        query = query.where(matching.exists())
    if zone_id:
        query = query.where(Structure.zone_id == zone_id)
    if cursor:
        query = query.where(Structure.id > cursor)
    rows = (await db.scalars(query.order_by(Structure.id).limit(limit + 1))).all()
    items = []
    for structure in rows[:limit]:
        duplicates = (await db.scalars(unresolved_duplicates().where(or_(
            DuplicateCandidate.structure_a_id == structure.id, DuplicateCandidate.structure_b_id == structure.id,
        )))).all()
        items.append({
            "structure": structure_detail(structure), "lane": "duplicate" if duplicates else "clear",
            "state": state, "duplicateCandidateIds": [duplicate.id for duplicate in duplicates],
            "syncedAt": structure.created_at, "capturedByMe": structure.created_by == account.id,
        })
    return {"data": items, "nextCursor": str(rows[limit - 1].id) if len(rows) > limit else None}


class ApprovalItem(BaseModel):
    structureId: uuid.UUID
    version: int


class ApprovalsRequest(BaseModel):
    items: list[ApprovalItem] = Field(min_length=1, max_length=200)


async def approve_one(db, account, item):
    structure = await db.get(Structure, item.structureId, with_for_update=True)
    if structure is None:
        return "NOT_FOUND", None
    if structure.created_by == account.id:
        return "CANNOT_APPROVE_OWN_CAPTURE", None
    if structure.status != StructureStatus.pending_review or item.version != version(structure):
        return "VERSION_CONFLICT", None
    conflicting = await db.scalar(unresolved_duplicates().where(or_(
        DuplicateCandidate.structure_a_id == structure.id, DuplicateCandidate.structure_b_id == structure.id,
    )).limit(1))
    if conflicting:
        return "DUPLICATE_UNDECIDED", None

    zone = await db.get(Zone, structure.zone_id)
    structure.code = await issue_code(db, zone.code_prefix, structure.id)
    structure.status = StructureStatus.confirmed
    structure.last_verified = func.now()
    structure.verification_method = "reviewer_desk"
    structure.updated_at = func.clock_timestamp()
    cursor = (await db.scalar(select(func.max(ChangeLog.cursor))) or 0) + 1
    db.add(ChangeLog(cursor=cursor, zone_id=structure.zone_id, table_name="structures",
                     record_id=structure.id, operation="UPDATE", changed_by=account.id))
    db.add(AuditLog(account_id=account.id, action="structure.approve", target_type="structure",
                    target_id=structure.id, details={"code": structure.code}))
    await append_event(db, "review.item_decided", {"structureId": str(structure.id), "status": "confirmed"})
    return None, structure.code


async def safe_approval(db, account, item):
    try:
        async with db.begin_nested():
            return await approve_one(db, account, item)
    except (IntegrityError, RuntimeError):
        return "INTERNAL_ERROR", None


APPROVAL_ERRORS = {
    "INTERNAL_ERROR": "This capture could not be approved. Retry shortly.",
    "NOT_FOUND": "This capture is no longer available.",
    "CANNOT_APPROVE_OWN_CAPTURE": "Ask another reviewer to approve this capture.",
    "VERSION_CONFLICT": "Reload the capture and review its current version.",
    "DUPLICATE_UNDECIDED": "Resolve the duplicate before issuing a code.",
}


@router.post("/approvals")
async def approve_structures(
    request: ApprovalsRequest,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_reviewer),
):
    # Match mapper push lock order and serialize cursor allocation.
    await db.execute(text("LOCK TABLE change_log IN SHARE ROW EXCLUSIVE MODE"))
    results = []
    for item in request.items:
        error, code = await safe_approval(db, account, item)
        result = {"structureId": item.structureId, "status": "failed" if error else "issued"}
        if error:
            result["error"] = {"error": {"code": error, "message": APPROVAL_ERRORS[error], "requestId": str(uuid.uuid4())}}
        else:
            result["code"] = code
        results.append(result)
    await db.commit()
    return {"results": results}


@router.post("/approve", response_model=ApproveResponse, include_in_schema=False)
async def bulk_approve(
    request: ApproveRequest,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_reviewer),
):
    await db.execute(text("LOCK TABLE change_log IN SHARE ROW EXCLUSIVE MODE"))
    results = []
    for raw_id in request.itemIds:
        try:
            structure = await db.get(Structure, uuid.UUID(raw_id))
        except ValueError:
            structure = None
        error, code = ("NOT_FOUND", None) if structure is None else await safe_approval(
            db, account, ApprovalItem(structureId=structure.id, version=version(structure))
        )
        results.append({"itemId": raw_id, "status": "failed", "error": error} if error else
                       {"itemId": raw_id, "status": "approved", "code": code})
    await db.commit()
    return ApproveResponse(results=results)


class DecideCandidate(BaseModel):
    decision: DuplicateDecision
    version: int
    survivorId: uuid.UUID | None = None
    note: str | None = Field(None, max_length=500)


def decision_version(candidate):
    return int((candidate.decided_at or candidate.created_at).timestamp() * 1_000_000)


async def candidate_detail(db, candidate):
    views = []
    for structure_id in (candidate.structure_a_id, candidate.structure_b_id):
        structure = await db.get(Structure, structure_id, populate_existing=True, options=[
            selectinload(Structure.units), selectinload(Structure.entrances), selectinload(Structure.photos),
        ])
        views.append(structure_detail(structure))
    return {
        "id": candidate.id, "structureA": views[0], "structureB": views[1],
        "signals": candidate.signals, "decision": candidate.decision, "version": decision_version(candidate),
        "decidedAt": candidate.decided_at, "decidedBy": (
            {"id": candidate.decided_by, "kind": "account"} if candidate.decided_by else None
        ),
    }


@router.get("/duplicates/{candidate_id}")
async def get_duplicate(
    candidate_id: uuid.UUID,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_reviewer),
):
    candidate = await db.get(DuplicateCandidate, candidate_id)
    if not candidate:
        raise HTTPException(status_code=404)
    return await candidate_detail(db, candidate)


@router.post("/duplicates/{candidate_id}/decision")
async def apply_duplicate_decision(
    candidate_id: uuid.UUID,
    request: DecideCandidate,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_reviewer),
):
    await db.execute(text("LOCK TABLE change_log IN SHARE ROW EXCLUSIVE MODE"))
    candidate = await db.get(DuplicateCandidate, candidate_id, with_for_update=True, populate_existing=True)
    if candidate is None:
        raise HTTPException(status_code=404)
    if candidate.decision not in (None, DuplicateDecision.defer) or decision_version(candidate) != request.version:
        return error_response("ALREADY_DECIDED", status_code=409)

    result = {}
    if request.decision == DuplicateDecision.merge:
        pair = (candidate.structure_a_id, candidate.structure_b_id)
        if request.survivorId not in pair:
            return error_response("VALIDATION_ERROR", "Choose one of the two captures to keep.", status_code=422)
        survivor = await db.get(Structure, request.survivorId, with_for_update=True)
        loser = await db.get(Structure, next(item for item in pair if item != request.survivorId), with_for_update=True)
        if survivor.zone_id != loser.zone_id or any(row.status == StructureStatus.retired for row in (survivor, loser)):
            return error_response("VERSION_CONFLICT", status_code=409)

        entrances = list((await db.scalars(select(Entrance.id).where(Entrance.structure_id == loser.id))).all())
        units = list((await db.scalars(select(Unit.id).where(Unit.structure_id == loser.id))).all())
        photos = list((await db.scalars(select(Photo.id).where(Photo.structure_id == loser.id))).all())
        bindings = list((await db.scalars(select(ResidentBinding.id).where(ResidentBinding.unit_id.in_(units)))).all())
        try:
            await merge_structures(db, loser, survivor, account)
        except ValueError:
            return error_response("CONFLICT", "The merged building would exceed the unit number limit.", status_code=409)

        if loser.code:
            retired = await retire_code(db, loser.code, "merged", survivor.code, loser.id)
            result["retiredCode"] = {
                "code": retired.code, "reason": retired.reason, "replacementCode": retired.replacement_code,
                "retiredAt": retired.retired_at,
            }
        loser.code = None
        loser.status = StructureStatus.retired
        loser.merged_into = survivor.id
        survivor.updated_at = func.clock_timestamp()

        cursor = await db.scalar(select(func.max(ChangeLog.cursor))) or 0
        changes = [("structures", survivor.id, "UPDATE"), ("structures", loser.id, "DELETE")]
        changes.extend(("entrances", entry_id, "UPDATE") for entry_id in entrances)
        changes.extend(("units", unit_id, "UPDATE") for unit_id in units)
        changes.extend(("photos", photo_id, "UPDATE") for photo_id in photos)
        for table, entity_id, action in changes:
            cursor += 1
            db.add(ChangeLog(cursor=cursor, zone_id=survivor.zone_id, table_name=table,
                             record_id=entity_id, operation=action, changed_by=account.id))
        result.update(survivorId=survivor.id, movedUnitIds=units,
                      movedEntranceIds=entrances, movedBindingIds=bindings)

    candidate.decision = request.decision
    candidate.decided_by = account.id
    candidate.decided_at = func.clock_timestamp()
    db.add(AuditLog(account_id=account.id, action=f"duplicate.{request.decision.value}",
                    target_type="duplicate_candidate", target_id=candidate.id,
                    details={"survivorId": str(request.survivorId)} if request.survivorId else {}))
    await append_event(db, "review.item_decided", {"structureId": str(candidate.structure_a_id)})
    await db.commit()
    await db.refresh(candidate)
    return {"candidate": await candidate_detail(db, candidate), **result}


@router.post("/decide", include_in_schema=False)
async def decide_duplicate(
    request: DuplicateDecisionRequest,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_reviewer),
):
    candidate_id = uuid.UUID(request.itemId)
    candidate = await db.get(DuplicateCandidate, candidate_id)
    if candidate is None:
        raise HTTPException(status_code=404)
    response = await apply_duplicate_decision(candidate_id, DecideCandidate(
        decision=request.decision, survivorId=request.survivorId, version=decision_version(candidate)
    ), db, account)
    if isinstance(response, dict):
        return {"status": "decided", "decision": request.decision}
    return response


async def merge_structures(db: AsyncSession, loser: Structure, survivor: Structure, account: Account):
    """Move all children from loser to survivor."""
    existing_entrances = (await db.scalars(select(Entrance).where(Entrance.structure_id == survivor.id))).all()
    has_primary = any(entry.is_primary for entry in existing_entrances)
    moving_entrances = (await db.scalars(
        select(Entrance).where(Entrance.structure_id == loser.id).order_by(Entrance.id)
    )).all()
    for entrance in moving_entrances:
        entrance.structure_id = survivor.id
        if entrance.is_primary:
            entrance.is_primary = not has_primary
            has_primary = True

    existing_numbers = set((await db.scalars(select(Unit.number).where(Unit.structure_id == survivor.id))).all())
    moving_units = (await db.scalars(select(Unit).where(Unit.structure_id == loser.id).order_by(Unit.number))).all()
    if len(existing_numbers) + len(moving_units) > 999:
        raise ValueError("No unit numbers available")
    # Keep non-conflicting numbers before allocating replacement numbers.
    taken = existing_numbers | {unit.number for unit in moving_units}
    available = (number for number in range(1, 1000) if number not in taken)
    for unit in moving_units:
        unit.structure_id = survivor.id
        if unit.number in existing_numbers:
            unit.number = next(available)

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