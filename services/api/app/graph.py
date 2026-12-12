"""Versioned graph builder, review endpoints, and worker entry point."""
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

import networkx as nx
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import RegistrySessionLocal, get_registry_db
from app.errors import error_response
from app.live import append_event
from app.models import AccessPoint, Account, AccountRole, AuditLog, Entrance, GraphVersion, Structure, Trace, Zone
from app.security import require_reviewer, require_role
from app.walk_graph import build_trace_graph, snap

router = APIRouter(prefix="/graph", tags=["graph"])
require_graph_view = require_role(AccountRole.admin, AccountRole.reviewer, AccountRole.dispatcher)


class BuildRequest(BaseModel):
    zoneId: UUID
    mode: Literal["build", "copy"]
    baseVersionId: UUID | None = None


class EdgeRemoval(BaseModel):
    edgeIds: list[str] = Field(min_length=1)
    reason: str = Field(min_length=1, max_length=300)


class PublishRequest(BaseModel):
    confirmNewlyUnroutable: list[UUID] = Field(default_factory=list)


def summary(graph):
    metrics = graph.metrics or {}
    return {
        "id": graph.id, "zoneId": graph.zone_id, "number": graph.version_number, "status": graph.status,
        "baseVersionId": graph.base_version_id, "traceCount": graph.trace_count, "createdAt": graph.created_at,
        "publishedAt": graph.published_at, "removedEdgeIds": graph.removed_edge_ids,
        "failureReason": graph.failure_reason, "metrics": metrics,
        "fixesUsed": metrics.get("fixesUsed", 0),
        "fixesFilteredLowAccuracy": metrics.get("fixesFilteredLowAccuracy", 0),
        **({"createdBy": {"kind": "account", "id": graph.created_by}} if graph.created_by else {}),
    }


async def require_version(db, version_id, *, lock=False):
    graph = await db.get(GraphVersion, version_id, with_for_update=lock)
    if not graph:
        raise HTTPException(status_code=404, detail="Graph not found")
    return graph


def network_for(edges):
    network = nx.Graph()
    for edge in edges.values():
        network.add_edge(edge["source"], edge["target"], weight=edge["weight"])
    return network


def routable_entrances(graph):
    network = network_for(graph.edges)
    reachable = set()
    for value in graph.access_point_snaps.values():
        node = value.get("nodeId")
        if node in network and node not in reachable:
            reachable.update(nx.node_connected_component(network, node))
    return {UUID(key) for key, value in graph.entrance_snaps.items() if value.get("nodeId") in reachable}


async def recompute_snaps(db, graph):
    network = network_for(graph.edges)
    entrances = (await db.scalars(select(Entrance).join(Structure).where(Structure.zone_id == graph.zone_id))).all()
    gates = (await db.scalars(select(AccessPoint).where(AccessPoint.zone_id == graph.zone_id, AccessPoint.archived_at.is_(None)))).all()
    connected = {node: coordinates for node, coordinates in graph.nodes.items() if node in network}
    graph.entrance_snaps = {str(value.id): snap(connected, value.location) for value in entrances}
    graph.access_point_snaps = {str(value.id): snap(connected, value.location) for value in gates}
    graph.metrics = {
        **(graph.metrics or {}), "nodeCount": len(connected), "edgeCount": len(graph.edges),
        "components": nx.number_connected_components(network), "routableEntrances": len(routable_entrances(graph)),
    }


async def process_pending_graph():
    async with RegistrySessionLocal.begin() as db:
        graph = await db.scalar(select(GraphVersion).where(GraphVersion.status == "building")
                                .order_by(GraphVersion.created_at).limit(1).with_for_update(skip_locked=True))
        if graph is None:
            return
        try:
            async with db.begin_nested():
                zone = await db.get(Zone, graph.zone_id)
                traces = (await db.scalars(select(Trace).where(Trace.zone_id == graph.zone_id)
                                           .order_by(Trace.id))).all()
                graph.nodes, graph.edges, graph.metrics = build_trace_graph(traces, zone.boundary)
                graph.trace_count = sum(trace.complete and trace.purpose == "walk" for trace in traces)
                graph.status = "draft" if graph.edges else "failed"
                graph.failure_reason = None if graph.edges else "No contiguous walkable segments."
                await recompute_snaps(db, graph)
        except (ValueError, KeyError, TypeError):
            await db.refresh(graph)
            graph.status = "failed"
            graph.failure_reason = "The walk geometry could not be processed."
        await append_event(db, "graph.build_finished", {"versionId": str(graph.id), "status": graph.status})


@router.get("/status")
async def status(zone_id: UUID = Query(alias="zoneId"), db: AsyncSession = Depends(get_registry_db),
                 account: Account = Depends(require_graph_view)):
    graphs = (await db.scalars(select(GraphVersion).where(GraphVersion.zone_id == zone_id)
                               .order_by(GraphVersion.version_number.desc()))).all()
    published = next((g for g in graphs if g.status == "published"), None)
    draft = next((g for g in graphs if g.status == "draft"), None)
    latest_build = next((g for g in graphs if g.status in {"draft", "published", "superseded", "failed"}), None)
    count = select(func.count(Trace.id)).where(Trace.zone_id == zone_id, Trace.complete, Trace.purpose == "walk")
    if latest_build:
        count = count.where(Trace.created_at > latest_build.created_at)
    return {
        "zoneId": zone_id, "published": summary(published) if published else None,
        "latestDraft": summary(draft) if draft else None,
        "newTracesSinceLastBuild": await db.scalar(count),
        "buildInProgress": any(graph.status == "building" for graph in graphs),
    }


@router.get("/versions")
async def versions(
    zone_id: UUID = Query(alias="zoneId"), cursor: int | None = Query(None, ge=1),
    limit: int = Query(100, ge=1, le=500), db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_reviewer),
):
    query = select(GraphVersion).where(GraphVersion.zone_id == zone_id)
    if cursor is not None:
        query = query.where(GraphVersion.version_number < cursor)
    graphs = (await db.scalars(query.order_by(GraphVersion.version_number.desc()).limit(limit + 1))).all()
    return {"data": [summary(graph) for graph in graphs[:limit]],
            "nextCursor": str(graphs[limit - 1].version_number) if len(graphs) > limit else None}


@router.post("/versions", status_code=202)
async def new_version(request: BuildRequest, db: AsyncSession = Depends(get_registry_db),
                      account: Account = Depends(require_reviewer)):
    if not await db.get(Zone, request.zoneId, with_for_update=True):
        raise HTTPException(status_code=404, detail="Zone not found")
    existing = await db.scalar(select(GraphVersion.id).where(
        GraphVersion.zone_id == request.zoneId, GraphVersion.status == "building",
    ).limit(1))
    if existing:
        return error_response("GRAPH_BUILD_IN_PROGRESS", status_code=409)
    last = await db.scalar(select(func.max(GraphVersion.version_number)).where(GraphVersion.zone_id == request.zoneId))
    graph = GraphVersion(zone_id=request.zoneId, version_number=(last or 0) + 1, status="building",
                         created_by=account.id, nodes={}, edges={}, entrance_snaps={}, access_point_snaps={})
    if request.mode == "copy":
        if request.baseVersionId is None:
            return error_response("VALIDATION_ERROR", status_code=422)
        base = await require_version(db, request.baseVersionId)
        if base.zone_id != request.zoneId or base.status not in {"draft", "published", "superseded"}:
            return error_response("GRAPH_NOT_DRAFT", status_code=409)
        graph.status = "draft"
        graph.base_version_id = base.id
        graph.nodes, graph.edges, graph.trace_count = base.nodes, base.edges, base.trace_count
        graph.metrics = base.metrics
        graph.removed_edge_ids = list(base.removed_edge_ids)
        await recompute_snaps(db, graph)
    db.add(graph)
    await db.commit()
    return summary(graph)


@router.get("/versions/{version_id}")
async def get_version(version_id: UUID, db: AsyncSession = Depends(get_registry_db),
                      account: Account = Depends(require_reviewer)):
    return summary(await require_version(db, version_id))


@router.get("/versions/{version_id}/edges")
async def get_edges(version_id: UUID, db: AsyncSession = Depends(get_registry_db),
                    account: Account = Depends(require_graph_view)):
    graph = await require_version(db, version_id)
    features = []
    for edge_id, edge in graph.edges.items():
        a, b = graph.nodes[edge["source"]], graph.nodes[edge["target"]]
        features.append({
            "type": "Feature", "id": edge_id,
            "geometry": {"type": "LineString", "coordinates": [[a["lon"], a["lat"]], [b["lon"], b["lat"]]]},
            "properties": {"lengthM": edge["weight"], "supportCount": len(edge.get("traceIds", [])),
                           "provenance": "trace_backbone"},
        })
    return JSONResponse({"type": "FeatureCollection", "features": features}, media_type="application/geo+json")


@router.get("/versions/{version_id}/snaps")
async def get_snaps(version_id: UUID, db: AsyncSession = Depends(get_registry_db),
                    account: Account = Depends(require_reviewer)):
    graph = await require_version(db, version_id)
    reachable = routable_entrances(graph)
    return [
        {"targetType": kind, "targetId": key, "nodeId": value.get("nodeId"),
         "distanceM": value.get("distance"), "routable": UUID(key) in reachable if kind == "entrance" else bool(value.get("nodeId"))}
        for kind, values in (("entrance", graph.entrance_snaps), ("access_point", graph.access_point_snaps))
        for key, value in values.items()
    ]


@router.post("/versions/{version_id}/edge-removals")
async def remove_edges(version_id: UUID, request: EdgeRemoval, db: AsyncSession = Depends(get_registry_db),
                       account: Account = Depends(require_reviewer)):
    graph = await require_version(db, version_id, lock=True)
    if graph.status != "draft":
        return error_response("GRAPH_NOT_DRAFT", status_code=409)
    removed = set(request.edgeIds)
    if not removed <= graph.edges.keys():
        return error_response("NOT_FOUND", status_code=404)
    graph.edges = {key: edge for key, edge in graph.edges.items() if key not in removed}
    graph.removed_edge_ids = sorted(set(graph.removed_edge_ids) | removed)
    await recompute_snaps(db, graph)
    db.add(AuditLog(account_id=account.id, action="graph.remove_edges", target_type="graph_version",
                    target_id=graph.id, details={"edgeIds": sorted(removed), "reason": request.reason}))
    await db.commit()
    return summary(graph)


@router.post("/versions/{version_id}/publish")
async def publish(version_id: UUID, request: PublishRequest, db: AsyncSession = Depends(get_registry_db),
                  account: Account = Depends(require_reviewer)):
    graph = await require_version(db, version_id)
    await db.get(Zone, graph.zone_id, with_for_update=True)
    await db.refresh(graph, with_for_update=True)
    if graph.status != "draft":
        return error_response("GRAPH_NOT_DRAFT", status_code=409)
    previous = await db.scalar(select(GraphVersion).where(
        GraphVersion.zone_id == graph.zone_id, GraphVersion.status == "published",
    ).with_for_update())
    if previous:
        lost = routable_entrances(previous) - routable_entrances(graph)
        if lost != set(request.confirmNewlyUnroutable):
            return error_response("PUBLISH_NEEDS_CONFIRMATION",
                                  details={"newlyUnroutable": sorted(str(item) for item in lost)}, status_code=409)
        previous.status = "superseded"
    graph.status = "published"
    graph.published_at = datetime.now(timezone.utc)
    db.add(AuditLog(account_id=account.id, action="graph.publish", target_type="graph_version",
                    target_id=graph.id, details={}))
    await append_event(db, "graph.published", {"versionId": str(graph.id), "status": "published"})
    await db.commit()
    return summary(graph)
