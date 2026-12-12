"""Field reports, independent corroboration, and reviewer decisions."""
from datetime import timedelta
import hmac
from typing import Literal
from uuid import UUID, uuid5

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.client_address import client_address
from app.code_module import normalize_code
from app.database import get_registry_db
from app.dispatch import Evidence, Intent, private, problem, sign, utc_now
from app.live import append_event
from app.models import (Account, AccountRole, AuditLog, Device, Grievance, GrievanceStatus, Photo, ResidentBinding,
                        ResidentClaimLimit, RetiredCode, Structure, StructureStatus, Task, TaskPriority, TaskStatus, Unit)
from app.photos import store_declared_jpeg
from app.residents import Fix, authenticated_reporter
from app.security import require_reviewer
from app.task_records import evidence_event, log_tasks
from app.walk_graph import meters
from app.zone_scope import assigned_zones

router = APIRouter(tags=["grievances"])
Category = Literal["wrong_location", "structure_changed", "demolished", "entrance_wrong", "service_issue", "removal_request", "other"]
THRESHOLD = 0.7
READ_ROLES = (AccountRole.admin, AccountRole.reviewer)
UNDECIDED = (GrievanceStatus.received, GrievanceStatus.corroborating)


class Target(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unitId: UUID | None = None
    structureId: UUID | None = None
    code: str | None = Field(None, max_length=40)

    @model_validator(mode="after")
    def exactly_one(self):
        if sum(value is not None for value in (self.unitId, self.structureId, self.code)) != 1:
            raise ValueError("Select a single target")
        return self


class ReportFields(BaseModel):
    category: Category
    text: str | None = Field(None, max_length=1000)
    position: Fix | None = None
    photo: Evidence | None = None


class PublicReport(ReportFields):
    code: str = Field(min_length=1, max_length=40)


class Report(ReportFields):
    target: Target | None = None


class Corroboration(BaseModel):
    otherGrievanceId: UUID | None = None
    taskId: UUID | None = None
    note: str | None = Field(None, max_length=500)


class Decision(BaseModel):
    decision: Literal["confirmed", "rejected"]
    note: str | None = Field(None, max_length=500)


async def structure_for_code(db, value):
    code, number, error = normalize_code(value)
    if error:
        return None, None, problem(error, 422)
    retired = await db.scalar(select(RetiredCode).where(RetiredCode.code == code))
    if retired:
        return None, None, problem("STRUCTURE_RETIRED", 422, {"replacementCode": retired.replacement_code})
    structure = await db.scalar(select(Structure).where(Structure.code == code, Structure.status == StructureStatus.confirmed))
    if not structure:
        return None, None, problem("CODE_NOT_ISSUED", 404)
    unit = await db.scalar(select(Unit).where(Unit.structure_id == structure.id, Unit.number == number,
                                              Unit.status == "active")) if number else None
    if number and not unit:
        return None, None, problem("NOT_FOUND", 404)
    return structure, unit, None


async def resolve_staff_target(db, target):
    if not target:
        return None, None, problem("VALIDATION_ERROR", 422)
    if target.code:
        return await structure_for_code(db, target.code)
    unit = await db.get(Unit, target.unitId) if target.unitId else None
    structure_id = target.structureId or (unit.structure_id if unit else None)
    structure = await db.get(Structure, structure_id) if structure_id else None
    if not structure or structure.status == StructureStatus.retired:
        return None, None, problem("NOT_FOUND", 404)
    return structure, unit, None


async def read_report(db, report):
    info = report.report_info or {}
    photos = report.photo_ids or []
    photo = await db.get(Photo, UUID(photos[0])) if photos else None
    return {"id": report.id, "source": report.source, "structureId": report.structure_id, "unitId": info.get("unitId"),
            "category": info.get("category", "other"), "text": report.description,
            "position": report.position if report.position and "lon" in report.position else None,
            "photoId": photo.id if photo else None, "photoPending": bool(photo and not photo.uploaded_at and not photo.deleted_at),
            "status": report.status.value, "weight": report.weight, "locationMismatch": bool(info.get("mismatch")),
            "corroboratedBy": report.corroborated_by or [], "taskId": info.get("taskId"),
            "createdAt": report.created_at, "updatedAt": report.updated_at}


async def within_limit(db, source_key, now):
    window = int(now.timestamp()) // 600
    key = sign("report-limit", source_key)
    counter = insert(ResidentClaimLimit).values(scope=key, window=window, attempts=1)
    count = await db.scalar(counter.on_conflict_do_update(index_elements=[ResidentClaimLimit.scope, ResidentClaimLimit.window],
                             set_={"attempts": ResidentClaimLimit.attempts + 1}).returning(ResidentClaimLimit.attempts))
    await db.execute(delete(ResidentClaimLimit).where(ResidentClaimLimit.window < window - 1))
    return count <= 8


async def raise_task(db, report, structure, ref_ids, actor=None):
    if (report.report_info or {}).get("taskId"):
        return
    task = Task(structure_id=structure.id, priority=TaskPriority.P2, title="Verify corroborated grievance",
                evidence={"reason": "grievance", "events": [evidence_event(
                    "corroborated_report", {"refType": "grievance", "refId": str(report.id),
                     "photoIds": report.photo_ids or []})]})
    db.add(task)
    await log_tasks(db, [task], structure.zone_id, actor.id if actor else None)
    report.report_info = {**(report.report_info or {}), "taskId": str(task.id)}
    report.status = GrievanceStatus.confirmed
    report.decided_at = utc_now()
    report.decided_by = actor.id if actor else None
    report.corroborated_by = sorted(set([*(report.corroborated_by or []), *ref_ids]))


async def corroborate_recent(db, report, structure):
    if report.weight == 0:
        return
    since = utc_now() - timedelta(days=30)
    candidates = (await db.scalars(select(Grievance).where(
        Grievance.structure_id == report.structure_id, Grievance.status.in_(UNDECIDED),
        Grievance.created_at >= since, Grievance.report_info["category"].astext == report.report_info["category"],
    ).order_by(Grievance.created_at.desc()).limit(200))).all()
    sources = {report.report_info["sourceKey"]: report}
    for item in candidates:
        info = item.report_info or {}
        if item.weight and info.get("sourceKey"):
            sources.setdefault(info["sourceKey"], item)
    if len(sources) < 2:
        return
    items = list(sources.values())
    ids = [str(item.id) for item in items]
    for item in items:
        item.status = GrievanceStatus.corroborating
        item.corroborated_by = [key for key in ids if key != str(item.id)]
    total = round(sum(item.weight for item in items), 3)
    if total >= THRESHOLD:
        await raise_task(db, report, structure, ids[1:])
        for item in items[1:]:
            item.status, item.decided_at = GrievanceStatus.confirmed, report.decided_at
            item.report_info = {**item.report_info, "taskId": report.report_info["taskId"]}
        report.weight = total


async def write_report(db, body, structure, unit, intent, source, source_key, *, account_id=None, device_id=None, report_id=None):
    await db.execute(text("LOCK TABLE change_log IN SHARE ROW EXCLUSIVE MODE"))
    scope = "public" if source == "public" else source_key
    client_id = uuid5(UUID(int=0), f"report:{scope}:{intent}")
    digest = sign("report-body", body.model_dump_json())
    existing = await db.scalar(select(Grievance).where(Grievance.client_id == client_id))
    if existing:
        if (existing.report_info or {}).get("requestHash") != digest:
            return None, problem("IDEMPOTENCY_KEY_REUSED", 422)
        return existing, None
    now = utc_now()
    if not await within_limit(db, source_key, now):
        response = problem("RATE_LIMITED", 429)
        response.headers["Retry-After"] = str(600 - int(now.timestamp()) % 600)
        return None, response
    position = body.position.model_dump(mode="json") if body.position else None
    mismatch = bool(position and meters((position["lon"], position["lat"]), structure.centroid["coordinates"]) > 50)
    report = Grievance(id=report_id, client_id=client_id, structure_id=structure.id, source=source, source_device_id=device_id,
                       source_account_id=account_id, position=position, description=body.text, weight=0.0 if mismatch else 0.1,
                       report_info={"sourceKey": source_key, "requestHash": digest, "category": body.category,
                                    "unitId": str(unit.id) if unit else None, "mismatch": mismatch})
    if body.photo:
        photo = body.photo
        photo_id = await db.scalar(insert(Photo).values(id=photo.photoId, structure_id=structure.id,
            sha256=photo.sha256, size_bytes=photo.sizeBytes, content_type="image/jpeg", uploaded_by=device_id,
            original_path="", thumbnail_path="").on_conflict_do_nothing().returning(Photo.id))
        if not photo_id:
            return None, problem("PHOTO_ID_CONFLICT", 422)
        report.photo_ids = [str(photo_id)]
    db.add(report)
    await db.flush()
    await corroborate_recent(db, report, structure)
    await append_event(db, "grievance.updated", {"grievanceId": str(report.id)}, READ_ROLES)
    return report, None


@router.post("/public/reports", status_code=201)
async def public_report(body: PublicReport, intent: Intent, request: Request, db: AsyncSession = Depends(get_registry_db)):
    if intent.version != 4:
        return problem("VALIDATION_ERROR", 422)
    structure, unit, error = await structure_for_code(db, body.code)
    if error:
        return error
    source_key = sign("public-report", await client_address(request))
    report, error = await write_report(db, body, structure, unit, intent, "public", source_key)
    await db.commit()
    if error:
        return error
    result = {"reportId": report.id, "status": report.status.value}
    if report.photo_ids:
        result["photoUploadToken"] = sign("report-photo", report.id)
    return private(result, 201)


@router.put("/public/reports/{report_id}/photo", status_code=201)
async def upload_report_photo(report_id: UUID, request: Request,
                              token: str = Header(alias="X-Upload-Token"),
                              digest: str = Header(alias="X-Content-Sha256", pattern=r"^[a-f0-9]{64}$"),
                              db: AsyncSession = Depends(get_registry_db)):
    if not hmac.compare_digest(token.encode(), sign("report-photo", report_id).encode()):
        return problem("FORBIDDEN_ROLE", 403)
    report = await db.get(Grievance, report_id)
    if not report or report.source != "public" or not report.photo_ids or report.created_at <= utc_now() - timedelta(hours=24):
        return problem("FORBIDDEN_ROLE", 403)
    photo = await db.get(Photo, UUID(report.photo_ids[0]), with_for_update=True)
    if not photo:
        return problem("FORBIDDEN_ROLE", 403)
    return await store_declared_jpeg(db, photo, request, digest)


@router.post("/grievances", status_code=201)
async def submit(body: Report, intent: Intent, authorization: str = Header(""),
                 db: AsyncSession = Depends(get_registry_db)):
    actor = await authenticated_reporter(db, authorization)
    if isinstance(actor, Device):
        query = select(Unit, Structure).join(ResidentBinding, ResidentBinding.unit_id == Unit.id).join(
            Structure, Structure.id == Unit.structure_id).where(ResidentBinding.device_id == actor.id,
            ResidentBinding.status == "active").order_by(ResidentBinding.bound_at.desc())
        if body.target:
            if not body.target.unitId:
                return problem("FORBIDDEN_ROLE", 403)
            query = query.where(Unit.id == body.target.unitId)
        location = (await db.execute(query.limit(1))).one_or_none()
        if not location:
            return problem("FORBIDDEN_ROLE", 403)
        unit, structure = location
        source = "resident"
    else:
        structure, unit, error = await resolve_staff_target(db, body.target)
        if error:
            return error
        if actor.role == AccountRole.mapper and structure.zone_id not in await assigned_zones(db, actor.id):
            return problem("ZONE_NOT_ASSIGNED", 403)
        source = "mapper"
    key = sign("report-actor", actor.id)
    report, error = await write_report(db, body, structure, unit, intent, source, key,
                                      account_id=actor.id if isinstance(actor, Account) else None,
                                      device_id=actor.id if isinstance(actor, Device) else None)
    if error:
        await db.commit()
        return error
    result = await read_report(db, report)
    await db.commit()
    return private(result, 201)


@router.get("/grievances")
async def list_reports(status: str | None = None, structureId: UUID | None = None, cursor: UUID | None = None,
                       limit: int = 30, actor: Account = Depends(require_reviewer),
                       db: AsyncSession = Depends(get_registry_db)):
    query = select(Grievance)
    if structureId:
        query = query.where(Grievance.structure_id == structureId)
    if status:
        try:
            query = query.where(Grievance.status.in_([GrievanceStatus(value) for value in status.split(",")]))
        except ValueError:
            return problem("VALIDATION_ERROR", 422)
    if cursor:
        query = query.where(Grievance.id < cursor)
    limit = max(1, min(limit, 200))
    rows = (await db.scalars(query.order_by(Grievance.id.desc()).limit(limit + 1))).all()
    return private({"data": [await read_report(db, item) for item in rows[:limit]],
                    "nextCursor": rows[limit - 1].id if len(rows) > limit else None})


@router.get("/grievances/{grievance_id}")
async def fetch(grievance_id: UUID, actor: Account = Depends(require_reviewer), db: AsyncSession = Depends(get_registry_db)):
    report = await db.get(Grievance, grievance_id)
    return private(await read_report(db, report)) if report else problem("NOT_FOUND", 404)


async def for_update(db, key):
    await db.execute(text("LOCK TABLE change_log IN SHARE ROW EXCLUSIVE MODE"))
    return await db.get(Grievance, key, with_for_update=True)


@router.post("/grievances/{grievance_id}/corroborations")
async def corroborate(grievance_id: UUID, body: Corroboration, intent: Intent, actor: Account = Depends(require_reviewer),
                      db: AsyncSession = Depends(get_registry_db)):
    report = await for_update(db, grievance_id)
    if not report:
        return problem("NOT_FOUND", 404)
    if (body.taskId is None) == (body.otherGrievanceId is None):
        return problem("VALIDATION_ERROR", 422)
    reference = str(body.taskId or body.otherGrievanceId)
    refs = set(report.corroborated_by or [])
    if reference in refs:
        return private(await read_report(db, report))
    if report.status not in UNDECIDED:
        return problem("ALREADY_DECIDED", 409)
    if body.taskId:
        task = await db.get(Task, body.taskId)
        if (not task or task.structure_id != report.structure_id or task.status != TaskStatus.completed
                or (task.evidence or {}).get("result") not in {"verified_unchanged", "corrected", "demolished"}):
            return problem("VALIDATION_ERROR", 422)
        report.weight = max(THRESHOLD, report.weight)
    else:
        peer = await db.get(Grievance, body.otherGrievanceId)
        left, right = report.report_info or {}, peer.report_info or {} if peer else {}
        if (not peer or peer.id == report.id or peer.structure_id != report.structure_id or not peer.weight
                or left.get("sourceKey") == right.get("sourceKey") or left.get("category") != right.get("category")):
            return problem("VALIDATION_ERROR", 422)
        report.weight = round(report.weight + 0.1, 3)
    report.corroborated_by = sorted(refs | {reference})
    report.status = GrievanceStatus.corroborating
    if report.weight >= THRESHOLD:
        await raise_task(db, report, await db.get(Structure, report.structure_id), [], actor)
    await db.flush()
    result = await read_report(db, report)
    await db.commit()
    return private(result)


@router.post("/grievances/{grievance_id}/decision")
async def decide(grievance_id: UUID, body: Decision, intent: Intent, actor: Account = Depends(require_reviewer),
                 db: AsyncSession = Depends(get_registry_db)):
    report = await for_update(db, grievance_id)
    if not report:
        return problem("NOT_FOUND", 404)
    if report.status.value == body.decision:
        return private(await read_report(db, report))
    if report.status not in UNDECIDED:
        return problem("ALREADY_DECIDED", 409)
    if body.decision == "confirmed":
        await raise_task(db, report, await db.get(Structure, report.structure_id), [], actor)
    else:
        report.status, report.decided_by, report.decided_at = GrievanceStatus.rejected, actor.id, utc_now()
    db.add(AuditLog(account_id=actor.id, action="grievance." + body.decision, target_type="grievance",
                    target_id=report.id, details={"noteSupplied": body.note is not None}))
    await db.flush()
    result = await read_report(db, report)
    await db.commit()
    return private(result)
