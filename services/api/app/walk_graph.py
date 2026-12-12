"""Build a pedestrian graph from observed, contiguous GPS segments."""
from collections import defaultdict
from datetime import datetime
from math import floor, cos, radians

from shapely.geometry import Point, shape

from app.code_module import haversine_distance

ACCURACY_M = 20
SNAP_M = 20
CLUSTER_M = 3
GPS_GAP_S = 15
MAX_STEP_M = 30


def meters(a, b):
    return haversine_distance(a[1], a[0], b[1], b[0])


def timestamp(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else None
    except (AttributeError, TypeError, ValueError):
        return None


def build_trace_graph(traces, boundary):
    zone = shape(boundary)
    lon_scale = 111_000 * cos(radians(zone.centroid.y))
    nodes, edges = {}, {}
    buckets = defaultdict(list)
    accepted = filtered = 0

    def node_for(point):
        x, y = floor(point[0] * lon_scale / CLUSTER_M), floor(point[1] * 111_000 / CLUSTER_M)
        candidates = [
            (meters(point, (nodes[node]["lon"], nodes[node]["lat"])), node)
            for dx in (-1, 0, 1) for dy in (-1, 0, 1)
            for node in buckets[x + dx, y + dy]
        ]
        best = min(candidates, default=(float("inf"), ""))
        if best[0] <= CLUSTER_M:
            return best[1]
        node = str(len(nodes) + 1)
        nodes[node] = {"lon": point[0], "lat": point[1]}
        buckets[x, y].append(node)
        return node

    for trace in traces:
        if not trace.complete or trace.purpose != "walk":
            continue
        gaps = [(timestamp(gap.get("from")), timestamp(gap.get("to"))) for gap in trace.gaps]
        earlier = None
        for fix in trace.fixes:
            t = timestamp(fix.get("capturedAt") or fix.get("timestamp"))
            accuracy = fix.get("accuracyM", fix.get("accuracy"))
            if t is None or accuracy is None or not 0 <= accuracy <= ACCURACY_M:
                filtered += 1
                earlier = None
                continue
            point = (fix["lon"], fix["lat"])
            if not zone.covers(Point(*point)):
                earlier = None
                continue
            accepted += 1
            current = node_for(point)
            if earlier:
                previous, previous_point, previous_time = earlier
                elapsed = (t - previous_time).total_seconds()
                gap = any(start and end and start < t and end > previous_time for start, end in gaps)
                if previous != current and 0 < elapsed <= GPS_GAP_S and not gap and meters(point, previous_point) <= MAX_STEP_M:
                    source, target = sorted((previous, current))
                    edge = edges.setdefault(f"{source}:{target}", {
                        "source": source, "target": target, "weight": meters(
                            (nodes[source]["lon"], nodes[source]["lat"]),
                            (nodes[target]["lon"], nodes[target]["lat"]),
                        ), "traceIds": [],
                    })
                    if str(trace.id) not in edge["traceIds"]:
                        edge["traceIds"].append(str(trace.id))
            earlier = (current, point, t)

    connected = {edge[endpoint] for edge in edges.values() for endpoint in ("source", "target")}
    nodes = {key: node for key, node in nodes.items() if key in connected}
    return nodes, edges, {"fixesUsed": accepted, "fixesFilteredLowAccuracy": filtered}


def snap(nodes, location):
    point = tuple(location["coordinates"])
    nearest = min(
        ((meters(point, (node["lon"], node["lat"])), node_id) for node_id, node in nodes.items()),
        default=(None, None),
    )
    distance, node_id = nearest
    return {"nodeId": node_id if distance is not None and distance <= SNAP_M else None, "distance": distance}
