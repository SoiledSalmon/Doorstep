"""Version-aware structure edits, their history, and reviewer decisions."""
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from shapely.errors import GEOSException
from shapely.geometry import shape
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_registry_db
from app.errors import error_response
from app.live import append_event
from app.models import Account, AccountRole, AuditLog, ChangeLog, Structure, StructureFieldEdit, StructureStatus, Zone
from app.registry_data import structure_data, version
from app.security import require_ops, require_reviewer

router = APIRouter(tags=["review", "registry"])
FIELDS = {"material": "material", "floors": "floors", "colour": "colour", "landmarkName": "landmark_name",
          "footprint": "footprint", "centroid": "centroid"}
REVIEWERS = (AccountRole.admin,)
Intent = Annotated[UUID, Header(alias="Idempotency-Key")]


async def lock_cursor(db):
    await db.execute(text("LOCK TABLE change_log IN SHARE ROW EXCLUSIVE MODE"))


async def log_entities(db, zone_id, actor_id, changes):
    await db.flush()
    cursor = await db.scalar(select(func.max(ChangeLog.cursor))) or 0
    for table, key, operation in changes:
        cursor += 1
        db.add(ChangeLog(cursor=cursor, zone_id=zone_id, table_name=table, record_id=key,
                         operation=operation, changed_by=actor_id))


async def shape_is_covered(db, structure, value, field):
    zone = await db.get(Zone, structure.zone_id)
    try:
        geo = shape(value)
        kind = "Polygon" if field == "footprint" else "Point"
        return geo.geom_type == kind and geo.is_valid and not geo.is_empty and shape(zone.boundary).covers(geo)
    except (GEOSException, ValueError, AttributeError, TypeError, KeyError):
        return False


def event(target, original, field, value, previous, actor, captured, now, outcome, *, edit_version=None, kind=None):
    return StructureFieldEdit(structure_id=target.id, original_id=original.id, field=field, value=value,
                              previous=previous, actor=actor, captured_at=captured, received_at=now,
                              edit_version=edit_version, outcome=outcome, review_kind=kind)


async def apply_mapper_edit(db, device, payload):
    original_id = UUID(payload.get("structureId") or payload["id"])
    original = await db.get(Structure, original_id, with_for_update=True)
    if not original:
        return {"error": "NOT_FOUND"}
    structured = payload.get("fields", payload)
    changes = {field: structured[field] for field in FIELDS if field in structured}
    if "footprint" in payload:
        changes["footprint"] = payload["footprint"]
    if not changes:
        return {"error": "VALIDATION_ERROR"}
    changes = {field: "" if value is None and field == "colour" else 0 if value is None and field == "floors" else value
               for field, value in changes.items()}
    target = original
    seen = {original.id}
    while target.merged_into and target.merged_into not in seen:
        next_target = await db.get(Structure, target.merged_into, with_for_update=True)
        if not next_target or next_target.zone_id != original.zone_id:
            return {"error": "NOT_FOUND"}
        target = next_target
        seen.add(target.id)
    for field in ("footprint", "centroid"):
        if field in changes and not await shape_is_covered(db, target, changes[field], field):
            return {"error": "OUTSIDE_ZONE"}
    now = datetime.now(timezone.utc)
    actor = {"id": str(device.account_id or device.id), "kind": "account" if device.account_id else "device"}
    captured = datetime.fromisoformat(payload["recordedAt"]) if payload.get("recordedAt") else None
    if original.merged_into or target.status == StructureStatus.retired:
        kind = "edit_on_merged" if original.merged_into else "edit_on_retired"
        for field, new in changes.items():
            db.add(event(target, original, field, new, getattr(target, FIELDS[field]), actor, captured, now,
                         "sent_for_review", kind=kind))
        await append_event(db, "edit_review.added", {"structureId": str(target.id)}, REVIEWERS)
        return {"status": "sent_for_review", "id": str(target.id)}

    base = payload.get("baseVersion")
    if base is not None and base > version(target):
        return {"error": "VERSION_CONFLICT"}
    applied = False
    review = False
    for field, new in changes.items():
        attr = FIELDS[field]
        previous = getattr(target, attr)
        if new == previous:
            continue
        prior = await db.scalar(select(StructureFieldEdit).where(
            StructureFieldEdit.structure_id == target.id, StructureFieldEdit.field == field,
            StructureFieldEdit.edit_version.is_not(None),
        ).order_by(StructureFieldEdit.edit_version.desc()).limit(1)) if base is not None else None
        if prior and prior.edit_version > base:
            db.add(event(target, original, field, previous, new, prior.actor, prior.captured_at, now,
                         "lost_conflict", kind="field_conflict"))
            target.needs_verification = True
            review = True
        setattr(target, attr, new)
        db.add(event(target, original, field, new, previous, actor, captured, now, "applied",
                     edit_version=int(now.timestamp() * 1_000_000)))
        applied = True
    if applied:
        target.updated_at = now
    if review:
        await append_event(db, "edit_review.added", {"structureId": str(target.id)}, REVIEWERS)
    await db.flush()
    return {"id": str(target.id)}


def review_data(row):
    return {"id": row.id, "kind": row.review_kind, "structureId": row.structure_id, "originalTargetId": row.original_id,
            "field": row.field, "proposedValue": row.value, "currentValue": row.previous,
            "state": "resolved" if row.decision else "open", "decision": row.decision,
            "submittedBy": row.actor, "submittedAt": row.received_at}


async def page_rows(db, query, cursor, limit):
    if cursor:
        anchor = await db.get(StructureFieldEdit, cursor)
        if not anchor:
            return None
        query = query.where((StructureFieldEdit.received_at < anchor.received_at) |
                            ((StructureFieldEdit.received_at == anchor.received_at) & (StructureFieldEdit.id < anchor.id)))
    return (await db.scalars(query.order_by(StructureFieldEdit.received_at.desc(), StructureFieldEdit.id.desc())
                             .limit(limit + 1))).all()


@router.get("/structures/{structure_id}/history")
async def history(structure_id: UUID, cursor: UUID | None = None, limit: int = Query(50, ge=1, le=200),
                  db: AsyncSession = Depends(get_registry_db), actor: Account = Depends(require_reviewer)):
    if not await db.get(Structure, structure_id):
        raise HTTPException(404)
    rows = await page_rows(db, select(StructureFieldEdit).where(StructureFieldEdit.structure_id == structure_id), cursor, limit)
    if rows is None:
        return error_response("CURSOR_INVALID", status_code=422)
    return {"data": [{"field": row.field, "value": row.value, "previousValue": row.previous, "by": row.actor,
                      "at": row.received_at, "capturedAt": row.captured_at, "outcome": row.outcome} for row in rows[:limit]],
            "nextCursor": str(rows[limit - 1].id) if len(rows) > limit else None}


@router.get("/review/edits")
async def list_edits(state: Literal["open", "resolved"] = "open", cursor: UUID | None = None,
                     limit: int = Query(50, ge=1, le=200), db: AsyncSession = Depends(get_registry_db),
                     actor: Account = Depends(require_reviewer)):
    condition = StructureFieldEdit.decision.is_(None) if state == "open" else StructureFieldEdit.decision.is_not(None)
    rows = await page_rows(db, select(StructureFieldEdit).where(StructureFieldEdit.review_kind.is_not(None), condition),
                           cursor, limit)
    if rows is None:
        return error_response("CURSOR_INVALID", status_code=422)
    return {"data": [review_data(row) for row in rows[:limit]],
            "nextCursor": str(rows[limit - 1].id) if len(rows) > limit else None}


class Decision(BaseModel):
    decision: Literal["apply", "keep_current", "dismiss"]
    note: str | None = Field(None, max_length=500)


@router.post("/review/edits/{edit_id}/decision")
async def decide(edit_id: UUID, body: Decision, intent: Intent, db: AsyncSession = Depends(get_registry_db),
                 actor: Account = Depends(require_reviewer)):
    await lock_cursor(db)
    row = await db.get(StructureFieldEdit, edit_id, with_for_update=True)
    if not row or not row.review_kind:
        raise HTTPException(404)
    if row.decision:
        return review_data(row) if row.decision == body.decision else error_response("ALREADY_DECIDED", status_code=409)
    if body.decision == "apply":
        structure = await db.get(Structure, row.structure_id, with_for_update=True)
        if structure.status == StructureStatus.retired or structure.merged_into:
            return error_response("STRUCTURE_RETIRED", status_code=409)
        attr = FIELDS[row.field]
        if getattr(structure, attr) != row.previous:
            return error_response("VERSION_CONFLICT", status_code=409)
        if row.field in {"footprint", "centroid"} and not await shape_is_covered(db, structure, row.value, row.field):
            return error_response("OUTSIDE_ZONE", status_code=422)
        now = datetime.now(timezone.utc)
        setattr(structure, attr, row.value)
        structure.updated_at = now
        db.add(event(structure, structure, row.field, row.value, row.previous,
                     {"id": str(actor.id), "kind": "account"}, None, now, "applied", edit_version=version(structure)))
        await log_entities(db, structure.zone_id, actor.id, [("structures", structure.id, "UPDATE")])
    row.decision = body.decision
    db.add(AuditLog(account_id=actor.id, action="structure.edit_review." + body.decision, target_type="structure",
                    target_id=row.structure_id, details={"editId": str(row.id), "noteSupplied": body.note is not None}))
    await append_event(db, "review.item_decided", {"structureId": str(row.structure_id)}, REVIEWERS)
    result = jsonable_encoder(review_data(row))
    await db.commit()
    return result


class AdminEdit(BaseModel):
    """Direct correction by operations staff — no mapper round-trip."""
    landmarkName: str | None = Field(None, max_length=120)
    material: str | None = Field(None, max_length=40)
    floors: int | None = Field(None, ge=0, le=200)
    colour: str | None = Field(None, max_length=40)
    centroid: dict | None = None
    footprint: dict | None = None


@router.patch("/structures/{structure_id}")
async def admin_edit(structure_id: UUID, body: AdminEdit, intent: Intent,
                     db: AsyncSession = Depends(get_registry_db), actor: Account = Depends(require_ops)):
    """Apply a field correction immediately, keeping the same history the mapper flow writes."""
    await lock_cursor(db)
    structure = await db.get(Structure, structure_id, with_for_update=True)
    if not structure:
        raise HTTPException(404)
    if structure.status == StructureStatus.retired or structure.merged_into:
        return error_response("STRUCTURE_RETIRED", status_code=409)
    changes = {field: value for field, value in body.model_dump().items() if value is not None}
    if not changes:
        return error_response("VALIDATION_ERROR", status_code=422)
    for field in ("footprint", "centroid"):
        if field in changes and not await shape_is_covered(db, structure, changes[field], field):
            return error_response("OUTSIDE_ZONE", status_code=422)

    now = datetime.now(timezone.utc)
    next_version = int(now.timestamp() * 1_000_000)
    applied = []
    for field, new in changes.items():
        attr = FIELDS[field]
        previous = getattr(structure, attr)
        if new == previous:
            continue
        setattr(structure, attr, new)
        db.add(event(structure, structure, field, new, previous,
                     {"id": str(actor.id), "kind": "account"}, None, now, "applied",
                     edit_version=next_version, kind="admin_edit"))
        applied.append(field)
    if not applied:
        return jsonable_encoder({"structure": structure_data(structure)})

    structure.updated_at = now
    structure.needs_verification = False
    await log_entities(db, structure.zone_id, actor.id, [("structures", structure.id, "UPDATE")])
    db.add(AuditLog(account_id=actor.id, action="structure.admin_edit", target_type="structure",
                    target_id=structure.id, details={"fields": applied}))
    await append_event(db, "registry.structure_updated", {"structureId": str(structure.id)},
                       (AccountRole.admin, AccountRole.dispatcher))
    await db.commit()
    return jsonable_encoder({"structure": structure_data(structure)})