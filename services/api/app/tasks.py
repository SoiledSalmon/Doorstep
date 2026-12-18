"""Verification tasks shared by staff triage and mapper sync."""
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid5

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_registry_db
from app.errors import error_response
from app.models import Account, AccountRole, AuditLog, Photo, Structure, StructureStatus, Task, TaskPriority, TaskStatus
from app.residents import Fix
from app.security import require_role
from app.task_records import TASK_STATUS, evidence_event, evidence_for, log_tasks, package_task
from app.zone_scope import assigned_zones

router = APIRouter(prefix="/tasks", tags=["tasks"])
Intent = Annotated[UUID, Header(alias="Idempotency-Key")]
task_reader = require_role(AccountRole.admin, AccountRole.mapper, AccountRole.dispatcher)
task_contributor = require_role(AccountRole.admin, AccountRole.dispatcher)
OPEN = (TaskStatus.open, TaskStatus.assigned, TaskStatus.in_progress)
TASK_ZONE = func.coalesce(Task.zone_id, Structure.zone_id)


class Triage(BaseModel):
    assigneeId: UUID | None = None
    priority: Literal[1, 2, 3, 4] | None = None
    status: Literal["dismissed"] | None = None
    note: str | None = Field(None, max_length=500)


class Evidence(BaseModel):
    sourceType: Literal["dispatch_outcome", "corroborated_report", "mapper_observation", "imagery_candidate", "single_report"]
    note: str | None = Field(None, max_length=1000)
    photoIds: list[UUID] | None = Field(None, max_length=10)
    position: Fix | None = None
    refType: Literal["incident", "assignment", "grievance", "imagery_run", "task"] | None = None
    refId: UUID | None = None


def priority_value(number):
    return TaskPriority(f"P{number}")


async def scoped_query(db, account):
    query = select(Task, Structure, TASK_ZONE).outerjoin(Structure, Task.structure_id == Structure.id)
    if account.role == AccountRole.mapper:
        query = query.where(TASK_ZONE.in_(await assigned_zones(db, account.id)),
                            or_(Task.assigned_to == account.id, Task.assigned_to.is_(None)))
    return query


@router.get("")
async def list_tasks(zone_id: UUID | None = Query(None, alias="zoneId"), status: str | None = None,
                     priority: int | None = Query(None, ge=1, le=4), assignee: str | None = None,
                     cursor: str | None = None, limit: int = Query(30, ge=1, le=200),
                     account: Account = Depends(task_reader), db: AsyncSession = Depends(get_registry_db)):
    query = await scoped_query(db, account)
    if zone_id:
        query = query.where(TASK_ZONE == zone_id)
    if status:
        values = status.split(",")
        if not set(values) <= set(TASK_STATUS.values()):
            return error_response("VALIDATION_ERROR", status_code=422)
        query = query.where(Task.status.in_([TaskStatus(key) for key, value in TASK_STATUS.items() if value in values]))
    if priority:
        query = query.where(Task.priority == priority_value(priority))
    if assignee:
        try:
            key = account.id if assignee == "me" else UUID(assignee)
        except ValueError:
            return error_response("VALIDATION_ERROR", status_code=422)
        query = query.where(Task.assigned_to == key)
    if cursor:
        try:
            rank, raw, key = cursor.split("|")
            rank, at, key = priority_value(int(rank)), datetime.fromisoformat(raw), UUID(key)
        except ValueError:
            return error_response("CURSOR_INVALID", status_code=422)
        if not at.tzinfo:
            return error_response("CURSOR_INVALID", status_code=422)
        query = query.where(or_(Task.priority > rank, and_(Task.priority == rank, or_(
            Task.created_at < at, and_(Task.created_at == at, Task.id < key),
        ))))
    rows = (await db.execute(query.order_by(Task.priority, Task.created_at.desc(), Task.id.desc()).limit(limit + 1))).all()
    next_cursor = None
    if len(rows) > limit:
        task = rows[limit - 1][0]
        next_cursor = f"{task.priority.value[1:]}|{task.created_at.isoformat()}|{task.id}"
    return {"data": [package_task(task, task_zone, structure) for task, structure, task_zone in rows[:limit]],
            "nextCursor": next_cursor}


async def get_task_row(db, account, task_id, *, lock=False):
    query = (await scoped_query(db, account)).where(Task.id == task_id)
    if lock:
        # Sync locks the cursor stream before claiming individual task rows.
        await db.execute(text("LOCK TABLE change_log IN SHARE ROW EXCLUSIVE MODE"))
        query = query.with_for_update(of=Task)
    row = (await db.execute(query)).one_or_none()
    if row is None:
        raise HTTPException(404)
    return row


@router.get("/assignees")
async def list_assignees(zone_id: UUID | None = Query(None, alias="zoneId"),
                         account: Account = Depends(task_reader),
                         db: AsyncSession = Depends(get_registry_db)):
    """Mappers who could be sent back to this zone. Feeds the triage picker.

    Declared before /{task_id} so the literal path is not read as a task id.
    """
    rows = (await db.scalars(select(Account).where(Account.role == AccountRole.mapper,
                                                   Account.disabled.is_(False))
                             .order_by(Account.username))).all()
    data = []
    for row in rows:
        if zone_id and zone_id not in await assigned_zones(db, row.id):
            continue
        data.append({"id": str(row.id), "username": row.username})
    return {"data": data}


@router.get("/{task_id}")
async def get_task(task_id: UUID, account: Account = Depends(task_reader), db: AsyncSession = Depends(get_registry_db)):
    task, structure, zone_id = await get_task_row(db, account, task_id)
    return package_task(task, zone_id, structure)


@router.patch("/{task_id}")
async def triage(task_id: UUID, body: Triage, account: Account = Depends(task_contributor),
                 db: AsyncSession = Depends(get_registry_db)):
    task, structure, zone_id = await get_task_row(db, account, task_id, lock=True)
    if task.status not in OPEN:
        return error_response("VERSION_CONFLICT", status_code=409)
    if "assigneeId" in body.model_fields_set:
        assignee = await db.get(Account, body.assigneeId) if body.assigneeId else None
        if body.assigneeId and (not assignee or assignee.role != AccountRole.mapper or assignee.disabled
                                or zone_id not in await assigned_zones(db, assignee.id)):
            return error_response("VALIDATION_ERROR", status_code=422)
        task.assigned_to = body.assigneeId
        task.status = TaskStatus.assigned if body.assigneeId else TaskStatus.open
    if body.status:
        task.status = TaskStatus.cancelled
    if body.priority:
        task.priority = priority_value(body.priority)
    db.add(AuditLog(account_id=account.id, action="task.triage", target_type="task", target_id=task.id,
                    details={"changed": sorted(body.model_fields_set), "note": body.note}))
    await log_tasks(db, [task], zone_id, account.id)
    result = package_task(task, zone_id, structure)
    await db.commit()
    return result


@router.post("/{task_id}/evidence", status_code=201)
async def add_evidence(task_id: UUID, body: Evidence, intent: Intent, account: Account = Depends(task_contributor),
                       db: AsyncSession = Depends(get_registry_db)):
    task, structure, zone_id = await get_task_row(db, account, task_id, lock=True)
    key = uuid5(account.id, f"task:{task.id}:{intent}")
    events = jsonable_encoder(evidence_for(task))
    values = body.model_dump(mode="json", exclude_none=True, exclude={"sourceType"})
    prior = next((item for item in events if item["id"] == str(key)), None)
    if prior:
        previous = {name: value for name, value in prior.items() if name not in {"id", "weight", "createdAt", "sourceType"}}
        if previous != values or prior["sourceType"] != body.sourceType:
            return error_response("IDEMPOTENCY_KEY_REUSED", status_code=422)
        return prior
    if task.status not in OPEN:
        return error_response("VERSION_CONFLICT", status_code=409)
    if body.photoIds:
        allowed = (await db.scalars(select(Photo.id).where(Photo.id.in_(body.photoIds),
                                  Photo.structure_id == (structure.id if structure else None), Photo.deleted_at.is_(None)))).all()
        if set(allowed) != set(body.photoIds):
            return error_response("VALIDATION_ERROR", status_code=422)
    event = evidence_event(body.sourceType, values, event_id=key)
    task.evidence = {**(task.evidence or {}), "events": [*events, event]}
    await log_tasks(db, [task], zone_id, account.id)
    await db.commit()
    return event


async def generate_reminders(db, buildings, title_prefix, reason, description):
    await db.execute(text("LOCK TABLE change_log IN SHARE ROW EXCLUSIVE MODE"))
    existing = select(Task.id).where(Task.structure_id == Structure.id, Task.status.in_(OPEN),
                                    Task.title.startswith(title_prefix)).correlate(Structure)
    items = (await db.scalars(buildings.where(~existing.exists()))).all()
    groups = {}
    for building in items:
        task = Task(structure_id=building.id, priority=TaskPriority.P4,
                    title=title_prefix + (building.landmark_name or "building"),
                    description=description, evidence={"reason": reason})
        db.add(task)
        groups.setdefault(building.zone_id, []).append(task)
    for zone_id, tasks in groups.items():
        await log_tasks(db, tasks, zone_id)
    await db.commit()


async def generate_stale_record_tasks(db: AsyncSession):
    cutoff = datetime.now(timezone.utc) - timedelta(days=90)
    await generate_reminders(db, select(Structure).where(Structure.status == StructureStatus.confirmed,
                              or_(Structure.last_verified < cutoff, Structure.last_verified.is_(None))),
                             "Re-verify ", "stale", "Structure has not been verified in 90 days")


async def generate_photo_missing_tasks(db: AsyncSession):
    has_photo = select(Photo.id).where(Photo.structure_id == Structure.id, Photo.deleted_at.is_(None),
                                     Photo.uploaded_at.is_not(None)).correlate(Structure)
    await generate_reminders(db, select(Structure).where(Structure.status == StructureStatus.confirmed, ~has_photo.exists()),
                             "Capture missing photo for ", "photo_missing", "Capture an exterior photo")
