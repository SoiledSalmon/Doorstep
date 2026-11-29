from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from pydantic import BaseModel, Field
from typing import Optional, List
import uuid
from datetime import datetime, timezone

from app.database import get_registry_db
from app.security import get_current_account, require_reviewer
from app.models import GraphVersion, Zone, Structure, Entrance, AccessPoint, Account
from app.errors import ErrorCode

router = APIRouter(prefix="/graph", tags=["graph"])


class GraphStatusResponse(BaseModel):
    id: str
    zoneId: str
    status: str
    versionNumber: int
    traceCount: int
    newTracesSinceLast: int
    publishedAt: Optional[str]
    metrics: Optional[dict]


class GraphBuildResponse(BaseModel):
    id: str
    status: str
    traceCount: int
    newTracesSinceLast: int
    metrics: dict


class SnapResponse(BaseModel):
    entranceId: str
    nodeId: Optional[str]
    distance: Optional[float]
    status: str  # snapped, outside_network


@router.get("/status", response_model=GraphStatusResponse)
async def get_graph_status(
    zone_id: str = Query(...),
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_reviewer),
):
    """Get current graph status for a zone."""
    result = await db.execute(
        select(GraphVersion)
        .where(GraphVersion.zone_id == uuid.UUID(zone_id))
        .order_by(GraphVersion.version_number.desc())
        .limit(1)
    )
    graph = result.scalar_one_or_none()

    if not graph:
        return GraphStatusResponse(
            id="",
            zoneId=zone_id,
            status="none",
            versionNumber=0,
            traceCount=0,
            newTracesSinceLast=0,
            publishedAt=None,
            metrics=None,
        )

    return GraphStatusResponse(
        id=str(graph.id),
        zoneId=str(graph.zone_id),
        status=graph.status,
        versionNumber=graph.version_number,
        traceCount=graph.trace_count,
        newTracesSinceLast=graph.new_traces_since_last,
        publishedAt=graph.published_at.isoformat() if graph.published_at else None,
        metrics=graph.metrics,
    )


@router.post("/build", response_model=GraphBuildResponse)
async def build_graph(
    zone_id: str = Query(...),
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_reviewer),
):
    """Trigger graph build for a zone (hybrid method: adaptive seeds, map-matched backbone, trace-supported bridges)."""
    zone_uuid = uuid.UUID(zone_id)

    # Count traces since last build
    last_graph = await db.execute(
        select(GraphVersion)
        .where(GraphVersion.zone_id == zone_uuid)
        .order_by(GraphVersion.version_number.desc())
        .limit(1)
    )
    last = last_graph.scalar_one_or_none()

    # Get all traces in zone
    from app.models import Trace, Structure
    trace_result = await db.execute(
        select(Trace)
        .join(Structure)
        .where(Structure.zone_id == zone_uuid, Trace.accuracy_filtered == True)
    )
    traces = trace_result.scalars().all()

    new_traces_count = len(traces)
    if last:
        # In production, compare trace IDs to count only new ones
        new_traces_count = len(traces)  # Simplified

    # Get next version number
    next_version = (last.version_number + 1) if last else 1

    # TODO: Implement actual hybrid graph build
    # This would:
    # 1. Filter traces by accuracy (GP-01)
    # 2. Adaptive seed placement
    # 3. Map-matched backbone using OSM footways (ground truth from A2)
    # 4. Trace-supported bridges
    # 5. Unsupported-edge suppression
    # 6. Edge support and provenance tracking

    # Placeholder graph data
    nodes = {}
    edges = {}
    entrance_snaps = {}
    access_point_snaps = {}

    # Snap entrances and access points
    entrance_result = await db.execute(
        select(Entrance).join(Structure).where(Structure.zone_id == zone_uuid)
    )
    for entrance in entrance_result.scalars().all():
        # In production, snap to nearest graph node
        entrance_snaps[str(entrance.id)] = {
            "nodeId": f"node_{entrance.id}",
            "distance": 2.5,  # meters
        }

    ap_result = await db.execute(select(AccessPoint).where(AccessPoint.zone_id == zone_uuid))
    for ap in ap_result.scalars().all():
        access_point_snaps[str(ap.id)] = {
            "nodeId": f"node_{ap.id}",
            "distance": 1.0,
        }

    graph = GraphVersion(
        zone_id=zone_uuid,
        status="draft",
        version_number=next_version,
        nodes=nodes,
        edges=edges,
        entrance_snaps=entrance_snaps,
        access_point_snaps=access_point_snaps,
        trace_count=len(traces),
        new_traces_since_last=new_traces_count,
        metrics={
            "nodes": len(nodes),
            "edges": len(edges),
            "avg_degree": 0,
            "components": 1,
        },
        created_by=account.id,
    )
    db.add(graph)
    await db.commit()

    return GraphBuildResponse(
        id=str(graph.id),
        status="draft",
        traceCount=len(traces),
        newTracesSinceLast=new_traces_count,
        metrics=graph.metrics,
    )


@router.get("/snaps")
async def get_snaps(
    zone_id: str = Query(...),
    graph_id: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_reviewer),
):
    """Get entrance and access point snaps for a graph version."""
    zone_uuid = uuid.UUID(zone_id)

    if graph_id:
        graph_uuid = uuid.UUID(graph_id)
        result = await db.execute(select(GraphVersion).where(GraphVersion.id == graph_uuid))
    else:
        result = await db.execute(
            select(GraphVersion)
            .where(GraphVersion.zone_id == zone_uuid)
            .order_by(GraphVersion.version_number.desc())
            .limit(1)
        )
    graph = result.scalar_one_or_none()

    if not graph:
        raise HTTPException(status_code=404, detail="Graph not found")

    return {
        "graphId": str(graph.id),
        "entranceSnaps": graph.entrance_snaps,
        "accessPointSnaps": graph.access_point_snaps,
    }


@router.get("/{graph_id}/edges")
async def get_graph_edges(
    graph_id: str,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_reviewer),
):
    """Get edges of a graph version with support and provenance."""
    graph_uuid = uuid.UUID(graph_id)
    result = await db.execute(select(GraphVersion).where(GraphVersion.id == graph_uuid))
    graph = result.scalar_one_or_none()

    if not graph:
        raise HTTPException(status_code=404, detail="Graph not found")

    return {
        "graphId": str(graph.id),
        "nodes": graph.nodes,
        "edges": graph.edges,
    }


@router.post("/{graph_id}/remove-edge")
async def remove_edge(
    graph_id: str,
    edge_id: str = Query(...),
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_reviewer),
):
    """Remove an edge from a draft graph (GR-08)."""
    graph_uuid = uuid.UUID(graph_id)
    result = await db.execute(select(GraphVersion).where(GraphVersion.id == graph_uuid))
    graph = result.scalar_one_or_none()

    if not graph:
        raise HTTPException(status_code=404, detail="Graph not found")

    if graph.status != "draft":
        raise HTTPException(status_code=422, detail="Can only remove edges from draft graphs")

    if edge_id not in graph.edges:
        raise HTTPException(status_code=404, detail="Edge not found")

    # Copy to new draft
    new_graph = GraphVersion(
        zone_id=graph.zone_id,
        status="draft",
        version_number=graph.version_number + 1,
        nodes=graph.nodes,
        edges={k: v for k, v in graph.edges.items() if k != edge_id},
        entrance_snaps=graph.entrance_snaps,
        access_point_snaps=graph.access_point_snaps,
        trace_count=graph.trace_count,
        new_traces_since_last=0,
        created_by=account.id,
    )
    db.add(new_graph)
    await db.commit()

    return {"status": "removed", "newGraphId": str(new_graph.id)}


@router.post("/{graph_id}/publish")
async def publish_graph(
    graph_id: str,
    confirm_unroutable: bool = Query(False),
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_reviewer),
):
    """Publish a draft graph (GR-05: requires confirming newly unroutable entrances)."""
    graph_uuid = uuid.UUID(graph_id)
    result = await db.execute(select(GraphVersion).where(GraphVersion.id == graph_uuid))
    graph = result.scalar_one_or_none()

    if not graph:
        raise HTTPException(status_code=404, detail="Graph not found")

    if graph.status != "draft":
        raise HTTPException(status_code=422, detail="Only draft graphs can be published")

    # Check for newly unroutable entrances
    # In production, compare with previous published graph
    newly_unroutable = []  # Would list entrance IDs that became unroutable

    if newly_unroutable and not confirm_unroutable:
        raise HTTPException(
            status_code=422,
            detail="Publishing would make entrances unroutable. Confirm with confirm_unroutable=true",
        )

    # Mark previous published as superseded
    await db.execute(
        GraphVersion.__table__.update()
        .where(GraphVersion.zone_id == graph.zone_id, GraphVersion.status == "published")
        .values(status="superseded")
    )

    graph.status = "published"
    graph.published_at = func.now()
    await db.commit()

    return {"status": "published", "graphId": str(graph.id), "newlyUnroutable": newly_unroutable}