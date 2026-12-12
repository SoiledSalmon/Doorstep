"""Staff inspection of synced walks."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_registry_db
from app.models import Account, Device, GraphVersion, Trace
from app.security import require_reviewer
from app.walk_graph import ACCURACY_M

router = APIRouter(prefix="/traces", tags=["graph"])
query_traces = (select(Trace, Account).outerjoin(Device, Device.id == Trace.device_id)
                .outerjoin(Account, Account.id == Device.account_id))


def normalized_fixes(trace):
    return [{"lon": fix["lon"], "lat": fix["lat"], "accuracyM": fix.get("accuracyM", fix.get("accuracy")),
             "capturedAt": fix.get("capturedAt", fix.get("timestamp")) or trace.created_at}
            for fix in trace.fixes if fix.get("accuracyM", fix.get("accuracy")) is not None
            and "lat" in fix and "lon" in fix]


def summary(trace, account):
    mapper = {"kind": "account", "id": account.id, "username": account.username} if account else (
        {"kind": "device", "id": trace.device_id} if trace.device_id else {"kind": "system", "id": trace.id}
    )
    fixes = normalized_fixes(trace)
    return {"id": trace.id, "zoneId": trace.zone_id, "purpose": trace.purpose, "complete": trace.complete,
            "fixCount": len(fixes), "lowAccuracyFixCount": sum(fix["accuracyM"] > ACCURACY_M for fix in fixes),
            "startedAt": trace.started_at or (fixes[0]["capturedAt"] if fixes else trace.created_at), "mapper": mapper}


@router.get("")
async def list_traces(zone_id: UUID = Query(alias="zoneId"), since: UUID | None = Query(None, alias="sinceVersionId"),
                      cursor: UUID | None = None, limit: int = Query(50, ge=1, le=200),
                      db: AsyncSession = Depends(get_registry_db), account: Account = Depends(require_reviewer)):
    query = query_traces.where(Trace.zone_id == zone_id)
    if since:
        version = await db.get(GraphVersion, since)
        if not version or version.zone_id != zone_id:
            raise HTTPException(404)
        used = {UUID(key) for edge in version.edges.values() for key in edge.get("traceIds", [])}
        if used:
            query = query.where(Trace.id.not_in(used))
    if cursor:
        query = query.where(Trace.id < cursor)
    rows = (await db.execute(query.order_by(Trace.id.desc()).limit(limit + 1))).all()
    return {"data": [summary(trace, mapper) for trace, mapper in rows[:limit]],
            "nextCursor": str(rows[limit - 1][0].id) if len(rows) > limit else None}


@router.get("/{trace_id}")
async def get_trace(trace_id: UUID, db: AsyncSession = Depends(get_registry_db), account: Account = Depends(require_reviewer)):
    row = (await db.execute(query_traces.where(Trace.id == trace_id))).one_or_none()
    if not row:
        raise HTTPException(404)
    trace, mapper = row
    return {**summary(trace, mapper), "fixes": normalized_fixes(trace), "gaps": trace.gaps}
