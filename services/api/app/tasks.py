from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, or_
from pydantic import BaseModel, Field
from typing import Optional, List
import uuid
from datetime import datetime, timezone

from app.database import get_registry_db
from app.security import get_current_account, require_reviewer, require_mapper
from app.models import Task, TaskPriority, TaskStatus, Structure, Account, Grievance, Incident, AuditLog, AccountRole
from app.errors import ErrorCode

router = APIRouter(prefix="/tasks", tags=["tasks"])


class TaskResponse(BaseModel):
    id: str
    structureId: str
    priority: str
    status: str
    title: str
    description: Optional[str]
    evidence: dict
    assignedTo: Optional[str]
    assignedAt: Optional[str]
    completedAt: Optional[str]
    verificationMethod: Optional[str]
    createdAt: str


class TaskListResponse(BaseModel):
    data: List[TaskResponse]
    nextCursor: Optional[str] = None


class TaskCompleteRequest(BaseModel):
    verificationMethod: str = "mapper_visit"


@router.get("", response_model=TaskListResponse)
async def list_tasks(
    priority: Optional[str] = Query(None, regex="^(P1|P2|P3|P4)$"),
    status: Optional[str] = Query(None, regex="^(open|assigned|in_progress|completed|cancelled)$"),
    structure_id: Optional[str] = Query(None),
    cursor: Optional[str] = Query(None),
    limit: int = Query(50, le=200),
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_reviewer),
):
    """List verification tasks with filters."""
    query = select(Task).order_by(Task.priority, Task.created_at.desc())

    if priority:
        query = query.where(Task.priority == TaskPriority(priority))
    if status:
        query = query.where(Task.status == TaskStatus(status))
    if structure_id:
        query = query.where(Task.structure_id == uuid.UUID(structure_id))
    if cursor:
        query = query.where(Task.id < uuid.UUID(cursor))

    query = query.limit(limit + 1)
    result = await db.execute(query)
    tasks = result.scalars().all()

    has_more = len(tasks) > limit
    if has_more:
        tasks = tasks[:limit]
        next_cursor = str(tasks[-1].id)
    else:
        next_cursor = None

    return TaskListResponse(
        data=[
            TaskResponse(
                id=str(t.id),
                structureId=str(t.structure_id),
                priority=t.priority.value,
                status=t.status.value,
                title=t.title,
                description=t.description,
                evidence=t.evidence,
                assignedTo=str(t.assigned_to) if t.assigned_to else None,
                assignedAt=t.assigned_at.isoformat() if t.assigned_at else None,
                completedAt=t.completed_at.isoformat() if t.completed_at else None,
                verificationMethod=t.verification_method,
                createdAt=t.created_at.isoformat(),
            )
            for t in tasks
        ],
        nextCursor=next_cursor,
    )


@router.get("/{task_id}", response_model=TaskResponse)
async def get_task(
    task_id: str,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_reviewer),
):
    """Get task details with evidence."""
    result = await db.execute(select(Task).where(Task.id == uuid.UUID(task_id)))
    task = result.scalar_one_or_none()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    return TaskResponse(
        id=str(task.id),
        structureId=str(task.structure_id),
        priority=task.priority.value,
        status=task.status.value,
        title=task.title,
        description=task.description,
        evidence=task.evidence,
        assignedTo=str(task.assigned_to) if task.assigned_to else None,
        assignedAt=task.assigned_at.isoformat() if task.assigned_at else None,
        completedAt=task.completed_at.isoformat() if task.completed_at else None,
        verificationMethod=task.verification_method,
        createdAt=task.created_at.isoformat(),
    )


@router.post("/{task_id}/complete")
async def complete_task(
    task_id: str,
    request: TaskCompleteRequest,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_mapper),
):
    """Complete a verification task (updates structure.lastVerified)."""
    result = await db.execute(select(Task).where(Task.id == uuid.UUID(task_id)))
    task = result.scalar_one_or_none()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    if task.status == TaskStatus.completed:
        raise HTTPException(status_code=422, detail="Task already completed")

    task.status = TaskStatus.completed
    task.completed_at = func.now()
    task.completed_by = account.id
    task.verification_method = request.verificationMethod

    # Update structure
    struct_result = await db.execute(select(Structure).where(Structure.id == task.structure_id))
    structure = struct_result.scalar_one_or_none()
    if structure:
        structure.last_verified = func.now()
        structure.verification_method = request.verificationMethod
        structure.needs_verification = False

    # Audit
    audit = AuditLog(
        account_id=account.id,
        action="task.complete",
        target_type="task",
        target_id=task.id,
        details={"verificationMethod": request.verificationMethod},
    )
    db.add(audit)

    await db.commit()

    return {"status": "completed", "taskId": task_id}


@router.post("/{task_id}/assign")
async def assign_task(
    task_id: str,
    assignee_id: str = Query(...),
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_reviewer),
):
    """Assign a task to a mapper."""
    result = await db.execute(select(Task).where(Task.id == uuid.UUID(task_id)))
    task = result.scalar_one_or_none()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    assignee_result = await db.execute(select(Account).where(Account.id == uuid.UUID(assignee_id)))
    assignee = assignee_result.scalar_one_or_none()
    if not assignee:
        raise HTTPException(status_code=404, detail="Assignee not found")

    if assignee.role != AccountRole.mapper:
        raise HTTPException(status_code=422, detail="Assignee must be a mapper")

    task.assigned_to = assignee.id
    task.assigned_at = func.now()
    task.status = TaskStatus.assigned

    await db.commit()

    return {"status": "assigned", "taskId": task_id, "assigneeId": assignee_id}


# P4 stale-record task generator (B7.6) - would be a background job
async def generate_stale_record_tasks(db: AsyncSession):
    """Generate P4 tasks for structures not verified in 90 days."""
    from datetime import timedelta
    cutoff = datetime.now(timezone.utc) - timedelta(days=90)

    result = await db.execute(
        select(Structure).where(
            Structure.status == "confirmed",
            or_(
                Structure.last_verified < cutoff,
                Structure.last_verified.is_(None),
            ),
        )
    )
    stale_structures = result.scalars().all()

    for structure in stale_structures:
        # Check if P4 task already exists
        existing = await db.execute(
            select(Task).where(
                Task.structure_id == structure.id,
                Task.priority == TaskPriority.P4,
                Task.status.in_([TaskStatus.open, TaskStatus.assigned, TaskStatus.in_progress]),
            )
        )
        if existing.scalar_one_or_none():
            continue

        task = Task(
            structure_id=structure.id,
            priority=TaskPriority.P4,
            title=f"Re-verify {structure.landmark_name or 'structure'}",
            description="Structure has not been verified in 90+ days",
            evidence={"type": "stale_record", "lastVerified": structure.last_verified.isoformat() if structure.last_verified else None},
        )
        db.add(task)

    await db.commit()


# Photo-missing reminder task generator (B7.6)
async def generate_photo_missing_tasks(db: AsyncSession):
    """Generate tasks for structures missing photos."""
    from app.models import Photo
    result = await db.execute(
        select(Structure).where(Structure.status == "confirmed")
    )
    structures = result.scalars().all()

    for structure in structures:
        photo_result = await db.execute(
            select(Photo).where(Photo.structure_id == structure.id, Photo.deleted_at.is_(None))
        )
        if not photo_result.scalars().first():
            # Check if reminder task exists
            existing = await db.execute(
                select(Task).where(
                    Task.structure_id == structure.id,
                    Task.priority == TaskPriority.P4,
                    Task.title.like("%photo%"),
                    Task.status.in_([TaskStatus.open, TaskStatus.assigned, TaskStatus.in_progress]),
                )
            )
            if not existing.scalar_one_or_none():
                task = Task(
                    structure_id=structure.id,
                    priority=TaskPriority.P4,
                    title=f"Capture missing photo for {structure.landmark_name or 'structure'}",
                    description="Structure is confirmed but has no entrance/door photo",
                    evidence={"type": "photo_missing"},
                )
                db.add(task)

    await db.commit()