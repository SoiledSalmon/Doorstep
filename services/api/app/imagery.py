from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from pydantic import BaseModel, Field
from typing import Optional, List
import uuid
from datetime import datetime, timezone

from app.database import get_registry_db
from app.security import get_current_account, require_admin
from app.models import ImageryRun, ImageryRunStatus, Task, TaskPriority, Structure, Account
from app.errors import ErrorCode

router = APIRouter(prefix="/imagery", tags=["imagery"])


class ImageryRunRequest(BaseModel):
    runKey: str
    periodStart: str
    periodEnd: str
    baselineSignal: bool = False
    recentSignal: bool = False


class ImageryRunResponse(BaseModel):
    id: str
    runKey: str
    periodStart: str
    periodEnd: str
    baselineSignal: bool
    recentSignal: bool
    status: str
    cellsProcessed: int
    candidatesCreated: int
    tasksCreated: int
    error: Optional[str]
    startedAt: Optional[str]
    completedAt: Optional[str]


class ImageryRunListResponse(BaseModel):
    data: List[ImageryRunResponse]
    nextCursor: Optional[str] = None


@router.post("/runs", response_model=ImageryRunResponse, status_code=201)
async def create_imagery_run(
    request: ImageryRunRequest,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_admin),
):
    """Create an imagery change detection run (IM-02: idempotent on runKey)."""
    # Check idempotency
    existing = await db.execute(select(ImageryRun).where(ImageryRun.run_key == request.runKey))
    existing_run = existing.scalar_one_or_none()
    if existing_run:
        return ImageryRunResponse(
            id=str(existing_run.id),
            runKey=existing_run.run_key,
            periodStart=existing_run.period_start.isoformat(),
            periodEnd=existing_run.period_end.isoformat(),
            baselineSignal=existing_run.baseline_signal,
            recentSignal=existing_run.recent_signal,
            status=existing_run.status.value,
            cellsProcessed=existing_run.cells_processed,
            candidatesCreated=existing_run.candidates_created,
            tasksCreated=existing_run.tasks_created,
            error=existing_run.error,
            startedAt=existing_run.started_at.isoformat() if existing_run.started_at else None,
            completedAt=existing_run.completed_at.isoformat() if existing_run.completed_at else None,
        )

    run = ImageryRun(
        run_key=request.runKey,
        period_start=datetime.fromisoformat(request.periodStart.replace("Z", "+00:00")),
        period_end=datetime.fromisoformat(request.periodEnd.replace("Z", "+00:00")),
        baseline_signal=request.baselineSignal,
        recent_signal=request.recentSignal,
        status=ImageryRunStatus.pending,
    )
    db.add(run)
    await db.commit()

    return ImageryRunResponse(
        id=str(run.id),
        runKey=run.run_key,
        periodStart=run.period_start.isoformat(),
        periodEnd=run.period_end.isoformat(),
        baselineSignal=run.baseline_signal,
        recentSignal=run.recent_signal,
        status=run.status.value,
        cellsProcessed=run.cells_processed,
        candidatesCreated=run.candidates_created,
        tasksCreated=run.tasks_created,
        error=run.error,
        startedAt=None,
        completedAt=None,
    )


@router.get("/runs", response_model=ImageryRunListResponse)
async def list_imagery_runs(
    cursor: Optional[str] = Query(None),
    limit: int = Query(50, le=200),
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_admin),
):
    """List imagery runs."""
    query = select(ImageryRun).order_by(ImageryRun.created_at.desc())

    if cursor:
        query = query.where(ImageryRun.id < uuid.UUID(cursor))

    query = query.limit(limit + 1)
    result = await db.execute(query)
    runs = result.scalars().all()

    has_more = len(runs) > limit
    if has_more:
        runs = runs[:limit]
        next_cursor = str(runs[-1].id)
    else:
        next_cursor = None

    return ImageryRunListResponse(
        data=[
            ImageryRunResponse(
                id=str(r.id),
                runKey=r.run_key,
                periodStart=r.period_start.isoformat(),
                periodEnd=r.period_end.isoformat(),
                baselineSignal=r.baseline_signal,
                recentSignal=r.recent_signal,
                status=r.status.value,
                cellsProcessed=r.cells_processed,
                candidatesCreated=r.candidates_created,
                tasksCreated=r.tasks_created,
                error=r.error,
                startedAt=r.started_at.isoformat() if r.started_at else None,
                completedAt=r.completed_at.isoformat() if r.completed_at else None,
            )
            for r in runs
        ],
        nextCursor=next_cursor,
    )


@router.get("/runs/{run_id}", response_model=ImageryRunResponse)
async def get_imagery_run(
    run_id: str,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_admin),
):
    """Get imagery run details."""
    result = await db.execute(select(ImageryRun).where(ImageryRun.id == uuid.UUID(run_id)))
    run = result.scalar_one_or_none()
    if not run:
        raise HTTPException(status_code=404, detail="Imagery run not found")

    return ImageryRunResponse(
        id=str(run.id),
        runKey=run.run_key,
        periodStart=run.period_start.isoformat(),
        periodEnd=run.period_end.isoformat(),
        baselineSignal=run.baseline_signal,
        recentSignal=run.recent_signal,
        status=run.status.value,
        cellsProcessed=run.cells_processed,
        candidatesCreated=run.candidates_created,
        tasksCreated=run.tasks_created,
        error=run.error,
        startedAt=run.started_at.isoformat() if run.started_at else None,
        completedAt=run.completed_at.isoformat() if run.completed_at else None,
    )


# Background job to process imagery run (would be triggered by worker)
async def process_imagery_run(db: AsyncSession, run_id: uuid.UUID):
    """Process an imagery run (IM-01 through IM-06)."""
    result = await db.execute(select(ImageryRun).where(ImageryRun.id == run_id))
    run = result.scalar_one_or_none()
    if not run:
        return

    run.status = ImageryRunStatus.running
    run.started_at = func.now()
    await db.commit()

    try:
        # TODO: Implement actual Earth Engine processing:
        # 1. Authenticate with Earth Engine (service account)
        # 2. Query Open Buildings 2.5D Temporal for baseline (to 2023)
        # 3. Query Sentinel-2 composites for recent period
        # 4. Cloud mask and seasonal matching (IM-04, IM-05)
        # 5. Compute change per zone cell
        # 6. Rank cells (both signals > threshold = high, one signal = lower)
        # 7. Import as P3 tasks via POST /tasks (IM-03: dedup against open tasks)

        # Placeholder implementation
        run.cells_processed = 100
        run.candidates_created = 5
        run.tasks_created = 5
        run.status = ImageryRunStatus.completed
        run.completed_at = func.now()

    except Exception as e:
        run.status = ImageryRunStatus.failed
        run.error = str(e)
        run.completed_at = func.now()

    await db.commit()