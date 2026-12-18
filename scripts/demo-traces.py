"""Lay demo footpath traces through the real mapper path.

The traces are synthetic but they are submitted exactly as a phone would submit
them: enrol a device, push `trace.submit` operations through /sync/push, then
build and publish a graph version. Nothing is written straight to the database.

They are identifiable by device label ("demo trace seeder"), so real walks can
be told apart without a schema change and the build simply uses both.
"""
import argparse
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone

BASE = os.environ.get("DOORSTEP_API", "http://127.0.0.1:18080/api/v1")
PILOT_ZONE = "Pilot campus"
SEEDER_LABEL = "demo trace seeder"
METRES_PER_DEGREE = 111_320.0


def call(method, path, body=None, token=None, device=None, idem=False):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", "Bearer " + token)
    if device:
        request.add_header("X-Device-Id", device)
    if idem:
        request.add_header("Idempotency-Key", str(uuid.uuid4()))
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")


def admin_password():
    if os.environ.get("SEED_ADMIN_PASSWORD"):
        return os.environ["SEED_ADMIN_PASSWORD"]
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            if line.startswith("SEED_ADMIN_PASSWORD="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit("SEED_ADMIN_PASSWORD not found")


def login(username, password):
    status, body = call("POST", "/auth/login", {"username": username, "password": password})
    assert status == 200, (username, status, body)
    return body["accessToken"]


def metres(a, b):
    """Rough planar distance in metres between two (lon, lat) pairs."""
    mean_lat = math.radians((a[1] + b[1]) / 2)
    dx = (b[0] - a[0]) * METRES_PER_DEGREE * math.cos(mean_lat)
    dy = (b[1] - a[1]) * METRES_PER_DEGREE
    return math.hypot(dx, dy)


def walk(a, b, lateral_m=4.0, seed=0):
    """A believable footpath: straight-ish with a gentle lateral wander."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    px, py = -dy, dx
    norm = math.hypot(px, py) or 1.0
    px, py = px / norm, py / norm
    length = metres(a, b)
    steps = max(8, min(26, int(length / 9)))
    scale = lateral_m / METRES_PER_DEGREE
    points = []
    for index in range(steps):
        t = index / (steps - 1)
        wobble = math.sin(t * math.pi * 2 + seed) * scale
        points.append((a[0] + dx * t + px * wobble, a[1] + dy * t + py * wobble))
    return points


def fixes_for(points, started):
    fixes = []
    for index, (lon, lat) in enumerate(points):
        fixes.append({
            "lat": round(lat, 7), "lon": round(lon, 7),
            "accuracyM": round(4.0 + (index % 4) * 1.4, 1),
            "capturedAt": (started + timedelta(seconds=index * 4)).isoformat().replace("+00:00", "Z"),
        })
    return fixes


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--build", action="store_true", help="also build and publish a graph version")
    parser.add_argument("--doors", action="store_true", help="give confirmed structures a front door if they have none")
    parser.add_argument("--zone", default=PILOT_ZONE)
    args = parser.parse_args()

    mapper = login("mapper-1", "changeme")
    status, zones = call("GET", "/zones", token=mapper)
    assert status == 200, (status, zones)
    zone = next(z for z in zones if args.zone.lower() in (z.get("name") or "").lower())
    print(f"zone              -> {zone['name']}")

    status, points = call("GET", f"/zones/{zone['id']}/access-points", token=mapper)
    assert status == 200, (status, points)
    access_points = [((p["location"]["coordinates"][0], p["location"]["coordinates"][1]), p["label"])
                     for p in points if p.get("location")]
    assert access_points, "no access points in this zone"

    # device first: entrances and traces both push through it
    status, device = call("POST", "/devices", {"deviceId": str(uuid.uuid4()), "label": SEEDER_LABEL},
                          token=mapper, idem=True)
    assert status in (200, 201), (status, device)
    device_id = device["id"]
    status, sync = call("POST", "/sync/status", {"pendingOps": 0, "pendingPhotos": 0, "pendingConsents": 0,
                                                "reportedAt": datetime.now(timezone.utc).isoformat()},
                        token=mapper, device=device_id, idem=True)
    assert status == 200, (status, sync)
    seq = sync["lastAppliedSeq"] + 1

    # confirmed structures, with a primary entrance
    status, structures = call("GET", f"/structures?zoneId={zone['id']}&limit=100", token=mapper)
    assert status == 200, (status, structures)
    doors = []
    for row in structures.get("data", []):
        if row.get("status") != "confirmed":
            continue
        status, detail = call("GET", f"/structures/{row['id']}", token=mapper)
        if status != 200:
            continue
        entrances = detail.get("entrances") or []
        primary = next((e for e in entrances if e.get("isPrimary") or e.get("is_primary")), None)
        if primary is None and args.doors:
            centroid = (row.get("centroid") or {}).get("coordinates") or []
            if len(centroid) != 2:
                continue
            door_at = (centroid[0], centroid[1] - 6.5 / METRES_PER_DEGREE)
            stamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            status, pushed = call("POST", "/sync/push", {"operations": [{
                "clientOpId": str(uuid.uuid4()), "seq": seq, "opType": "entrance.create", "capturedAt": stamp,
                "payload": {"id": str(uuid.uuid4()), "structureId": row["id"],
                            "label": "Front door", "isPrimary": True,
                            "location": {"type": "Point", "coordinates": [round(door_at[0], 7), round(door_at[1], 7)]}},
            }]}, token=mapper, device=device_id, idem=True)
            if status in (200, 201):
                seq += 1
                doors.append((row.get("code"), door_at, "Front door"))
                print(f"entrance          -> {row.get('code')} Front door")
            else:
                print(f"entrance {row.get('code')}: {status} {pushed}")
            continue
        if primary and primary.get("location"):
            coords = primary["location"]["coordinates"]
            doors.append((row.get("code"), (coords[0], coords[1]), primary.get("label") or "door"))
    print(f"doors found       -> {len(doors)}")

    routes = []
    for index, (code, door, label) in enumerate(doors):
        origin, origin_label = min(access_points, key=lambda item: metres(item[0], door))
        if metres(origin, door) > 900:
            print(f"skip {code}: {metres(origin, door):.0f} m from the nearest access point")
            continue
        routes.append((f"{origin_label} to {code} {label}", origin, door, index))

    # a small backbone so the graph reads as a network, not four spokes
    for index, (a, b) in enumerate(zip(access_points, access_points[1:] + access_points[:1])):
        routes.append((f"{a[1]} to {b[1]}", a[0], b[0], index + 50))

    now = datetime.now(timezone.utc)
    submitted = 0
    for name, origin, door, seed in routes:
        started = now - timedelta(minutes=45 - seed)
        points_walked = walk(origin, door, lateral_m=5.0, seed=seed)
        fixes = fixes_for(points_walked, started)
        payload = {"traceId": str(uuid.uuid4()), "zoneId": zone["id"], "purpose": "walk",
                   "startedAt": fixes[0]["capturedAt"], "endedAt": fixes[-1]["capturedAt"],
                   "complete": True, "fixes": fixes}
        status, pushed = call("POST", "/sync/push", {"operations": [{
            "clientOpId": str(uuid.uuid4()), "seq": seq, "opType": "trace.submit",
            "capturedAt": now.isoformat().replace("+00:00", "Z"), "payload": payload,
        }]}, token=mapper, device=device_id, idem=True)
        result = (pushed.get("results") or [{}])[0] if status in (200, 201) else {}
        if result.get("status") not in ("applied", "duplicate", None):
            print(f"trace {name}: {status} {pushed}")
            continue
        seq += 1
        submitted += 1
        print(f"trace             -> {name} ({len(fixes)} fixes, {metres(origin, door):.0f} m)")
    print(f"traces submitted  -> {submitted}")

    if not args.build:
        return 0

    admin = login("admin", admin_password())
    status, built = call("POST", "/graph/versions", {"zoneId": zone["id"], "mode": "build"}, token=admin, idem=True)
    if status not in (200, 201, 202):
        print(f"build             -> {status} {built}")
        return 1
    version_id = built.get("id") or built.get("versionId")
    for _ in range(60):
        status, version = call("GET", f"/graph/versions/{version_id}", token=admin)
        if version.get("status") != "building":
            break
        time.sleep(2)
    edges = version.get("metrics") or {}
    print(f"build             -> {version.get('status')} with {edges.get('edgeCount', 0)} edges, "
          f"{edges.get('nodeCount', 0)} nodes, {edges.get('fixesUsed', 0)} fixes used")

    status, snaps = call("GET", f"/graph/versions/{version_id}/snaps", token=admin)
    rows = snaps.get("data", snaps) if isinstance(snaps, dict) else snaps
    snapped = sum(1 for row in rows if (row.get("distanceM") or row.get("distance") or 999) <= 25)
    print(f"snaps             -> {snapped} within 25 m of {len(rows)}")

    status, published = call("POST", f"/graph/versions/{version_id}/publish", {}, token=admin, idem=True)
    print(f"publish           -> {status} {published.get('status') if isinstance(published, dict) else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
