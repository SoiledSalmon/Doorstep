"""Import RVCE from OpenStreetMap via Doorstep's mapper and admin APIs.

Use --dry-run to inspect the selection without writing files or contacting
Doorstep. A normal run creates new captures even when the zone already exists.
Use --rebuild to publish a graph from previously submitted traces.
Use --traces-only to submit roads to the existing zone and publish a new graph.
"""

import argparse
import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parent
CACHE = SCRIPTS / ".cache" / "rvce-osm.json"
ZONE = "RVCE campus"
CAMPUS = 55685638
HIGHWAYS = {"footway", "path", "steps", "pedestrian"}
ROADS = {"service", "residential", "unclassified", "track", "living_street", "cycleway"}
OVERPASS = "https://overpass-api.de/api/interpreter"
QUERY = """[out:json][timeout:120];
(
  way(55685638);
  way["building"](around:700,12.9234,77.5011);
  way["highway"~"^(footway|path|steps|pedestrian)$"](around:700,12.9234,77.5011);
  way["highway"~"^(service|residential|unclassified|track|living_street|cycleway)$"](around:700,12.9234,77.5011);
  node["barrier"="gate"](around:700,12.9234,77.5011);
);
out geom;"""


def log(message):
    print(message, flush=True)


def fetch_osm():
    request = urllib.request.Request(
        OVERPASS, data=urllib.parse.urlencode({"data": QUERY}).encode(),
        headers={"User-Agent": "Doorstep-import/1.0",
                 "Content-Type": "application/x-www-form-urlencoded"},
    )
    for delay in (6, 12, 24, 48, 60, 60, None):
        try:
            with urllib.request.urlopen(request, timeout=150) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            reason = f"HTTP {error.code}"
            if error.code < 500 and error.code != 429:
                try:
                    json.load(error)
                except ValueError:
                    pass  # Overpass also serves HTML error pages on busy servers.
                else:
                    raise SystemExit(f"Overpass rejected the query ({reason})") from None
        except ValueError:
            reason = "non-JSON response"
        except OSError as error:
            reason = str(error)
        if delay is None:
            raise SystemExit(f"Overpass failed after 6 retries ({reason})")
        log(f"Overpass returned {reason}, retrying in {delay} s")
        time.sleep(delay)


def metres(a, b):
    dx = (b[0] - a[0]) * math.cos(math.radians((a[1] + b[1]) / 2))
    return 111_320 * math.hypot(dx, b[1] - a[1])


def close_ring(points):
    return points if points[-1] == points[0] else points + [points[0]]


def inside(point, ring):
    """Cast a ray east, counting points on the boundary as inside."""
    x, y = point
    odd = False
    for (ax, ay), (bx, by) in zip(ring, ring[1:]):
        cross = (bx - ax) * (y - ay) - (by - ay) * (x - ax)
        if cross == 0 and min(ax, bx) <= x <= max(ax, bx) and min(ay, by) <= y <= max(ay, by):
            return True
        if (ay > y) != (by > y) and (cross > 0) == (by > ay):
            odd = not odd
    return odd


def centroid(ring):
    # Shift to a local origin to avoid cancellation for small footprints.
    x0, y0 = ring[0]
    area = sx = sy = 0.0
    for a, b in zip(ring, ring[1:]):
        ax, ay = a[0] - x0, a[1] - y0
        bx, by = b[0] - x0, b[1] - y0
        cross = ax * by - bx * ay
        area += cross
        sx += (ax + bx) * cross
        sy += (ay + by) * cross
    if area:
        return x0 + sx / (3 * area), y0 + sy / (3 * area)
    return None


def footprint(ring):
    if len(ring) <= 120:
        return ring
    kept = [ring[0]]
    for p in ring[1:-1]:
        if metres(kept[-1], p) >= 1.5:
            kept.append(p)
    if metres(kept[-1], kept[0]) < 1.5:
        kept.pop()
    if len(kept) < 3:
        kept = ring[:-1]

    # If spacing alone is insufficient, drop the least significant bends.
    def triangle(i):
        a, b, c = kept[i - 1], kept[i], kept[(i + 1) % len(kept)]
        return abs((a[0] - b[0]) * (c[1] - b[1]) - (a[1] - b[1]) * (c[0] - b[0]))

    while len(kept) > 119:
        kept.pop(min(range(len(kept)), key=triangle))
    return close_ring(kept)


def geometry(way):
    return [(p["lon"], p["lat"]) for p in way.get("geometry", [])]


def select_osm(data):
    elements = data.get("elements", [])
    campus = next((e for e in elements if e["type"] == "way" and e["id"] == CAMPUS), None)
    if not campus or len(geometry(campus)) < 3:
        raise SystemExit(f"Missing campus way {CAMPUS} or its geometry in Overpass response. "
                         + data.get("remark", ""))
    if data.get("remark"):
        raise SystemExit(f"Incomplete Overpass response: {data['remark']}")
    ring = close_ring(geometry(campus))
    buildings, paths, roads, gates = [], [], [], []
    for element in elements:
        tags = element.get("tags", {})
        if element["type"] == "node" and tags.get("barrier") == "gate":
            p = element["lon"], element["lat"]
            if inside(p, ring):
                gates.append((p, tags.get("name")))
        if element["type"] != "way":
            continue
        points = geometry(element)
        if "building" in tags and len(points) >= 3:
            outline = close_ring(points)
            center = centroid(outline)
            if center and inside(center, ring):
                buildings.append((element["id"], tags.get("name"), footprint(outline), center))
        highway = tags.get("highway")
        if (highway in HIGHWAYS or highway in ROADS) and len(points) >= 2:
            if sum(inside(p, ring) for p in points) * 2 >= len(points):
                (roads if highway in ROADS else paths).append(points)
    return ring, buildings, paths, roads, gates


def load_osm(args):
    cached = CACHE.exists() and not args.refresh
    log(f"Reading {CACHE}" if cached else "Fetching RVCE geometry from Overpass")
    data = json.loads(CACHE.read_bytes()) if cached else fetch_osm()
    ring, buildings, paths, roads, gates = select_osm(data)
    # Caches from the first import predate the road selector.
    if cached and not roads:
        if args.dry_run:
            log("No roads selected from cache. Use --dry-run --refresh to query Overpass for roads.")
        elif args.traces_only:
            log("No roads selected from cache, fetching RVCE geometry from Overpass")
            data = fetch_osm()
            ring, buildings, paths, roads, gates = select_osm(data)
            cached = False
    if not cached and not args.dry_run:
        CACHE.parent.mkdir(exist_ok=True)
        CACHE.write_text(json.dumps(data), encoding="utf-8")
    log(f"OSM selection: {len(buildings)} buildings, {len(paths)} footways, "
        f"{len(roads)} roads, {len(gates)} gates, {len(ring)} campus ring vertices")
    if args.limit is not None:
        buildings = buildings[:args.limit]
        log(f"Selected {len(buildings)} buildings after --limit")
    return ring, buildings, paths, roads, gates


def new_id():
    return str(uuid.uuid4())


def now():
    return datetime.now(timezone.utc).isoformat()


def point(p):
    return {"type": "Point", "coordinates": p}


def polygon(ring):
    return {"type": "Polygon", "coordinates": [ring]}


class Doorstep:
    def __init__(self, base, username, password):
        self.base = base
        self.token = None
        session = self.call("/auth/login", {"username": username, "password": password})
        self.token = session["accessToken"]
        self.account = session["account"]

    def call(self, path, body=None, *, device=None, method=None, timeout=60):
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        if device:
            headers["X-Device-Id"] = device
        if body is not None and self.token:
            headers["Idempotency-Key"] = new_id()
        request = urllib.request.Request(
            self.base + path, data=json.dumps(body).encode() if body is not None else None,
            headers=headers, method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            # Never echo the login request or its response.
            message = f"{request.get_method()} {path} failed (HTTP {error.code})"
            if self.token:
                message += " " + error.read(500).decode(errors="replace")
            raise SystemExit(message) from None


def admin_session():
    settings = {}
    for line in (SCRIPTS.parent / ".env").read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        settings[key.strip()] = value.strip().strip('"').strip("'")
    if not settings.get("SEED_ADMIN_PASSWORD"):
        raise SystemExit("Missing SEED_ADMIN_PASSWORD in .env")
    port = int(settings.get("DOORSTEP_API_PORT", "18000"))
    return Doorstep(f"http://127.0.0.1:{port}/api/v1", "admin", settings["SEED_ADMIN_PASSWORD"])


def campus_zone(admin, ring):
    for zone in admin.call("/zones"):
        if zone["name"] == ZONE:
            log(f"Reusing {ZONE} {zone['id']}")
            return zone["id"]
    if ring is None:
        raise SystemExit(f"Cannot rebuild: {ZONE} does not exist")
    zone = admin.call("/zones", {"name": ZONE, "codePrefix": "RV", "boundary": polygon(ring)})
    log(f"Created {ZONE} {zone['id']}")
    return zone["id"]


def add_gates(admin, zone_id, gates):
    # Doorstep only counts doors reachable from an access point as routable.
    path = f"/zones/{zone_id}/access-points"
    locations = {tuple(row["location"]["coordinates"]) for row in admin.call(path)}
    added = 0
    for index, (p, name) in enumerate(gates, 1):
        if p not in locations:
            admin.call(path, {"label": (name or f"Gate {index}")[:60], "kind": "gate",
                              "location": point(p)})
            locations.add(p)
            added += 1
    log(f"Access points: {added} gates added, {len(locations)} locations in zone")


class Device:
    def __init__(self, mapper, label):
        self.mapper = mapper
        self.id = mapper.call("/devices", {"deviceId": new_id(), "label": label})["id"]
        self.last_seq = 0

    def push(self, op_type, payloads):
        for offset in range(0, len(payloads), 40):
            batch = payloads[offset:offset + 40]
            status = self.mapper.call("/sync/status", {
                "pendingOps": len(payloads) - offset, "pendingPhotos": 0,
                "pendingConsents": 0, "reportedAt": now(),
            }, device=self.id)
            last = status["lastAppliedSeq"]
            if last < self.last_seq:
                raise SystemExit(f"Sync sequence went backwards on device {self.id}")
            operations = [
                {"clientOpId": new_id(), "seq": last + i, "opType": op_type,
                 "capturedAt": now(), "payload": payload}
                for i, payload in enumerate(batch, 1)
            ]
            results = self.mapper.call("/sync/push", {"operations": operations}, device=self.id)["results"]
            if len(results) != len(batch):
                raise SystemExit(f"Incomplete sync results for {op_type}")
            for result in results:
                if result["status"] not in ("applied", "duplicate"):
                    raise SystemExit(f"{op_type} seq {result['seq']} {result['status']}: {result.get('error')}")
            self.last_seq = last + len(batch)
            log(f"{op_type}: {offset + len(batch)}/{len(payloads)}")


def capture(device, zone_id, buildings, paths):
    ids = {}
    structures, entrances = [], []
    vertices = [p for path in paths for p in path]
    for index, (way_id, name, outline, center) in enumerate(buildings, 1):
        ids[way_id] = new_id()
        structures.append({
            "id": ids[way_id], "zoneId": zone_id, "footprint": polygon(outline),
            "centroid": point(center), "material": "concrete", "colour": "grey",
            "floors": 1, "landmarkName": name or f"Building {index}",
        })
        nearest = min(vertices, key=lambda p: metres(center, p), default=None)
        if nearest is not None and metres(center, nearest) <= 30:
            entrances.append({
                "id": new_id(), "structureId": ids[way_id], "label": "Main entrance",
                "isPrimary": True, "location": point(nearest),
            })
    device.push("structure.create", structures)
    device.push("entrance.create", entrances)
    log(f"Captured {len(ids)} buildings and {len(entrances)} entrances, "
        f"{len(ids) - len(entrances)} with no path nearby")
    return ids, len(entrances)


def approve(admin, zone_id, imported):
    query = f"/structures?zoneId={zone_id}&status=pending_review&limit=200"
    url = query
    items = []
    while url:
        page = admin.call(url)
        items.extend({"structureId": row["id"], "version": row["version"]}
                     for row in page["data"] if row["id"] in imported)
        cursor = page.get("nextCursor")
        url = query + "&cursor=" + urllib.parse.quote(cursor) if cursor else None
    issued = 0
    for offset in range(0, len(items), 20):
        results = admin.call("/review/approvals", {"items": items[offset:offset + 20]})["results"]
        for result in results:
            if result["status"] == "issued":
                issued += 1
            else:
                error = result.get("error") or {}
                code = error.get("error", error).get("code", "unknown")
                log(f"Approval {result['structureId']} {result['status']}: {code}")
    log(f"Approvals: {issued} codes issued for {len(items)} pending captures")
    return issued


def densify(path):
    # Keep the original vertices so traces still meet at OSM junctions.
    for a, b in zip(path, path[1:]):
        yield a
        length = metres(a, b)
        for distance in range(10, math.ceil(length), 10):
            t = distance / length
            yield a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])
    yield path[-1]


def trace(zone_id, path, start):
    fixes = [
        {"lat": lat, "lon": lon, "accuracyM": 5.0,
         "capturedAt": (start + timedelta(seconds=i)).isoformat()}
        for i, (lon, lat) in enumerate(densify(path))
    ]
    return {"traceId": new_id(), "zoneId": zone_id, "purpose": "walk", "complete": True,
            "startedAt": fixes[0]["capturedAt"], "endedAt": fixes[-1]["capturedAt"], "fixes": fixes}


def publish(admin, zone_id):
    version = admin.call("/graph/versions", {"zoneId": zone_id, "mode": "build"})
    version_id = version["id"]
    path = f"/graph/versions/{version_id}"
    log(f"Building graph {version_id}")
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        state = admin.call(f"/graph/status?zoneId={zone_id}", timeout=deadline - time.monotonic())
        draft = state.get("latestDraft") or {}
        if draft.get("id") == version_id:
            version = draft
        elif not state["buildInProgress"]:
            # Failed builds are absent from /graph/status. Ignore older drafts.
            version = admin.call(path)
        if version["status"] == "failed":
            raise SystemExit(f"Graph build failed: {version.get('failureReason')}")
        if version["status"] == "draft":
            version = admin.call(path + "/publish", {"confirmNewlyUnroutable": []})
        if version["status"] == "published":
            metrics = version["metrics"]
            log(f"Published {metrics['edgeCount']} edges, {metrics['nodeCount']} nodes, "
                f"{metrics['components']} components, {metrics['routableEntrances']} routable entrances")
            return metrics
        time.sleep(max(0, min(3, deadline - time.monotonic())))
    raise SystemExit(f"Graph {version_id} did not finish within 150 seconds")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="parse and count only")
    parser.add_argument("--limit", type=int, help="maximum number of buildings")
    parser.add_argument("--refresh", action="store_true", help="ignore the OSM cache")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--rebuild", action="store_true", help="only build and publish the existing zone")
    mode.add_argument("--traces-only", action="store_true", help="submit only road traces and republish the existing zone")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 0:
        parser.error("--limit must be nonnegative")

    ring = None
    imported = entrances = approved = traces = 0
    if args.dry_run or not args.rebuild:
        ring, buildings, paths, roads, gates = load_osm(args)
        if args.dry_run:
            return

    admin = admin_session()
    zone_id = campus_zone(admin, None if args.traces_only else ring)
    if not args.rebuild:
        mapper = Doorstep(admin.base, "mapper-1", "changeme")
        # New zones are not automatically assigned to mapper accounts.
        zones = mapper.account["zoneIds"]
        if zone_id not in zones:
            if args.traces_only:
                raise SystemExit(f"Cannot submit roads: mapper-1 is not assigned to {ZONE}")
            admin.call(f"/accounts/{mapper.account['id']}", {"zoneIds": zones + [zone_id]}, method="PATCH")
            log(f"Assigned {ZONE} to mapper-1")
        if args.traces_only:
            seeder = Device(mapper, "OSM road seeder")
            paths = roads
        else:
            device = Device(mapper, "OSM import")
            seeder = Device(mapper, "OSM path seeder")
            log("Registered 2 mapper devices")
            add_gates(admin, zone_id, gates)
            ids, entrances = capture(device, zone_id, buildings, paths)
            imported = len(ids)
            approved = approve(admin, zone_id, set(ids.values()))
        start = (datetime.now(timezone.utc) - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
        seeder.push("trace.submit", [trace(zone_id, path, start) for path in paths])
        traces = len(paths)
        log(f"Submitted {traces} walking traces")

    metrics = publish(admin, zone_id)
    log("\nRVCE campus summary")
    summary = [("Road traces pushed", traces)] if args.traces_only else [
        ("Buildings imported", imported), ("Entrances created", entrances),
        ("Approved codes", approved), ("Traces pushed", traces),
    ]
    summary.extend([
        ("Graph edges", metrics["edgeCount"]), ("Graph nodes", metrics["nodeCount"]),
        ("Components", metrics["components"]), ("Routable doors", metrics["routableEntrances"]),
    ])
    if not args.traces_only:
        summary.append(("No path nearby", imported - entrances))
    for label, count in summary:
        log(f"{label:<24} {count:>6}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        raise SystemExit(f"RVCE import failed: {error}") from None
