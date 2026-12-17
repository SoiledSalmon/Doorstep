"""Live permission matrix across the seeded accounts. Read-only probes."""
import json
import os
import urllib.request
import urllib.error
from pathlib import Path

BASE = "http://127.0.0.1:18000/api/v1"


def env_admin_password():
    for line in Path(".env").read_text().splitlines():
        if line.startswith("SEED_ADMIN_PASSWORD="):
            return line.split("=", 1)[1].strip()
    return None


def login(username, password):
    req = urllib.request.Request(
        BASE + "/auth/login",
        data=json.dumps({"username": username, "password": password}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as response:
        return json.load(response)["accessToken"]


def probe(token, path):
    req = urllib.request.Request(BASE + path, headers={"Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except Exception:
        return "ERR"


ACCOUNTS = [
    ("admin", env_admin_password()),
    ("dispatcher-1", "changeme"),
    ("dispatcher-2", "changeme"),
    ("mapper-1", "changeme"),
    ("mapper-2", "changeme"),
]

PROBES = [
    ("zones", "/zones"),
    ("structure", "/structures/00000000-0000-4000-8000-000000000101"),
    ("service-records", "/structures/00000000-0000-4000-8000-000000000101/service-records"),
    ("review-items", "/review/items?lane=clear"),
    ("incidents", "/incidents?limit=5"),
    ("tasks", "/tasks?limit=5"),
    ("grievances", "/grievances?limit=5"),
    ("graph-status", "/graph/status?zoneId=00000000-0000-4000-8000-000000000002"),
    ("accounts", "/accounts"),
    ("audit", "/audit?limit=5"),
]

rows = []
for username, password in ACCOUNTS:
    if not password:
        rows.append((username, "no password in .env", {}))
        continue
    try:
        token = login(username, password)
    except Exception as error:
        rows.append((username, f"login failed: {error}", {}))
        continue
    rows.append((username, "ok", {label: probe(token, path) for label, path in PROBES}))

width = max(len(label) for label, _ in PROBES) + 2
print("endpoint".ljust(width) + "".join(name.ljust(13) for name, _, _ in rows))
for label, _ in PROBES:
    line = label.ljust(width)
    for _, _, results in rows:
        line += str(results.get(label, "-")).ljust(13)
    print(line)
print()
for name, status, _ in rows:
    print(f"{name}: {status}")
