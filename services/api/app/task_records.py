"""Verification task wire shapes and cursor delivery."""
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import func, select, text

from app.models import ChangeLog

WEIGHTS = {
    "dispatch_outcome": 1.0, "corroborated_report": 0.7, "mapper_observation": 0.6,
    "imagery_candidate": 0.4, "single_report": 0.1,
}
TASK_STATUS = {"open": "open", "assigned": "assigned", "in_progress": "assigned",
               "completed": "done", "cancelled": "dismissed"}


def evidence_event(source, values, *, event_id=None):
    return {"id": str(event_id or uuid4()), "sourceType": source, "weight": WEIGHTS[source],
            "createdAt": datetime.now(timezone.utc).isoformat(), **values}


def evidence_for(task):
    evidence = task.evidence or {}
    if "events" in evidence:
        return evidence["events"]
    source = evidence.get("type")
    if source not in WEIGHTS:
        return []
    result = {"id": str(task.id), "sourceType": source, "weight": WEIGHTS[source], "createdAt": task.created_at}
    if task.description:
        result["note"] = task.description
    if source == "dispatch_outcome" and evidence.get("incidentId"):
        result.update(refType="incident", refId=evidence["incidentId"])
    for field in ("photoIds", "position"):
        if evidence.get(field):
            result[field] = evidence[field]
    return [result]


def package_task(task, zone_id, structure=None):
    evidence = task.evidence or {}
    priority = int(task.priority.value[1:])
    reason = evidence.get("reason") or {1: "dispatch_failure", 2: "grievance", 3: "imagery_change", 4: "stale"}[priority]
    if task.title.startswith("Capture missing photo"):
        reason = "photo_missing"
    elif task.title == "Responder reached a different location":
        reason = "reached_elsewhere"
    elif task.title == "Check reported graph problem":
        reason = "graph_problem"
    elif task.title.startswith("Check unroutable entrance"):
        reason = "unroutable_entrance"
    target = evidence.get("target") or {"type": "structure", "id": task.structure_id}
    if reason == "unroutable_entrance" and evidence.get("entranceId"):
        target = {"type": "entrance", "id": evidence["entranceId"]}
    warning = None
    if structure and structure.status.value == "retired":
        warning = "target_merged" if structure.merged_into else "target_retired"
    return {"id": task.id, "zoneId": zone_id, "target": target, "priority": priority, "reason": reason,
            "status": TASK_STATUS[task.status.value], "assigneeId": task.assigned_to, "evidence": evidence_for(task),
            "createdAt": task.created_at, "updatedAt": task.updated_at, "warning": warning, "result": evidence.get("result")}


async def log_tasks(db, tasks, zone_id, actor_id=None):
    if not tasks:
        return
    await db.execute(text("LOCK TABLE change_log IN SHARE ROW EXCLUSIVE MODE"))
    await db.flush()
    cursor = await db.scalar(select(func.max(ChangeLog.cursor))) or 0
    for task in tasks:
        cursor += 1
        db.add(ChangeLog(zone_id=zone_id, cursor=cursor, table_name="tasks", record_id=task.id,
                         operation="UPDATE", changed_by=actor_id))
