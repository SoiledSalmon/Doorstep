"""End-to-end photo chain: mapper uploads a door photo, staff sees it, responder gets it."""
import base64
import hashlib
import json
import urllib.request
import urllib.error
import uuid

BASE = "http://100.74.248.82:18080/api/v1"

# 1x1 JPEG — enough to exercise the store-and-serve path.
JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQEAYABgAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0a"
    "HBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/wAALCAABAAEBAREA/8QAFAABAAAAAAAA"
    "AAAAAAAAAAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AKp//2Q=="
)


def call(method, path, token=None, body=None, extra=None, raw=None, content_type=None):
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    if token:
        headers["Authorization"] = "Bearer " + token
    headers.update(extra or {})
    if raw is not None:
        data = raw
        headers["Content-Type"] = content_type
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    else:
        data = None
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            payload = response.read()
            try:
                return response.status, json.loads(payload)
            except Exception:
                return response.status, payload
    except urllib.error.HTTPError as error:
        payload = error.read()
        try:
            return error.code, json.loads(payload)
        except Exception:
            return error.code, payload


def login(username, password="changeme"):
    status, data = call("POST", "/auth/login", body={"username": username, "password": password})
    assert status == 200, (username, data)
    return data["accessToken"], data["account"]


mapper, mapper_account = login("mapper-1")
zone_id = mapper_account["zoneIds"][0]
device_id = str(uuid.uuid4())
status, _ = call("POST", "/devices", mapper, {"deviceId": device_id, "label": "Tailscale phone"}, {"X-Device-Id": device_id})
print("device:", status)
dev = {"X-Device-Id": device_id}

status, state = call("POST", "/sync/status", mapper,
                     {"pendingOps": 0, "pendingPhotos": 1, "pendingConsents": 0,
                      "reportedAt": "2026-12-17T11:00:00+00:00"}, dev)
seq = (state or {}).get("lastAppliedSeq", 0) + 1
print("seq base:", seq)

structure_id, entrance_id = str(uuid.uuid4()), str(uuid.uuid4())
lon, lat = 77.5877, 12.9749
ops = [
    {"clientOpId": str(uuid.uuid4()), "seq": seq, "opType": "structure.create",
     "capturedAt": "2026-12-17T11:00:00+00:00",
     "payload": {"id": structure_id, "zoneId": zone_id,
                 "footprint": {"type": "Polygon", "coordinates": [[
                     [lon - 0.00008, lat - 0.00007], [lon + 0.00008, lat - 0.00007],
                     [lon + 0.00008, lat + 0.00007], [lon - 0.00008, lat + 0.00007],
                     [lon - 0.00008, lat - 0.00007]]]},
                 "centroid": {"type": "Point", "coordinates": [lon, lat]},
                 "material": "brick", "colour": "green", "floors": 1,
                 "landmarkName": "Camera capture test"}},
    {"clientOpId": str(uuid.uuid4()), "seq": seq + 1, "opType": "entrance.create",
     "capturedAt": "2026-12-17T11:00:00+00:00",
     "payload": {"id": entrance_id, "structureId": structure_id, "label": "Green door",
                 "isPrimary": True, "location": {"type": "Point", "coordinates": [lon, lat - 0.00007]}}},
]
status, pushed = call("POST", "/sync/push", mapper, {"operations": ops}, dev)
print("push:", status, [row["status"] for row in (pushed or {}).get("results", [])])

photo_id = str(uuid.uuid4())
sha = hashlib.sha256(JPEG).hexdigest()
status, attach = call("POST", "/photos/attach", mapper,
                      {"id": photo_id, "structureId": structure_id, "sha256": sha,
                       "sizeBytes": len(JPEG), "contentType": "image/jpeg"}, dev)
print("attach:", status, attach)

boundary = "----doorstep" + uuid.uuid4().hex
body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"capture.jpg\"\r\n"
        f"Content-Type: image/jpeg\r\n\r\n").encode() + JPEG + f"\r\n--{boundary}--\r\n".encode()
status, uploaded = call("PUT", f"/photos/{photo_id}/upload", mapper, raw=body,
                        content_type=f"multipart/form-data; boundary={boundary}", extra=dev)
print("upload:", status, uploaded)

dispatcher, _ = login("dispatcher-1")
status, detail = call("GET", f"/structures/{structure_id}", dispatcher)
print("structure photoIds:", status, (detail or {}).get("photoIds"))
status, image = call("GET", f"/photos/{photo_id}?variant=thumbnail", dispatcher)
print("staff thumbnail:", status, "bytes:", len(image) if isinstance(image, bytes) else image)

status, entrances = call("GET", f"/structures/{structure_id}", dispatcher)
print("door linked:", [e.get("photoId") for e in (entrances or {}).get("entrances", [])])
