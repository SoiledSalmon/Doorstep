"""Emulate the web field-capture flow: enrol a device, read the sequence, push a capture."""
import json
import urllib.request
import urllib.error
import uuid

BASE = "http://127.0.0.1:18000/api/v1"


def call(method, path, token=None, body=None, extra=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    headers.update(extra or {})
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            raw = response.read().decode()
            return response.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as error:
        raw = error.read().decode()
        return error.code, json.loads(raw) if raw else None


status, session = call("POST", "/auth/login", body={"username": "mapper-1", "password": "changeme"})
assert status == 200, session
token = session["accessToken"]
zone_id = session["account"]["zoneIds"][0]

device_id = str(uuid.uuid4())
status, device = call("POST", "/devices", token, {"deviceId": device_id, "label": "Web field capture"})
print("register device:", status, device and device.get("id") == device_id)
device_header = {"X-Device-Id": device_id}

status, state = call("POST", "/sync/status", token,
                     {"pendingOps": 0, "pendingPhotos": 0, "pendingConsents": 0,
                      "reportedAt": "2026-12-17T10:00:00+00:00"}, device_header)
print("sync status:", status, "lastAppliedSeq:", state and state.get("lastAppliedSeq"))
seq = (state or {}).get("lastAppliedSeq", 0) + 1

structure_id = str(uuid.uuid4())
entrance_id = str(uuid.uuid4())
lon, lat = 77.5879, 12.9746
operations = [{
    "clientOpId": str(uuid.uuid4()), "seq": seq, "opType": "structure.create",
    "capturedAt": "2026-12-17T10:00:00+00:00",
    "payload": {
        "id": structure_id, "zoneId": zone_id,
        "footprint": {"type": "Polygon", "coordinates": [[
            [lon - 0.00008, lat - 0.00007], [lon + 0.00008, lat - 0.00007],
            [lon + 0.00008, lat + 0.00007], [lon - 0.00008, lat + 0.00007],
            [lon - 0.00008, lat - 0.00007]]]},
        "centroid": {"type": "Point", "coordinates": [lon, lat]},
        "material": "brick", "colour": "blue", "floors": 2,
        "landmarkName": "Web capture test",
    },
}, {
    "clientOpId": str(uuid.uuid4()), "seq": seq + 1, "opType": "entrance.create",
    "capturedAt": "2026-12-17T10:00:00+00:00",
    "payload": {"id": entrance_id, "structureId": structure_id, "label": "Main entrance",
                "isPrimary": True, "location": {"type": "Point", "coordinates": [lon, lat - 0.00007]}},
}, {
    "clientOpId": str(uuid.uuid4()), "seq": seq + 2, "opType": "unit.create",
    "capturedAt": "2026-12-17T10:00:00+00:00",
    "payload": {"id": str(uuid.uuid4()), "structureId": structure_id, "number": 1,
                "label": "Unit 1", "entranceId": entrance_id},
}]

status, pushed = call("POST", "/sync/push", token, {"operations": operations}, device_header)
print("push:", status, [row["status"] for row in (pushed or {}).get("results", [])])

status, listing = call("GET", f"/structures?zoneId={zone_id}&limit=200", token)
created = next((row for row in listing["data"] if row["id"] == structure_id), None)
print("visible in registry:", bool(created), created and created["status"],
      created and created.get("landmarkName"))
