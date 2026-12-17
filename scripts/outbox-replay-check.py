"""Prove that replaying a queued capture creates exactly one building.

The browser outbox retries a record with the same client ids and the same
idempotency key. If the server ever applied it twice, a mapper on a flaky
connection would end up with duplicate buildings.
"""
import json
import os
import sys
import urllib.error
import urllib.request
import uuid

BASE = os.environ.get("DOORSTEP_API", "http://127.0.0.1:18080/api/v1")


def call(method, path, body=None, token=None, device=None, idem=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", "Bearer " + token)
    if device:
        request.add_header("X-Device-Id", device)
    if idem:
        request.add_header("Idempotency-Key", idem)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")


def main():
    _, logged = call("POST", "/auth/login", {"username": "mapper-1", "password": "changeme"})
    mapper = logged["accessToken"]
    _, zones = call("GET", "/zones", token=mapper)
    zone = next(z for z in zones if "Pilot" in (z.get("name") or ""))
    _, device = call("POST", "/devices", {"deviceId": str(uuid.uuid4()), "label": "replay check"},
                     mapper, idem=str(uuid.uuid4()))
    device_id = device["id"]

    _, sync = call("POST", "/sync/status", {"pendingOps": 0, "pendingPhotos": 0, "pendingConsents": 0,
                                            "reportedAt": "2026-01-01T00:00:00Z"}, mapper, device_id, str(uuid.uuid4()))
    seq = sync["lastAppliedSeq"] + 1

    structure_id, entrance_id, unit_id = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    op_ids = [str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())]
    lon, lat = 77.5916, 12.9711
    captured_at = "2026-01-01T00:00:00Z"
    payloads = [
        {"id": structure_id, "zoneId": zone["id"],
         "footprint": {"type": "Polygon", "coordinates": [[
             [lon - 0.00008, lat - 0.00007], [lon + 0.00008, lat - 0.00007],
             [lon + 0.00008, lat + 0.00007], [lon - 0.00008, lat + 0.00007],
             [lon - 0.00008, lat - 0.00007]]]},
         "centroid": {"type": "Point", "coordinates": [lon, lat]},
         "material": "brick", "colour": "red", "floors": 1, "landmarkName": "Replay check"},
        {"id": entrance_id, "structureId": structure_id, "label": "Main entrance", "isPrimary": True,
         "location": {"type": "Point", "coordinates": [lon, lat - 0.00007]}},
        {"id": unit_id, "structureId": structure_id, "number": 1, "label": "Unit 1", "entranceId": entrance_id},
    ]
    kinds = ["structure.create", "entrance.create", "unit.create"]

    def operations(start):
        return [{"clientOpId": op_ids[i], "seq": start + i, "opType": kinds[i], "capturedAt": captured_at,
                 "payload": payloads[i]} for i in range(3)]

    idempotency = str(uuid.uuid4())
    status, first = call("POST", "/sync/push", {"operations": operations(seq)}, mapper, device_id, idempotency)
    results = [row["status"] for row in first.get("results", [])]
    print(f"first push        -> {status} {results}")

    status, replay = call("POST", "/sync/push", {"operations": operations(seq + 3)}, mapper, device_id, idempotency)
    results = [row["status"] for row in replay.get("results", [])]
    print(f"same key replay   -> {status} {results}")

    status, fresh_key = call("POST", "/sync/push", {"operations": operations(seq + 6)}, mapper, device_id,
                             str(uuid.uuid4()))
    results = [row["status"] for row in fresh_key.get("results", [])]
    print(f"new key, same ids -> {status} {results}")

    status, detail = call("GET", f"/structures/{structure_id}", token=mapper)
    entrances = detail.get("entrances", []) if status == 200 else []
    units = detail.get("units", []) if status == 200 else []
    print(f"structure         -> {status}, {len(entrances)} entrance(s), {len(units)} unit(s)")

    ok = status == 200 and len(entrances) == 1 and len(units) == 1
    print("exactly one building, one entrance, one unit:", "PASS" if ok else "FAIL")

    # Leave the registry as we found it.
    call("POST", f"/structures/{structure_id}/decline", {"reason": "other", "note": "replay check"}, mapper,
         idem=str(uuid.uuid4()))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
