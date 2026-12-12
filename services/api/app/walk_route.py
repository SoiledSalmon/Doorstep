"""Routes over published pedestrian evidence, with explicit refusal states."""
from datetime import datetime, timezone
from uuid import UUID, uuid5

import networkx as nx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_registry_db
from app.errors import error_response
from app.dispatch import Intent, lock_error, note_event, records
from app.graph import network_for, require_graph_view
from app.models import AccessPoint, Account, Entrance, GraphVersion, Incident, IncidentStatus, Structure, StructureStatus, Task, TaskPriority, TaskStatus, Unit
from app.walk_graph import SNAP_M, meters, snap

router = APIRouter(tags=["graph"])


class Target(BaseModel):
    model_config = ConfigDict(extra="forbid")
    structureId: UUID | None = None
    entranceId: UUID | None = None
    unitId: UUID | None = None

    @model_validator(mode="after")
    def exactly_one(self):
        if sum(value is not None for value in (self.structureId, self.entranceId, self.unitId)) != 1:
            raise ValueError("Select one route target")
        return self


class RequestRoute(BaseModel):
    target: Target
    originAccessPointId: UUID | None = None
    graphVersionId: UUID | None = None
    incidentId: UUID | None = None


def point(coordinates):
    return {"type": "Point", "coordinates": coordinates}


def route_error(code, details=None):
    return error_response(code, details=details, status_code=422)


async def target_records(db, target):
    unit = await db.get(Unit, target.unitId) if target.unitId else None
    if target.unitId and (unit is None or unit.status != "active"):
        raise HTTPException(status_code=404)
    requested_entrance = target.entranceId or (unit.entrance_id if unit else None)
    entrance = await db.get(Entrance, requested_entrance) if requested_entrance else None
    if requested_entrance and not entrance:
        raise HTTPException(status_code=404)
    structure_id = target.structureId or (unit.structure_id if unit else entrance.structure_id)
    structure = await db.get(Structure, structure_id)
    if structure is None or structure.status == StructureStatus.retired:
        raise HTTPException(status_code=404)
    if entrance is None:
        entrance = await db.scalar(select(Entrance).where(
            Entrance.structure_id == structure.id, Entrance.is_primary.is_(True),
        ).order_by(Entrance.id).limit(1))
    return structure, entrance, unit


async def verification_task(db, structure, entrance):
    await db.get(Structure, structure.id, with_for_update=True)
    title = "Check unroutable entrance" if entrance else "Check building access"
    pending = await db.scalar(select(Task).where(
        Task.structure_id == structure.id, Task.title == title,
        Task.status.in_([TaskStatus.open, TaskStatus.assigned, TaskStatus.in_progress]),
    ).limit(1))
    if pending:
        return pending.id
    task = Task(structure_id=structure.id, title=title, priority=TaskPriority.P4,
                evidence={"entranceId": str(entrance.id)} if entrance else {})
    db.add(task)
    await db.flush()
    task_id = task.id
    return task_id


@router.post("/routes")
async def compute_route(request: RequestRoute, intent: Intent, db: AsyncSession = Depends(get_registry_db),
                        account: Account = Depends(require_graph_view)):
    incident = None
    route_id = uuid5(account.id, f"route:{request.incidentId}:{intent}")
    if request.incidentId:
        incident = await db.get(Incident, request.incidentId, with_for_update=True)
        if incident is None:
            raise HTTPException(status_code=404)
        error = lock_error(incident, account)
        if error:
            return error

    structure, entrance, unit = await target_records(db, request.target)
    if incident:
        incident_unit, incident_structure = await records(db, incident)
        if not incident_structure or incident_structure.id != structure.id:
            return route_error("INCIDENT_NOT_LOCATED")
        resolved_entrance = (incident.resolved_location or {}).get("entranceId")
        if resolved_entrance and (not entrance or str(entrance.id) != resolved_entrance):
            return route_error("INCIDENT_NOT_LOCATED")
        if incident_unit and unit and incident_unit.id != unit.id:
            return route_error("INCIDENT_NOT_LOCATED")
        if incident_unit and (not entrance or entrance.id != incident_unit.entrance_id) and incident_unit.entrance_id and not resolved_entrance:
            return route_error("INCIDENT_NOT_LOCATED")
        if incident.pinned_route and incident.pinned_route["id"] == str(route_id):
            replay = incident.pinned_route
            expected = request.model_dump(mode="json")
            if (incident.resolved_location or {}).get("routeRequest") != expected:
                return error_response("IDEMPOTENCY_KEY_REUSED", status_code=422)
            return replay

    async def refused(code, details=None):
        if incident and not incident.pinned_route and code in {"OUTSIDE_NETWORK", "NO_GRAPH_PUBLISHED", "NO_ROUTE"}:
            incident.route_refusal = code
        await db.commit()
        return route_error(code, details)

    latest = await db.scalar(select(GraphVersion).where(
        GraphVersion.zone_id == structure.zone_id, GraphVersion.status == "published",
    ).order_by(GraphVersion.version_number.desc()).limit(1))
    graph = await db.get(GraphVersion, request.graphVersionId) if request.graphVersionId else latest
    if graph is None or graph.status not in {"published", "superseded"} or graph.zone_id != structure.zone_id:
        return await refused("NO_GRAPH_PUBLISHED")

    network = network_for(graph.edges)
    end = entrance.location if entrance else structure.centroid
    target_snap = graph.entrance_snaps.get(str(entrance.id), {}) if entrance else snap(graph.nodes, end)
    goal = target_snap.get("nodeId")
    warnings = [] if entrance else ["NO_ENTRANCE_MAPPED"]
    if entrance and structure.needs_verification:
        warnings.append("TARGET_ENTRANCE_UNVERIFIED")
    if goal not in network:
        task_id = await verification_task(db, structure, entrance)
        return await refused("OUTSIDE_NETWORK", {
            "distanceM": target_snap.get("distance"), "thresholdM": SNAP_M,
            "entranceId": str(entrance.id) if entrance else None, "taskId": str(task_id),
        })

    if request.originAccessPointId is not None:
        gate = await db.get(AccessPoint, request.originAccessPointId)
        if gate is None or gate.archived_at or gate.zone_id != structure.zone_id:
            return route_error("ORIGIN_INVALID")
    else:
        available = (await db.scalars(select(AccessPoint).where(AccessPoint.zone_id == structure.zone_id, AccessPoint.archived_at.is_(None)))).all()
        gate = min(available, key=lambda item: (meters(item.location["coordinates"], end["coordinates"]), str(item.id)), default=None)
        warnings.append("ORIGIN_DEFAULTED")
    start = graph.access_point_snaps.get(str(gate.id), {}).get("nodeId") if gate else None
    if start not in network:
        return route_error("ORIGIN_INVALID")

    def coordinates(node_id):
        node = graph.nodes[node_id]
        return [node["lon"], node["lat"]]

    try:
        path = nx.astar_path(network, start, goal, heuristic=lambda a, b: meters(coordinates(a), coordinates(b)))
    except nx.NetworkXNoPath:
        reachable = nx.node_connected_component(network, start)
        nearest = min(reachable, key=lambda node: meters(coordinates(node), end["coordinates"]))
        return await refused("NO_ROUTE", {"nearestReachable": point(coordinates(nearest))})

    newer = latest if latest and latest.version_number > graph.version_number else None
    if newer:
        warnings.append("NEWER_GRAPH_AVAILABLE")
    geometry = [coordinates(node) for node in path]
    if len(geometry) == 1:
        geometry.append(geometry[0])
    distance = sum(network[a][b]["weight"] for a, b in zip(path, path[1:]))
    steps = [{"instruction": f"Follow the recorded footpath from {gate.label}.",
              "distanceM": round(distance, 1), "at": point(geometry[0])},
             {"instruction": "Approach the mapped entrance." if entrance else "Approach the mapped building.",
              "distanceM": 0, "at": point(geometry[-1])}]
    result = {
        "id": route_id, "graphVersionId": graph.id, "graphVersionNumber": graph.version_number,
        "originAccessPointId": gate.id, "target": {
            "structureId": structure.id, "unitId": unit.id if unit else None,
            "entranceId": entrance.id if entrance else None, "endPoint": end,
        },
        "approximate": entrance is None, "warnings": warnings,
        "geometry": {"type": "LineString", "coordinates": geometry},
        "steps": steps, "distanceM": round(distance, 1), "estimatedWalkSeconds": round(distance / 1.3),
        "computedAt": datetime.now(timezone.utc), "newerGraphVersionId": newer.id if newer else None,
    }
    if incident:
        incident.pinned_route = jsonable_encoder(result)
        incident.route_refusal = None
        if not incident.resolved_location:
            incident.resolved_location = {
                "method": "sos_registered", "structureId": str(structure.id),
                "unitId": str(incident_unit.id) if incident_unit else None,
                "entranceId": str(entrance.id) if entrance else None,
                "point": end, "locatedAt": datetime.now(timezone.utc).isoformat(),
            }
        incident.resolved_location = {**incident.resolved_location, "routeRequest": request.model_dump(mode="json")}
        await note_event(db, incident, "routed", account)
        await db.commit()
    return result
