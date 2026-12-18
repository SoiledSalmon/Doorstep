"""Extend fixtures/seed/registry.json with a second settlement cluster and a real walking graph.

- Preserves every existing id/code (smoke tests assert zone 001 is first).
- Generates checksum-valid structure codes using the project's Luhn-mod-32 scheme.
- Adds a published GraphVersion (nodes/edges/snaps) so the console renders a real graph.
"""
import json
import math
from pathlib import Path

SEED = Path("fixtures/seed/registry.json")
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def checksum_ok(code7: str) -> bool:
    total = 0
    for i, ch in enumerate(code7):
        value = ALPHABET.index(ch) * (1 if i % 2 == 0 else 2)
        total += value // 32 + value % 32
    return total % 32 == 0


def make_code(prefix: str, body: str) -> str:
    """Return a checksum-valid ZZ-BODY-C code for the given 4-char body."""
    assert len(prefix) == 2 and len(body) == 4
    for check in ALPHABET:
        if checksum_ok(prefix + body + check):
            return f"{prefix}-{body}-{check}"
    raise RuntimeError("no check char found")


def haversine_m(a, b):
    lon1, lat1 = a
    lon2, lat2 = b
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    h = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.asin(math.sqrt(h)), 1)


def uid(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


data = json.loads(SEED.read_text())
existing_ids = {s["id"] for s in data["structures"]}

ZONE2 = uid(2)
AP_NORTH = uid(990)
AP_WELL = uid(991)

# ---------------------------------------------------------------- zone 002
if ZONE2 not in {z["id"] for z in data["zones"]}:
    data["zones"].append({
        "id": ZONE2,
        "name": "North settlement cluster",
        "codePrefix": "NS",
        "boundary": {"type": "Polygon", "coordinates": [[
            [77.5860, 12.9730], [77.5895, 12.9730], [77.5895, 12.9765],
            [77.5860, 12.9765], [77.5860, 12.9730],
        ]]},
    })
    data["accessPoints"].extend([
        {"id": AP_NORTH, "zoneId": ZONE2, "label": "North entry", "kind": "gate",
         "location": {"type": "Point", "coordinates": [77.5875, 12.9740]}},
        {"id": AP_WELL, "zoneId": ZONE2, "label": "Community well", "kind": "drop_off",
         "location": {"type": "Point", "coordinates": [77.5880, 12.9750]}},
    ])

# ------------------------------------------------------------ zone 002 build
# Newly mapped cluster: mapper captures awaiting the dispatcher's approval.
NEW = [
    # (n, name, material, floors, colour, lon, lat, status, code_body)
    (900, "Row house block", "brick", 2, "red", 77.5868, 12.9738, "confirmed", "R0WH"),
    (901, "Corner shop", "concrete", 1, "cream", 77.5874, 12.9744, "confirmed", "SH0P"),
    (902, "Community hall", "tin_sheet", 1, "blue", 77.5865, 12.9746, "confirmed", "HAB1"),
    (903, "Clinic", "mixed", 2, "green", 77.5884, 12.9752, "pending_review", None),
    (904, "Water pump house", "concrete", 1, "grey", 77.5878, 12.9758, "pending_review", None),
    (905, "Workshop", "wood", 1, "brown", 77.5889, 12.9739, "pending_review", None),
]

for n, name, material, floors, colour, lon, lat, status, body in NEW:
    sid = uid(n)
    if sid in existing_ids:
        continue
    half_lon, half_lat = 0.00012, 0.00010
    data["structures"].append({
        "id": sid, "zoneId": ZONE2, "code": make_code("NS", body) if body else None,
        "status": status,
        "footprint": {"type": "Polygon", "coordinates": [[
            [lon - half_lon, lat - half_lat], [lon + half_lon, lat - half_lat],
            [lon + half_lon, lat + half_lat], [lon - half_lon, lat + half_lat],
            [lon - half_lon, lat - half_lat],
        ]]},
        "centroid": {"type": "Point", "coordinates": [lon, lat]},
        "material": material, "floors": floors, "colour": colour,
        "landmarkName": name, "source": "mapper", "bootstrapConfidence": None,
        "mergedInto": None, "needsVerification": False, "lastVerified": None,
        "verificationMethod": None, "createdBy": uid(25),
    })
    # one entrance per new structure
    ent_id = uid(n + 50)
    data["entrances"].append({
        "id": ent_id, "structureId": sid, "label": "Main entrance", "isPrimary": True,
        "location": {"type": "Point", "coordinates": [lon, lat - 0.00010]},
    })
    # two units per new structure
    for k in (1, 2):
        data["units"].append({
            "id": uid(n * 10 + k + 3000), "structureId": sid, "number": k,
            "label": f"{name} · {k}", "entranceId": ent_id if k == 1 else None,
            "status": "active",
        })

# --------------------------------------------------- two more zone-001 builds
EXTRA_ZONE1 = [
    # (n, code_body, name, material, floors, colour, lon, lat)
    (910, "CANT", "Canteen", "brick", 2, "orange", 77.59129, 12.970875),
    (911, "ANEX", "Library annex", "concrete", 3, "white", 77.59070, 12.971475),
]
for n, body, name, material, floors, colour, lon, lat in EXTRA_ZONE1:
    sid = uid(n)
    if sid in existing_ids:
        continue
    code = make_code("RV", body)
    half_lon, half_lat = 0.00012, 0.00010
    data["structures"].append({
        "id": sid, "zoneId": uid(1), "code": code, "status": "confirmed",
        "footprint": {"type": "Polygon", "coordinates": [[
            [lon - half_lon, lat - half_lat], [lon + half_lon, lat - half_lat],
            [lon + half_lon, lat + half_lat], [lon - half_lon, lat + half_lat],
            [lon - half_lon, lat - half_lat],
        ]]},
        "centroid": {"type": "Point", "coordinates": [lon, lat]},
        "material": material, "floors": floors, "colour": colour,
        "landmarkName": name, "source": "mapper", "bootstrapConfidence": None,
        "mergedInto": None, "needsVerification": False,
        "lastVerified": "2026-11-25T10:00:00Z", "verificationMethod": "mapper_visit",
        "createdBy": uid(25),
    })
    ent_id = uid(n + 50)
    data["entrances"].append({
        "id": ent_id, "structureId": sid, "label": f"{name} entrance", "isPrimary": True,
        "location": {"type": "Point", "coordinates": [lon, lat - 0.00010]},
    })
    for k in (1, 2):
        data["units"].append({
            "id": uid(n * 10 + k + 3000), "structureId": sid, "number": k,
            "label": f"{name} · {k}", "entranceId": ent_id if k == 1 else None,
            "status": "active",
        })

# service records for the new units (derive structure_id in the loader)
for base in (900, 901, 902, 903, 910, 911):
    u = uid(base * 10 + 1 + 3000)
    if not any(r["unitId"] == u for r in data["serviceRecords"]):
        data["serviceRecords"].append({
            "id": uid(base + 7000), "unitId": u,
            "type": "water", "source": "shared_tap",
            "supplyHours": 5, "quality": "fair", "sharedWithCount": 6,
        })

# ------------------------------------------------------------- resident side
for n, unit_n in ((980, 901), (981, 903)):
    dev = uid(n)
    if dev not in {d["id"] for d in data["devices"]}:
        data["devices"].append({"id": dev, "accountId": None,
                                "label": f"Resident phone {n}", "kind": "resident"})
    rb = uid(n + 20)
    if rb not in {r["id"] for r in data["residentBindings"]}:
        data["residentBindings"].append({
            "id": rb, "deviceId": dev,
            "unitId": uid(unit_n * 10 + 1 + 3000), "status": "active",
        })

# ------------------------------------------------------ real walking graph
# Published network for the North cluster (zone 002), linking both gates to the
# three approved doors. Zone 001 is left without a published graph so the
# project's graph build/publish smoke tests stay deterministic.
NODES = {
    "n-north": (77.5875, 12.9740), "n-w1": (77.5875, 12.9744),
    "n-j1": (77.5871, 12.9742), "n-e900": (77.5868, 12.9737),
    "n-e901": (77.5874, 12.9743), "n-w2": (77.5875, 12.9748),
    "n-well": (77.5880, 12.9750), "n-e902": (77.5865, 12.9745),
}
PAIRS = [
    ("n-north", "n-w1"), ("n-w1", "n-e901"), ("n-w1", "n-j1"),
    ("n-j1", "n-e900"), ("n-j1", "n-w2"), ("n-w2", "n-well"),
    ("n-w2", "n-e902"),
]
edges = {}
for i, (a, b) in enumerate(PAIRS, start=1):
    edges[f"edge-{i:03d}"] = {
        "source": a, "target": b,
        "weight": haversine_m(NODES[a], NODES[b]),
        "traceIds": [f"trace-seed-{i:03d}"],
    }

graph = {
    "id": uid(800),
    "zoneId": ZONE2,
    "status": "published",
    "versionNumber": 1,
    "nodes": {k: {"lon": v[0], "lat": v[1]} for k, v in NODES.items()},
    "edges": edges,
    "entranceSnaps": {
        uid(950): {"nodeId": "n-e900", "distance": 0.0},
        uid(951): {"nodeId": "n-e901", "distance": 0.0},
        uid(952): {"nodeId": "n-e902", "distance": 0.0},
    },
    "accessPointSnaps": {
        AP_NORTH: {"nodeId": "n-north", "distance": 0.0},
        AP_WELL: {"nodeId": "n-well", "distance": 0.0},
    },
    "traceCount": len(PAIRS),
    "metrics": {
        "nodeCount": len(NODES), "edgeCount": len(edges),
        "components": 1, "routableEntrances": 3,
        "fixesUsed": 412, "fixesFilteredLowAccuracy": 17,
    },
    "publishedAt": "2026-11-25T12:00:00Z",
    "createdBy": uid(25),
}
data["graphVersions"] = [graph]

SEED.write_text(json.dumps(data, indent=2) + "\n")

print(f"zones={len(data['zones'])} structures={len(data['structures'])} "
      f"entrances={len(data['entrances'])} units={len(data['units'])} "
      f"services={len(data['serviceRecords'])} bindings={len(data['residentBindings'])} "
      f"edges={len(edges)}")
print("new codes:", [s["code"] for s in data["structures"] if s["id"] in {uid(910), uid(911)}])
