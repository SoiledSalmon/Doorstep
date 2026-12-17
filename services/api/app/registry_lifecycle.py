"""Reviewer retirement and scoped unit code cards."""
from datetime import datetime, timezone
from typing import Literal
from urllib.parse import urlencode
from uuid import UUID, uuid5

from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.code_module import spoken_form
from app.database import get_registry_db
from app.errors import error_response
from app.live import append_event
from app.models import (Account, AccountRole, AuditLog, Incident, IncidentStatus, ResidentBinding, RetiredCode,
                        Structure, StructureStatus, Task, TaskStatus, Unit)
from app.registry_data import retired_code_data, structure_data, unit_data
from app.registry_edits import Intent, lock_cursor, log_entities
from app.registry_query import can_view
from app.security import require_reviewer, require_ops, require_role, require_staff

router = APIRouter(tags=["registry"])
code_card_reader = require_role(AccountRole.admin, AccountRole.mapper)


class Retirement(BaseModel):
    reason: Literal["demolished", "departed", "other"]
    note: str | None = Field(None, max_length=500)


@router.post("/structures/{structure_id}/retirement")
async def retire(structure_id: UUID, body: Retirement, intent: Intent, db: AsyncSession = Depends(get_registry_db),
                 actor: Account = Depends(require_ops)):
    await lock_cursor(db)
    structure = await db.get(Structure, structure_id, with_for_update=True)
    if not structure:
        raise HTTPException(404)
    key = uuid5(actor.id, f"retire:{structure_id}:{intent}")
    receipt = await db.get(AuditLog, key)
    if receipt:
        if receipt.details["reason"] != body.reason:
            return error_response("IDEMPOTENCY_KEY_REUSED", status_code=422)
        return receipt.details["result"]
    if structure.status == StructureStatus.retired or structure.merged_into:
        return error_response("STRUCTURE_RETIRED", status_code=409)

    now = datetime.now(timezone.utc)
    structure.status = StructureStatus.retired
    structure.updated_at = now
    retired_code = None
    changes = [("structures", structure.id, "DELETE")]
    if structure.code:
        retired_code = RetiredCode(structure_id=structure.id, code=structure.code, reason=body.reason, retired_at=now)
        db.add(retired_code)
        await db.flush()
        changes.append(("retired_codes", retired_code.id, "INSERT"))

    units = (await db.scalars(select(Unit).where(Unit.structure_id == structure.id).order_by(Unit.id))).all()
    unit_ids = [unit.id for unit in units]
    for unit in units:
        unit.status = "retired"
    bindings = (await db.scalars(select(ResidentBinding).where(ResidentBinding.unit_id.in_(unit_ids),
                                       ResidentBinding.status == "active"))).all()
    for binding in bindings:
        binding.status, binding.revoked_by, binding.revoked_at = "revoked", actor.role.value, now
    tasks = (await db.scalars(select(Task).where(Task.structure_id == structure.id, Task.status.in_(
        [TaskStatus.open, TaskStatus.assigned, TaskStatus.in_progress],
    )))).all()
    for task in tasks:
        task.status = TaskStatus.cancelled
        changes.append(("tasks", task.id, "UPDATE"))

    warned = (await db.scalars(select(Incident.id).where(
        or_(Incident.unit_id.in_(unit_ids), Incident.resolved_location["structureId"].astext == str(structure.id)),
        Incident.status.not_in([IncidentStatus.closed, IncidentStatus.cancelled]),
    ))).all()
    await log_entities(db, structure.zone_id, actor.id, changes)
    for incident_id in warned:
        await append_event(db, "incident.updated", {"incidentId": str(incident_id)},
                           (AccountRole.admin, AccountRole.dispatcher))
    result = jsonable_encoder({"structure": structure_data(structure),
                               "retiredCode": retired_code_data(retired_code) if retired_code else None,
                               "unboundBindingIds": [binding.id for binding in bindings],
                               "warnedIncidentIds": warned, "cancelledTaskIds": [task.id for task in tasks]})
    db.add(AuditLog(id=key, account_id=actor.id, action="structure.retired", target_type="structure",
                    target_id=structure.id, details={"reason": body.reason, "noteSupplied": body.note is not None,
                                                     "result": result}))
    await db.commit()
    return result


class Decline(BaseModel):
    note: str | None = Field(None, max_length=500)


@router.post("/structures/{structure_id}/decline")
async def decline(structure_id: UUID, body: Decline | None = None,
                  db: AsyncSession = Depends(get_registry_db), actor: Account = Depends(require_ops)):
    """Reject a capture without pretending the building existed.

    Only applies to captures that were never approved (pending_review, candidate).
    The record is kept for the audit trail, but leaves the map and the approval queue.
    """
    await lock_cursor(db)
    structure = await db.get(Structure, structure_id, with_for_update=True)
    if not structure:
        raise HTTPException(404)
    if structure.status not in (StructureStatus.pending_review, StructureStatus.candidate):
        return error_response("STRUCTURE_NOT_PENDING", status_code=409)

    now = datetime.now(timezone.utc)
    structure.status = StructureStatus.retired
    structure.verification_method = "declined"
    structure.updated_at = now

    units = (await db.scalars(select(Unit).where(Unit.structure_id == structure.id))).all()
    unit_ids = [unit.id for unit in units]
    for unit in units:
        unit.status = "retired"
    bindings = (await db.scalars(select(ResidentBinding).where(
        ResidentBinding.unit_id.in_(unit_ids), ResidentBinding.status == "active"))).all()
    for binding in bindings:
        binding.status, binding.revoked_by, binding.revoked_at = "revoked", actor.role.value, now
    tasks = (await db.scalars(select(Task).where(Task.structure_id == structure.id, Task.status.in_(
        [TaskStatus.open, TaskStatus.assigned, TaskStatus.in_progress])))).all()
    for task in tasks:
        task.status = TaskStatus.cancelled

    await log_entities(db, structure.zone_id, actor.id,
                       [("structures", structure.id, "UPDATE")] + [("tasks", task.id, "UPDATE") for task in tasks])
    db.add(AuditLog(account_id=actor.id, action="structure.declined", target_type="structure",
                    target_id=structure.id, details={"noteSupplied": bool(body and body.note)}))
    await append_event(db, "review.item_decided", {"structureId": str(structure.id)},
                       (AccountRole.admin, AccountRole.dispatcher))
    await db.commit()
    return jsonable_encoder({"structure": structure_data(structure)})


async def scoped_unit(db, actor, unit_id):
    row = (await db.execute(select(Unit, Structure).join(Structure, Unit.structure_id == Structure.id)
                           .where(Unit.id == unit_id))).one_or_none()
    if not row or not await can_view(db, actor, row[1].zone_id):
        raise HTTPException(404)
    return row


@router.get("/units/{unit_id}")
async def get_unit(unit_id: UUID, db: AsyncSession = Depends(get_registry_db), actor: Account = Depends(require_staff)):
    unit, _ = await scoped_unit(db, actor, unit_id)
    return unit_data(unit)


@router.get("/units/{unit_id}/code-card")
async def code_card(unit_id: UUID, db: AsyncSession = Depends(get_registry_db), actor: Account = Depends(code_card_reader)):
    unit, structure = await scoped_unit(db, actor, unit_id)
    if structure.status == StructureStatus.retired or unit.status != "active":
        return error_response("STRUCTURE_RETIRED", status_code=409)
    if structure.status != StructureStatus.confirmed or not structure.code:
        return error_response("CODE_NOT_ISSUED_YET", status_code=409)
    return {"code": structure.code, "unitNumber": unit.number, "unitLabel": unit.label,
            "spokenForm": spoken_form(structure.code, unit.number),
            "qrPayload": "doorstep://code?" + urlencode({"c": structure.code, "u": unit.number})}