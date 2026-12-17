"""End-to-end check: resident request -> dispatch queue -> walk trace -> graph build."""
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone

BASE = "http://127.0.0.1:18000/api/v1"


def call(method, path, body=None, token=None, idem=False, device=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", "Bearer " + token)
    if idem:
        request.add_header("Idempotency-Key", str(uuid.uuid4()))
    if device:
        request.add_header("X-Device-Id", device)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        raw = error.read()
        try:
            return error.code, json.loads(raw or b"{}")
        except json.JSONDecodeError:
            return error.code, {"raw": raw.decode(errors="replace")[:200]}


def login(username, password):
    status, body = call("POST", "/auth/login", {"username": username, "password": password})
    assert status == 200, (username, status, body)
    return body["accessToken"]


def inside(point, ring):
    x, y = point
    result = False
    for i in range(len(ring)):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % len(ring)]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            result = not result
    return result


def admin_password():
    """Read the seeded admin password from the environment or .env without printing it."""
    if os.environ.get("SEED_ADMIN_PASSWORD"):
        return os.environ["SEED_ADMIN_PASSWORD"]
    env_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
    with open(env_path, encoding="utf-8") as handle:
        for line in handle:
            if line.startswith("SEED_ADMIN_PASSWORD="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit("SEED_ADMIN_PASSWORD not found")


def main():
    dispatcher = login("dispatcher-1", "changeme")
    admin = login("admin", admin_password())
    mapper = login("mapper-1", "changeme")

    # 1. resident request lands in the dispatch queue
    status, created = call("POST", "/public/requests", {
        "name": "Check Resident", "phone": "+919000000002", "kind": "fire",
        "note": "script check", "position": {"lon": 77.5879, "lat": 12.9746, "accuracyM": 6,
        "capturedAt": datetime.now(timezone.utc).isoformat()},
    }, idem=True)
    assert status == 201, (status, created)
    incident_id = created["incidentId"]
    status, queue = call("GET", "/incidents", token=dispatcher)
    assert status == 200, (status, queue)
    rows = queue.get("data", queue) if isinstance(queue, dict) else queue
    ids = [row.get("id") for row in rows]
    print(f"resident request  -> 201 reference={created['reference']} in dispatch queue: {incident_id in ids}")

    # 2. walk a synthetic route and submit the trace
    status, zones = call("GET", "/zones", token=mapper)
    assert status == 200, (status, zones)
    zone = next((z for z in zones if "north" in (z.get("name") or "").lower()), zones[0])
    ring = zone["boundary"]["coordinates"][0]
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    centre = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
    assert inside(centre, ring), "zone centre outside boundary"

    step_lon = 8 / (111_320 * math.cos(math.radians(centre[1])))
    start = datetime.now(timezone.utc) - timedelta(minutes=2)
    fixes = []
    for index in range(12):
        lon = centre[0] + (index - 6) * step_lon
        if not inside((lon, centre[1]), ring):
            continue
        fixes.append({
            "lat": round(centre[1], 6), "lon": round(lon, 6), "accuracyM": 5.0,
            "capturedAt": (start + timedelta(seconds=index)).isoformat().replace("+00:00", "Z"),
        })
    assert len(fixes) >= 6, f"only {len(fixes)} fixes inside the zone"

    status, device = call("POST", "/devices", {"deviceId": str(uuid.uuid4()), "label": "route check"},
                          token=mapper, idem=True)
    assert status in (200, 201), (status, device)
    device_id = device["id"]
    status, sync = call("POST", "/sync/status", {"pendingOps": 0, "pendingPhotos": 0, "pendingConsents": 0,
                                                "reportedAt": datetime.now(timezone.utc).isoformat()},
                        token=mapper, device=device_id, idem=True)
    assert status == 200, (status, sync)
    seq = sync["lastAppliedSeq"] + 1

    trace_id = str(uuid.uuid4())
    status, pushed = call("POST", "/sync/push", {"operations": [{
        "clientOpId": str(uuid.uuid4()), "seq": seq, "opType": "trace.submit",
        "capturedAt": datetime.now(timezone.utc).isoformat(),
        "payload": {"traceId": trace_id, "zoneId": zone["id"], "purpose": "walk",
                    "startedAt": fixes[0]["capturedAt"], "endedAt": fixes[-1]["capturedAt"],
                    "complete": True, "fixes": fixes},
    }]}, token=mapper, device=device_id, idem=True)
    assert status in (200, 201), (status, pushed)
    result = pushed["results"][0]
    print(f"walk trace        -> {result['status']} with {len(fixes)} fixes")

    # 3. build a graph version from the traces
    status, build = call("POST", "/graph/versions", {"zoneId": zone["id"], "mode": "build"},
                         token=admin, idem=True)
    if status == 409:
        # A build is already running; follow that one instead of starting another.
        status, history = call("GET", f"/graph/versions?zoneId={zone['id']}", token=admin)
        assert status == 200, (status, history)
        rows = history.get("data", history) if isinstance(history, dict) else history
        version_id = next(row["id"] for row in rows if row.get("status") == "building")
    else:
        assert status in (200, 201, 202), (status, build)
        version_id = build["id"]
    for _ in range(30):
        status, version = call("GET", f"/graph/versions/{version_id}", token=admin)
        if version.get("status") != "building":
            break
        time.sleep(1)
    status, edges = call("GET", f"/graph/versions/{version_id}/edges", token=admin)
    assert status == 200, (status, edges)
    features = edges.get("features", [])
    print(f"graph build       -> version {version.get('versionNumber')} status={version.get('status')} "
          f"edges={len(features)}")
    trace_count = version.get("traceCount")
    print(f"traces counted    -> {trace_count}")

    status, current = call("GET", f"/graph/status?zoneId={zone['id']}", token=admin)
    print(f"published version -> {current.get('publishedVersionId')} edges={current.get('edgeCount')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
