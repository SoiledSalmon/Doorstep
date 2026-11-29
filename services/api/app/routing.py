from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from pydantic import BaseModel, Field
from typing import Optional, List
import uuid
import heapq
from datetime import datetime, timezone

from app.database import get_registry_db
from app.security import get_current_account, require_dispatcher
from app.models import GraphVersion, Structure, Entrance, AccessPoint, Zone, Account
from app.errors import ErrorCode, error_response

router = APIRouter(prefix="/routing", tags=["routing"])


class RouteRequest(BaseModel):
    code: Optional[str] = None
    structureId: Optional[str] = None
    accessPointId: Optional[str] = None
    origin: Optional[dict] = None  # {lat, lon} for manual origin


class RouteResponse(BaseModel):
    route: Optional[List[dict]] = None  # List of {lat, lon} points
    distanceMeters: Optional[float] = None
    durationSeconds: Optional[int] = None
    graphVersion: str
    warnings: List[str] = []
    refusal: Optional[str] = None  # OUTSIDE_NETWORK, NO_ROUTE, NO_GRAPH_PUBLISHED, ORIGIN_INVALID
    refusalDetails: Optional[dict] = None


class RoutePinResponse(BaseModel):
    structureId: str
    code: str
    graphVersion: str
    newerGraphAvailable: bool


# Simple A* routing on graph
def a_star_route(nodes: dict, edges: dict, start_node: str, goal_node: str) -> Optional[List[str]]:
    """A* search on graph. Returns list of node IDs."""
    if start_node not in nodes or goal_node not in nodes:
        return None

    def heuristic(node_id: str) -> float:
        n = nodes[node_id]
        g = nodes[goal_node]
        # Euclidean distance in lat/lon (approximate)
        return ((n["lat"] - g["lat"]) ** 2 + (n["lon"] - g["lon"]) ** 2) ** 0.5 * 111000  # rough meters

    open_set = [(heuristic(start_node), 0, start_node, [start_node])]
    visited = set()

    while open_set:
        _, cost, current, path = heapq.heappop(open_set)

        if current == goal_node:
            return path

        if current in visited:
            continue
        visited.add(current)

        for edge_id, edge in edges.items():
            if edge["source"] == current and edge["target"] not in visited:
                new_cost = cost + edge.get("weight", 1.0)
                heapq.heappush(open_set, (new_cost + heuristic(edge["target"]), new_cost, edge["target"], path + [edge["target"]]))
            elif edge["target"] == current and edge["source"] not in visited:
                new_cost = cost + edge.get("weight", 1.0)
                heapq.heappush(open_set, (new_cost + heuristic(edge["source"]), new_cost, edge["source"], path + [edge["source"]]))

    return None


@router.post("/route", response_model=RouteResponse)
async def compute_route(
    request: RouteRequest,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_dispatcher),
):
    """Compute route from access point to structure entrance (GR-01 through GR-07)."""
    # Determine target
    target_entrance_id = None
    target_structure = None

    if request.code:
        # Look up by code (with normalization)
        from app.code_module import normalize_code
        normalized, _, error = normalize_code(request.code)
        if error:
            return RouteResponse(refusal="CODE_FORMAT_INVALID", refusalDetails={"error": error})

        struct_result = await db.execute(
            select(Structure).where(Structure.code == normalized, Structure.status != "retired")
        )
        target_structure = struct_result.scalar_one_or_none()
        if not target_structure:
            return RouteResponse(refusal="CODE_NOT_FOUND", refusalDetails={"code": normalized})

    elif request.structureId:
        struct_result = await db.execute(select(Structure).where(Structure.id == uuid.UUID(request.structureId)))
        target_structure = struct_result.scalar_one_or_none()
        if not target_structure:
            return RouteResponse(refusal="STRUCTURE_NOT_FOUND")

    if not target_structure:
        return RouteResponse(refusal="NO_TARGET")

    # Get latest published graph for the zone
    graph_result = await db.execute(
        select(GraphVersion)
        .where(GraphVersion.zone_id == target_structure.zone_id, GraphVersion.status == "published")
        .order_by(GraphVersion.version_number.desc())
        .limit(1)
    )
    graph = graph_result.scalar_one_or_none()

    if not graph:
        return RouteResponse(refusal="NO_GRAPH_PUBLISHED", refusalDetails={"zoneId": str(target_structure.zone_id)})

    # Check for newer graph
    newer_graph = await db.execute(
        select(GraphVersion)
        .where(GraphVersion.zone_id == target_structure.zone_id, GraphVersion.version_number > graph.version_number)
        .limit(1)
    )
    newer_available = newer_graph.scalar_one_or_none() is not None

    # Get primary entrance
    entrance_result = await db.execute(
        select(Entrance).where(Entrance.structure_id == target_structure.id, Entrance.is_primary == True)
    )
    primary_entrance = entrance_result.scalar_one_or_none()

    if not primary_entrance:
        # GR-02: No entrance recorded - route to centroid
        entrance_snap = graph.entrance_snaps.get(str(target_structure.id))
        if not entrance_snap:
            return RouteResponse(
                refusal="OUTSIDE_NETWORK",
                refusalDetails={"reason": "no_entrance", "distance": None},
            )

    target_node = graph.entrance_snaps.get(str(primary_entrance.id)) if primary_entrance else entrance_snap
    if not target_node or not target_node.get("nodeId"):
        return RouteResponse(
            refusal="OUTSIDE_NETWORK",
            refusalDetails={"reason": "entrance_not_snapped", "distance": target_node.get("distance") if target_node else None},
        )

    # Determine origin
    origin_node = None
    if request.accessPointId:
        ap_result = await db.execute(select(AccessPoint).where(AccessPoint.id == uuid.UUID(request.accessPointId)))
        ap = ap_result.scalar_one_or_none()
        if not ap:
            return RouteResponse(refusal="ORIGIN_INVALID", refusalDetails={"error": "access_point_not_found"})

        ap_snap = graph.access_point_snaps.get(str(ap.id))
        if not ap_snap or not ap_snap.get("nodeId"):
            return RouteResponse(refusal="ORIGIN_INVALID", refusalDetails={"error": "access_point_not_snapped"})
        origin_node = ap_snap["nodeId"]

    elif request.origin:
        # Find nearest node to origin
        # Simplified: would need spatial index
        pass

    else:
        # GR-07: Default to nearest access point
        ap_result = await db.execute(select(AccessPoint).where(AccessPoint.zone_id == target_structure.zone_id))
        nearest_ap = None
        min_dist = float('inf')

        for ap in ap_result.scalars().all():
            ap_snap = graph.access_point_snaps.get(str(ap.id))
            if ap_snap and ap_snap.get("nodeId"):
                # Calculate distance
                pass  # Would compute actual distance

        if nearest_ap:
            ap_snap = graph.access_point_snaps.get(str(nearest_ap.id))
            origin_node = ap_snap["nodeId"]

    if not origin_node:
        return RouteResponse(refusal="ORIGIN_INVALID", refusalDetails={"error": "no_valid_origin"})

    # Run A* routing
    node_path = a_star_route(graph.nodes, graph.edges, origin_node, target_node["nodeId"])

    if not node_path:
        # GR-03: Disconnected graph
        return RouteResponse(
            refusal="NO_ROUTE",
            refusalDetails={"nearestReachableNode": target_node["nodeId"]},
        )

    # Convert node path to coordinates
    route_coords = [[graph.nodes[n]["lon"], graph.nodes[n]["lat"]] for n in node_path]

    # Calculate distance and duration
    distance = 0.0
    for i in range(len(node_path) - 1):
        edge_id = f"{node_path[i]}-{node_path[i+1]}"
        if edge_id in graph.edges:
            distance += graph.edges[edge_id].get("length", 0)

    return RouteResponse(
        route=route_coords,
        distanceMeters=round(distance, 1),
        durationSeconds=int(distance / 1.4),  # ~1.4 m/s walking speed
        graphVersion=str(graph.id),
        warnings=["approximate"] if not primary_entrance else [],
        newerGraphAvailable=newer_available,
    )


@router.get("/pin", response_model=RoutePinResponse)
async def pin_route_version(
    code: str = Query(...),
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_dispatcher),
):
    """Get the graph version a route was pinned to (GR-04)."""
    from app.code_module import normalize_code
    normalized, _, error = normalize_code(code)
    if error:
        raise HTTPException(status_code=422, detail=error)

    struct_result = await db.execute(select(Structure).where(Structure.code == normalized))
    structure = struct_result.scalar_one_or_none()
    if not structure:
        raise HTTPException(status_code=404, detail="Structure not found")

    graph_result = await db.execute(
        select(GraphVersion)
        .where(GraphVersion.zone_id == structure.zone_id, GraphVersion.status == "published")
        .order_by(GraphVersion.version_number.desc())
        .limit(1)
    )
    graph = graph_result.scalar_one_or_none()

    newer_graph = await db.execute(
        select(GraphVersion)
        .where(GraphVersion.zone_id == structure.zone_id, GraphVersion.version_number > (graph.version_number if graph else 0))
        .limit(1)
    )

    return RoutePinResponse(
        structureId=str(structure.id),
        code=normalized,
        graphVersion=str(graph.id) if graph else "none",
        newerGraphAvailable=newer_graph.scalar_one_or_none() is not None,
    )