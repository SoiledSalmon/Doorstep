"""Ask for a route to every confirmed door in a zone, and report what comes back."""
import json
import os
import sys
import urllib.error
import urllib.request
import uuid

BASE = os.environ.get("DOORSTEP_API", "http://127.0.0.1:18080/api/v1")


def call(method, path, body=None, token=None, idem=False):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", "Bearer " + token)
    if idem:
        request.add_header("Idempotency-Key", str(uuid.uuid4()))
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")


def main():
    zone_filter = sys.argv[1] if len(sys.argv) > 1 else "Pilot campus"
    _, logged = call("POST", "/auth/login", {"username": "dispatcher-1", "password": "changeme"})
    token = logged["accessToken"]

    _, zones = call("GET", "/zones", token=token)
    zone = next(z for z in zones if zone_filter.lower() in (z.get("name") or "").lower())
    _, structures = call("GET", f"/structures?zoneId={zone['id']}&limit=100", token=token)

    print(f"zone: {zone['name']}")
    print(f"{'door':<14} {'route':<7} {'distance':>9}  detail")
    good = 0
    for row in structures.get("data", []):
        if row.get("status") != "confirmed":
            continue
        status, created = call("POST", "/incidents", {"source": "manual_call", "note": "route coverage check"},
                               token, idem=True)
        incident = created.get("id") or created.get("incidentId")
        call("POST", f"/incidents/{incident}/lock", {"takeover": False}, token, idem=True)
        located, _ = call("POST", f"/incidents/{incident}/location",
                          {"method": "code", "structureId": row["id"]}, token, idem=True)
        status, route = call("POST", "/routes", {"incidentId": incident, "target": {"structureId": row["id"]}},
                             token, idem=True)
        if status == 200:
            good += 1
            print(f"{row.get('code'):<14} {status:<7} {round(route.get('distanceM', 0), 1):>7} m  {route.get('versionId', '')}")
        else:
            code = (route.get("error") or {}).get("code") or route.get("code")
            print(f"{row.get('code'):<14} {status:<7} {'-':>9}  {code}")
        call("POST", f"/incidents/{incident}/lock", {"takeover": False}, token, idem=True)
        call("POST", f"/incidents/{incident}/cancellation", {"reason": "test", "note": "route coverage"},
             token, idem=True)

    print(f"\n{good} door(s) routable")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
