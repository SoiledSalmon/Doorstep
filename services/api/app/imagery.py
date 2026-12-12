"""Atomically turn validated change signals into ranked field verification tasks."""
from datetime import date, datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from shapely.errors import GEOSException
from shapely.geometry import shape
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_registry_db
from app.errors import error_response
from app.models import Account, ImageryRun, ImageryRunStatus, Structure, Task, TaskPriority, TaskStatus, Zone
from app.security import require_admin, require_reviewer
from app.sync_payloads import Polygon
from app.task_records import evidence_event, evidence_for, log_tasks

router = APIRouter(prefix="/imagery", tags=["imagery"])


class Baseline(BaseModel):
    years: list[int] = Field(max_length=12)
    ran: bool


class Recent(BaseModel):
    ran: bool
    recentWindow: str | None = None
    earlierWindow: str | None = None
    season: str | None = None
    skippedReason: str | None = Field(None, max_length=200)


class Cell(BaseModel):
    cell: Polygon
    signals: list[Literal["baseline", "recent"]] = Field(min_length=1, max_length=2)
    rank: float = Field(allow_inf_nan=False)
    baselineDelta: float | None = Field(None, allow_inf_nan=False)
    recentScore: float | None = Field(None, allow_inf_nan=False)


class ImportRun(BaseModel):
    runKey: str = Field(min_length=1, max_length=64)
    zoneId: UUID
    baseline: Baseline
    recent: Recent
    threshold: float | None = Field(None, allow_inf_nan=False)
    cells: list[Cell] = Field(max_length=500)


def window(value):
    if not value:
        raise ValueError("Missing interval")
    a, b = map(date.fromisoformat, value.split("/"))
    if b <= a:
        raise ValueError("Invalid interval")
    return a, b


def validate(body, zone):
    boundary = shape(zone.boundary)
    enabled = {name for name in ("baseline", "recent") if getattr(body, name).ran}
    if body.baseline.ran and (len(set(body.baseline.years)) < 2 or not all(2016 <= year <= 2023 for year in body.baseline.years)):
        raise ValueError("Use at least two supported baseline years")
    dates = [date(year, 1, 1) for year in body.baseline.years] if body.baseline.ran else []
    if body.recent.ran:
        earlier, recent = window(body.recent.earlierWindow), window(body.recent.recentWindow)
        if earlier[1] > recent[0] or [(x.month, x.day) for x in earlier] != [(x.month, x.day) for x in recent]:
            raise ValueError("Recent windows must compare the same season")
        dates.extend([*earlier, *recent])
    elif not body.recent.skippedReason:
        raise ValueError("Record why recent imagery was skipped")
    prepared = []
    seen = set()
    for item in body.cells:
        signal = set(item.signals)
        if len(signal) != len(item.signals) or signal - enabled:
            raise ValueError("Cell contains a disabled or repeated signal")
        polygon = shape(item.cell.model_dump())
        if not polygon.is_valid or polygon.area <= 0 or not boundary.covers(polygon):
            raise ValueError("Each cell must be a valid polygon within the zone")
        key = polygon.normalize().wkb
        if key in seen:
            raise ValueError("Repeated cell")
        seen.add(key)
        prepared.append((item, polygon))
    prepared.sort(key=lambda pair: (-len(pair[0].signals), -pair[0].rank, pair[1].bounds))
    return prepared, dates


def task_shape(task, structure):
    target = (task.evidence or {}).get("target", {})
    geojson = target.get("cell") or (structure.footprint or structure.centroid if structure else None)
    if not geojson:
        return None
    try:
        geometry = shape(geojson)
        return geometry if geometry.is_valid else None
    except (ValueError, TypeError, GEOSException):
        return None


def positive_overlap(cell, target):
    if target.geom_type == "Point":
        return cell.covers(target)
    return cell.intersection(target).area > 0


@router.post("/runs", status_code=201)
async def import_run(body: ImportRun, account: Account = Depends(require_admin), db: AsyncSession = Depends(get_registry_db)):
    zone = await db.get(Zone, body.zoneId)
    if not zone:
        raise HTTPException(404)
    await db.execute(text("LOCK TABLE change_log IN SHARE ROW EXCLUSIVE MODE"))
    existing = await db.scalar(select(ImageryRun).where(ImageryRun.run_key == body.runKey))
    if existing:
        if existing.zone_id != zone.id or not existing.import_receipt:
            return error_response("VALIDATION_ERROR", "Use a unique run key for this zone.", status_code=422)
        return JSONResponse(existing.import_receipt, status_code=200)
    try:
        prepared, period = validate(body, zone)
    except (ValueError, TypeError, KeyError, GEOSException) as error:
        return error_response("VALIDATION_ERROR", str(error), status_code=422)
    now = datetime.now(timezone.utc)
    run = ImageryRun(run_key=body.runKey, zone_id=zone.id, baseline_signal=body.baseline.ran, recent_signal=body.recent.ran,
                     status=ImageryRunStatus.completed, cells_processed=len(body.cells),
                     period_start=datetime.combine(min(period), datetime.min.time(), timezone.utc) if period else now,
                     period_end=datetime.combine(max(period), datetime.min.time(), timezone.utc) if period else now,
                     started_at=now, completed_at=now)
    db.add(run)
    await db.flush()
    open_tasks = (await db.execute(select(Task, Structure).outerjoin(Structure, Task.structure_id == Structure.id).where(
        func.coalesce(Task.zone_id, Structure.zone_id) == zone.id,
        Task.status.in_((TaskStatus.open, TaskStatus.assigned, TaskStatus.in_progress)),
    ).order_by(Task.priority, Task.id))).all()
    targets = [(task, geometry) for task, structure in open_tasks if (geometry := task_shape(task, structure)) is not None]
    created, updated, ranked = [], {}, []
    for index, (item, cell) in enumerate(prepared):
        wire = item.model_dump(mode="json", exclude_none=True)
        wire["rank"] = len(prepared) - index
        ranked.append(wire)
        event = evidence_event("imagery_candidate", {"refType": "imagery_run", "refId": str(run.id),
                               "note": "Signals " + ", ".join(item.signals)})
        existing_task = next((entry for entry, target in targets if positive_overlap(cell, target)), None)
        if existing_task:
            events = jsonable_encoder(evidence_for(existing_task))
            existing_task.evidence = {**(existing_task.evidence or {}), "events": [*events, event]}
            updated[existing_task.id] = existing_task
            continue
        task = Task(zone_id=zone.id, priority=TaskPriority.P3, title="Verify imagery change",
                    evidence={"reason": "imagery_change", "target": {"type": "zone_cell", "cell": wire["cell"]},
                              "events": [event]})
        db.add(task)
        created.append(task)
    await log_tasks(db, [*created, *updated.values()], zone.id, account.id)
    run.tasks_created = len(created)
    run.candidates_created = len(ranked)
    result = {**body.model_dump(mode="json", exclude_none=True), "cells": ranked,
              "id": run.id, "importedAt": now, "createdTaskIds": [task.id for task in created],
              "updatedTaskIds": list(updated)}
    run.import_receipt = jsonable_encoder(result)
    await db.commit()
    return run.import_receipt


@router.get("/runs")
async def list_runs(zone_id: UUID = Query(alias="zoneId"), db: AsyncSession = Depends(get_registry_db),
                    account: Account = Depends(require_reviewer)):
    receipts = await db.scalars(select(ImageryRun.import_receipt).where(
        ImageryRun.zone_id == zone_id, ImageryRun.import_receipt.is_not(None),
    ).order_by(ImageryRun.created_at.desc()))
    return receipts.all()


@router.get("/runs/{run_id}")
async def get_run(run_id: UUID, db: AsyncSession = Depends(get_registry_db), account: Account = Depends(require_reviewer)):
    item = await db.get(ImageryRun, run_id)
    if not item or not item.import_receipt:
        raise HTTPException(404)
    return item.import_receipt
