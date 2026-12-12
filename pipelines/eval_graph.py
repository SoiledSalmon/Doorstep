"""Generate repeatable synthetic walks and evaluate the trace-backed graph.

Use the API's Python environment with services/api on PYTHONPATH. Input is a
zone Polygon and a FeatureCollection of hand-checked pedestrian LineStrings.
"""
from argparse import ArgumentParser, FileType
from datetime import datetime, timedelta, timezone
import json
import math
from random import Random
from types import SimpleNamespace
from uuid import UUID, uuid5

from networkx import has_path
from shapely.geometry import LineString, Point, shape
from shapely.ops import transform, unary_union

from app.graph import network_for
from app.walk_graph import build_trace_graph, snap


def interpolate(line, step=3):
    count = max(1, math.ceil(line.length / step))
    return [line.interpolate(index / count, normalized=True) for index in range(count + 1)]


def evaluate(zone, lines, zone_id, seed, attempts):
    random = Random(seed)
    project_x = 111_000 * math.cos(math.radians(zone.centroid.y))
    project_y = 111_000
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    reference = [transform(lambda x, y, z=None: (x * project_x, y * project_y), line) for line in lines]
    traces = []
    for index, line in enumerate(reference):
        for attempt in range(attempts):
            key = uuid5(zone_id, f"eval:{seed}:{index}:{attempt}")
            fixes = []
            for offset, point in enumerate(interpolate(line)):
                weak = random.random() < 0.04
                drift = 12 if weak else 0.65
                fixes.append({"lon": (point.x + random.gauss(0, drift)) / project_x,
                              "lat": (point.y + random.gauss(0, drift)) / project_y,
                              "accuracyM": 35 if weak else 4,
                              "capturedAt": (start + timedelta(seconds=3 * offset)).isoformat()})
            traces.append(SimpleNamespace(id=key, complete=True, purpose="walk", fixes=fixes, gaps=[]))
    nodes, edges, counts = build_trace_graph(traces, zone.__geo_interface__)
    network = network_for(edges)
    expected = unary_union(reference)
    measured = []
    for edge in edges.values():
        coordinates = [nodes[edge[key]] for key in ("source", "target")]
        measured.append(LineString([(node["lon"] * project_x, node["lat"] * project_y) for node in coordinates]))
    corridor = expected.buffer(4)
    expected_length = expected.length
    measured_length = sum(line.length for line in measured)
    supported_length = sum(line.intersection(corridor).length for line in measured)
    coverage = expected.intersection(unary_union(measured).buffer(4)).length if measured else 0
    routes = 0
    for line in lines:
        start_node, end_node = [snap(nodes, Point(*point).__geo_interface__)["nodeId"] for point in (line.coords[0], line.coords[-1])]
        routes += int(start_node in network and end_node in network and has_path(network, start_node, end_node))
    report = {"edgePrecision": supported_length / measured_length if measured_length else 0,
              "edgeRecall": coverage / expected_length if expected_length else 0,
              "spuriousEdges": sum(not corridor.covers(line) for line in measured), "usableRouteRate": routes / len(lines),
              "edges": len(edges), **counts}
    payloads = [{"traceId": str(trace.id), "zoneId": str(zone_id), "purpose": trace.purpose,
                 "complete": trace.complete, "startedAt": trace.fixes[0]["capturedAt"], "endedAt": trace.fixes[-1]["capturedAt"],
                 "fixes": trace.fixes, "gaps": trace.gaps} for trace in traces]
    return report, payloads


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("boundary", type=FileType(encoding="utf-8"))
    parser.add_argument("footpaths", type=FileType(encoding="utf-8"))
    parser.add_argument("zone_id", type=UUID)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--walks-per-path", type=int, default=3)
    parser.add_argument("--payloads-out", type=FileType("w", encoding="utf-8"))
    args = parser.parse_args()
    zone = shape(json.load(args.boundary))
    lines = [shape(feature["geometry"]) for feature in json.load(args.footpaths)["features"]]
    if (zone.geom_type != "Polygon" or not zone.is_valid or not lines or args.walks_per_path < 1
            or any(line.geom_type != "LineString" or line.length == 0 or not zone.covers(line) for line in lines)):
        parser.error("Use nonempty pedestrian lines within the zone polygon and a positive walk count.")
    report, payloads = evaluate(zone, lines, args.zone_id, args.seed, args.walks_per_path)
    if args.payloads_out:
        json.dump(payloads, args.payloads_out, indent=2)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
