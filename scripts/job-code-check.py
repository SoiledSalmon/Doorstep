"""Check the resident request -> job code -> responder link chain."""
import json
import os
import sys
import urllib.error
import urllib.request
import uuid

BASE = os.environ.get("DOORSTEP_API", "http://127.0.0.1:18000/api/v1")


def call(method, path, body=None, token=None, idem=False):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", "Bearer " + token)
    if idem:
        request.add_header("Idempotency-Key", str(uuid.uuid4()))
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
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


def main():
    _, logged = call("POST", "/auth/login", {"username": "dispatcher-1", "password": "changeme"})
    dispatcher = logged["accessToken"]

    # 1. a resident asks for help
    status, created = call("POST", "/public/requests", {
        "name": "Job Code Check", "phone": "+919000000004", "kind": "medical", "note": "script",
    }, idem=True)
    assert status == 201, (status, created)
    incident_id, code = created["incidentId"], created["reference"]
    print(f"resident request  -> 201  code={code}")

    # 2. it appears in the dispatcher's list, flagged as a resident request
    status, queue = call("GET", "/incidents", token=dispatcher)
    rows = queue.get("data", queue)
    row = next((item for item in rows if item.get("id") == incident_id), None)
    assert row, "resident request missing from the dispatch list"
    print(f"dispatch list     -> source={row['source']} publicCode={row.get('publicCode')} status={row['status']}")
    assert row["source"] == "resident", row["source"]
    assert row.get("publicCode") == code, (row.get("publicCode"), code)

    # 3. respond, locate, route, assign -> the link should carry the job code
    _, zones = call("GET", "/zones", token=dispatcher)
    _, structures = call("GET", f"/structures?zoneId={zones[0]['id']}&limit=5", token=dispatcher)
    structure = next(item for item in structures["data"] if item.get("code"))
    request = {"name": "Location check", "phone": "+919000000004"}
    lon, lat = structure["centroid"]["coordinates"]
    fix = {"lon": lon, "lat": lat, "accuracyM": 8, "capturedAt": "2026-12-18T00:00:00Z"}
    for fields in ({"buildingCode": structure["code"]}, {"position": fix}, {"buildingCode": "invalid"}):
        status, job = call("POST", "/public/requests", {**request, **fields}, idem=True)
        assert status == 201
        path = "/incidents/" + job["incidentId"]
        try:
            _, detail = call("GET", path, token=dispatcher)
            if fields.get("buildingCode") == structure["code"]:
                assert detail["location"] and detail["location"]["structureId"] == structure["id"]
                _, listing = call("GET", "/incidents", token=dispatcher)
                assert next(r for r in listing["data"] if r["id"] == job["incidentId"])["code"] == structure["code"]
            else:
                assert not detail["location"]
            if "position" in fields:
                assert detail["requestPosition"]["lat"] == lat
                _, hits = call("GET", f"/structures?nearLat={lat}&nearLon={lon}&radiusM=100&status=confirmed&limit=1", token=dispatcher)
                nearest = hits["data"][0]
                assert nearest["distanceM"] < 1
                call("POST", path + "/lock", {"takeover": False}, dispatcher, idem=True)
                status, confirmed = call("POST", path + "/location",
                                         {"method": "search", "structureId": nearest["id"]}, dispatcher, idem=True)
                assert status == 200 and confirmed["location"]["structureId"] == nearest["id"]
        finally:
            call("DELETE", path, token=dispatcher, idem=True)
    call("POST", f"/incidents/{incident_id}/lock", {"takeover": False}, dispatcher, idem=True)
    status, located = call("POST", f"/incidents/{incident_id}/location",
                           {"method": "code", "structureId": structure["id"]}, dispatcher, idem=True)
    print(f"locate            -> {status} {located.get('status')}")
    status, route = call("POST", "/routes", {"incidentId": incident_id,
                                             "target": {"structureId": structure["id"]}}, dispatcher, idem=True)
    print(f"route             -> {status} " + (str(round(route.get('distanceM', 0), 1)) + " m" if status == 200 else str(route)))
    status, assignment = call("POST", f"/incidents/{incident_id}/assignments",
                              {"responderLabel": "Team A"}, dispatcher, idem=True)
    assert status == 201, (status, assignment)
    url = assignment["url"]
    print(f"assignment        -> 201  {url}")
    assert url.rstrip("/").endswith("/responder/" + code), url

    # 4. the responder endpoint accepts that code
    status, view = call("GET", f"/public/responder/{code}")
    print(f"responder/{code}  -> {status}  building={view.get('structure', {}).get('code')} "
          f"hasEntrancePhoto={view.get('hasEntrancePhoto')}")
    assert status == 200, (status, view)
    return 0


if __name__ == "__main__":
    sys.exit(main())
