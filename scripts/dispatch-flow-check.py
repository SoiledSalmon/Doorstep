"""Walk the dispatch workflow the way a dispatcher does, and record what each step costs.

Run it to see the whole path in one place: create, claim, locate, route, assign,
respond, delete. Every call is the same one the console makes.
"""
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone

BASE = os.environ.get("DOORSTEP_API", "http://127.0.0.1:18080/api/v1")


def call(method, path, body=None, token=None, device=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    request.add_header("Idempotency-Key", str(uuid.uuid4()))
    if token:
        request.add_header("Authorization", "Bearer " + token)
    if device:
        request.add_header("X-Device-Id", device)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read()
            return response.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as error:
        raw = error.read()
        return error.code, json.loads(raw) if raw else {}


def login(user, password="changeme"):
    _, body = call("POST", "/auth/login", {"username": user, "password": password})
    return body["accessToken"]


def step(label, status, expected=200, detail=""):
    ok = status == expected
    print(f"  {'ok  ' if ok else 'FAIL'} {label:<34} {status}{'  ' + detail if detail else ''}")
    return ok


def main():
    dispatcher = login("dispatcher-1")
    mapper = login("mapper-1")
    failures = 0

    print("\n1. A dispatcher takes a call")
    status, incident = call("POST", "/incidents", {"source": "call"}, dispatcher)
    failures += not step("create call", status, 201)
    incident_id = incident["id"]
    code = incident.get("publicCode")

    print("\n2. Claim it")
    status, _ = call("POST", f"/incidents/{incident_id}/lock", {"takeover": False}, dispatcher)
    failures += not step("claim", status)
    status, _ = call("POST", f"/incidents/{incident_id}/lock", {"takeover": False}, dispatcher)
    step("claim twice (idempotent)", status)

    print("\n3. Locate the building")
    _, zones = call("GET", "/zones", token=dispatcher)
    zone = next(z for z in zones if "Pilot" in z["name"])
    _, rows = call("GET", f"/structures?zoneId={zone['id']}&limit=100", token=dispatcher)
    target = next(r for r in rows["data"] if r.get("code") == "RV-CANT-7")
    status, _ = call("POST", f"/incidents/{incident_id}/location",
                     {"method": "code", "structureId": target["id"]}, dispatcher)
    failures += not step("locate by code", status)

    print("\n4. Route it")
    status, route = call("POST", "/routes",
                         {"incidentId": incident_id, "target": {"structureId": target["id"]}}, dispatcher)
    failures += not step("compute route", status, 200, f"{round(route.get('distanceM', 0), 1)} m" if status == 200 else "")

    print("\n5. Send a team")
    status, assignment = call("POST", f"/incidents/{incident_id}/assignments",
                              {"responderLabel": "Team A"}, dispatcher)
    failures += not step("assign responder", status, 201)
    url = assignment.get("url", "")

    print("\n6. The responder opens the link")
    token = url.rsplit("/", 1)[-1]
    status, view = call("GET", f"/public/responder/{token}")
    failures += not step("responder sees the job", status, 200, view.get("code", "") if status == 200 else "")

    print("\n7. The responder reports the outcome")
    status, _ = call("POST", f"/public/responder/{token}/outcome", {
        "outcome": "couldnt_find",
        "pressedAt": datetime.now(timezone.utc).isoformat(),
    })
    failures += not step("record outcome", status, 201)

    print("\n8. Only a dispatcher or admin may delete")
    status, _ = call("DELETE", f"/incidents/{incident_id}", None, mapper)
    failures += not step("mapper is refused", status, 403)

    print("\n9. Delete the request")
    status, _ = call("DELETE", f"/incidents/{incident_id}", None, dispatcher)
    failures += not step("delete", status, 204)
    status, _ = call("GET", f"/incidents/{incident_id}", token=dispatcher)
    failures += not step("detail is gone", status, 404)
    status, _ = call("GET", f"/public/responder/{token}")
    failures += not step("responder link says the job ended", status, 410)
    _, listing = call("GET", "/incidents?limit=200", token=dispatcher)
    present = any(row["id"] == incident_id for row in listing.get("data", []))
    failures += not step("queue no longer lists it", 200 if not present else 500)

    print(f"\n{'all steps behaved' if not failures else str(failures) + ' step(s) failed'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
