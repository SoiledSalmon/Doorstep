"""Confirm a responder link carries the mapper's door photo."""
import base64
import hashlib
import json
import re
import urllib.request
import urllib.error
import uuid

BASE = "http://100.74.248.82:18080/api/v1"
JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQEAYABgAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0a"
    "HBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/wAALCAABAAEBAREA/8QAFAABAAAAAAAA"
    "AAAAAAAAAAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AKp//2Q=="
)
STRUCTURE = "00000000-0000-4000-8000-000000000900"
# Unique bytes per run: the server dedupes photos by SHA-256 across buildings.
JPEG = JPEG + uuid.uuid4().bytes


def call(method, path, token=None, body=None, extra=None, raw=None, content_type=None, idem=True):
    headers = {"Idempotency-Key": str(uuid.uuid4())} if idem else {}
    if token:
        headers["Authorization"] = "Bearer " + token
    headers.update(extra or {})
    if raw is not None:
        data, headers["Content-Type"] = raw, content_type
    elif body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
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


mapper = call("POST", "/auth/login", body={"username": "mapper-1", "password": "changeme"})[1]["accessToken"]
dispatcher = call("POST", "/auth/login", body={"username": "dispatcher-1", "password": "changeme"})[1]["accessToken"]

device_id = str(uuid.uuid4())
call("POST", "/devices", mapper, {"deviceId": device_id, "label": "Responder photo check"})
dev = {"X-Device-Id": device_id}

photo_id = str(uuid.uuid4())
sha = hashlib.sha256(JPEG).hexdigest()
status, attach = call("POST", "/photos/attach", mapper,
                      {"id": photo_id, "structureId": STRUCTURE, "sha256": sha,
                       "sizeBytes": len(JPEG), "contentType": "image/jpeg"}, dev)
photo_id = (attach or {}).get("id", photo_id)  # attach dedupes by sha256 and returns the existing id
print("attach:", status, photo_id)
boundary = "----doorstep" + uuid.uuid4().hex
body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"door.jpg\"\r\n"
        f"Content-Type: image/jpeg\r\n\r\n").encode() + JPEG + f"\r\n--{boundary}--\r\n".encode()
print("upload:", call("PUT", f"/photos/{photo_id}/upload", mapper, raw=body,
                      content_type=f"multipart/form-data; boundary={boundary}", extra=dev)[0])

status, incident = call("POST", "/incidents", dispatcher, {"source": "call"})
print("incident:", status)
incident_id = incident.get("id")
call("POST", f"/incidents/{incident_id}/lock", dispatcher, {"takeover": False})
status, located = call("POST", f"/incidents/{incident_id}/location", dispatcher,
                       {"method": "code", "structureId": STRUCTURE})
print("locate:", status, (located or {}).get("status"))

status, route = call("POST", "/routes", dispatcher,
                     {"incidentId": incident_id, "target": {"structureId": STRUCTURE}})
print("route:", status, (route or {}).get("distanceM") if isinstance(route, dict) else None)

status, assignment = call("POST", f"/incidents/{incident_id}/assignments", dispatcher,
                          {"responderLabel": "Photo check team"})
print("assign:", status)
url = (assignment or {}).get("url") or ""
match = re.search(r"/responder/([a-f0-9]{64})", url)
if not match:
    raise SystemExit(f"no responder token in {assignment}")
token = match.group(1)

status, view = call("GET", f"/public/responder/{token}", idem=False)
print("responder view:", status, "hasEntrancePhoto:", (view or {}).get("hasEntrancePhoto"))
status, image = call("GET", f"/public/responder/{token}/entrance-photo", idem=False)
print("responder photo:", status, "bytes:", len(image) if isinstance(image, bytes) else image)
