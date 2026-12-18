"""Seed loader - loads fixtures/seed/*.json into the database.

Run: python -m app.seed_loader [--include-field-capture]
"""
import asyncio
import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from sqlalchemy import select, delete, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import RegistrySessionLocal
from app.models import (
    Account, AccountRole, AccountZone, Device, DeviceKind, Zone, AccessPoint,
    Structure, StructureStatus, Entrance, Unit, ServiceRecord,
    Trace, Photo, DuplicateCandidate, DuplicateDecision, RetiredCode,
    SyncOperation, ChangeLog, AuditLog, GraphVersion,
    Incident, IncidentStatus, IncidentTimeline, IncidentLock, LockStatus,
    LocationShareToken, ResponderToken, ResponderOutcomeRecord,
    ClaimCode, ResidentBinding, Task, TaskPriority, TaskStatus,
    Grievance, GrievanceStatus, ImageryRun, ImageryRunStatus,
    LiveEvent, IdempotencyKey,
)
from app.security import hash_password
from app.graph import recompute_snaps
from app.walk_graph import build_trace_graph


def uid(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


async def seed_campus_graph(db, campus):
    zone = campus["zones"][0]
    zone_id = uuid.UUID(zone["id"])
    # Recreate the importer's synthetic one-second fixes from the sampled OSM paths.
    start = datetime(2026, 12, 17, 12, tzinfo=timezone.utc)
    traces = []
    for row in campus["traces"]:
        points = row["points"]
        fixes = [{"lon": lon, "lat": lat, "accuracyM": 5,
                  "capturedAt": (start + timedelta(seconds=i)).isoformat()}
                 for i, (lon, lat) in enumerate(points)]
        traces.append(Trace(id=uuid.UUID(row["id"]), zone_id=zone_id, fixes=fixes,
                            geometry={"type": "LineString", "coordinates": points},
                            started_at=start, ended_at=start + timedelta(seconds=len(points) - 1)))
    db.add_all(traces)
    await db.flush()
    nodes, edges, metrics = build_trace_graph(traces, zone["boundary"])
    graph = GraphVersion(zone_id=zone_id, version_number=1, status="published",
                         published_at=datetime.now(timezone.utc), trace_count=len(traces),
                         nodes=nodes, edges=edges, metrics=metrics)
    await recompute_snaps(db, graph)
    if not graph.metrics["routableEntrances"]:
        raise ValueError("RVCE seed has no reachable entrances")
    db.add(graph)


async def load_seed(include_field_capture: bool = False):
    """Load seed data from fixtures."""
    async with RegistrySessionLocal() as db:
        # Check if already seeded
        result = await db.execute(select(func.count(Account.id)))
        if result.scalar() > 0 and not include_field_capture:
            print("Database already seeded. Use --include-field-capture to re-seed.")
            return

        # Load seed files
        seed_dir = Path("/app/fixtures/seed")
        registry_file = seed_dir / "registry.json"

        if not registry_file.exists():
            print(f"Seed file not found: {registry_file}")
            return

        with open(registry_file) as f:
            registry_data = json.load(f)
        campus = json.loads((seed_dir / "rvce.json").read_bytes())
        for key in ("zones", "accessPoints", "structures", "entrances"):
            registry_data[key].extend(campus[key])

        print("Loading zones...")
        for zone_data in registry_data.get("zones", []):
            zone = Zone(
                id=uuid.UUID(zone_data["id"]),
                name=zone_data["name"],
                code_prefix=zone_data["codePrefix"],
                boundary=zone_data["boundary"],
            )
            db.add(zone)

        print("Loading access points...")
        for ap_data in registry_data.get("accessPoints", []):
            ap = AccessPoint(
                id=uuid.UUID(ap_data["id"]),
                zone_id=uuid.UUID(ap_data["zoneId"]),
                label=ap_data["label"],
                kind=ap_data["kind"],
                location=ap_data["location"],
            )
            db.add(ap)

        print("Loading accounts...")
        for acc_data in registry_data.get("accounts", []):
            acc = Account(
                id=uuid.UUID(acc_data["id"]),
                username=acc_data["username"],
                password_hash=hash_password(settings.seed_admin_password) if acc_data["username"] == "admin" else hash_password("changeme"),
                role=AccountRole(acc_data["role"]),
            )
            db.add(acc)

        print("Loading devices...")
        for dev_data in registry_data.get("devices", []):
            dev = Device(
                id=uuid.UUID(dev_data["id"]),
                account_id=uuid.UUID(dev_data["accountId"]) if dev_data["accountId"] else None,
                label=dev_data["label"],
                kind=DeviceKind(dev_data["kind"]),
            )
            db.add(dev)

        print("Loading structures...")
        for struct_data in registry_data.get("structures", []):
            struct = Structure(
                id=uuid.UUID(struct_data["id"]),
                zone_id=uuid.UUID(struct_data["zoneId"]),
                code=struct_data.get("code"),
                status=StructureStatus(struct_data["status"]),
                footprint=struct_data["footprint"],
                centroid=struct_data["centroid"],
                material=struct_data["material"],
                floors=struct_data["floors"],
                colour=struct_data["colour"],
                landmark_name=struct_data.get("landmarkName"),
                source=struct_data["source"],
                bootstrap_confidence=struct_data.get("bootstrapConfidence"),
                merged_into=uuid.UUID(struct_data["mergedInto"]) if struct_data.get("mergedInto") else None,
                needs_verification=struct_data.get("needsVerification", False),
                last_verified=datetime.fromisoformat(struct_data["lastVerified"].replace("Z", "+00:00")) if struct_data.get("lastVerified") else None,
                verification_method=struct_data.get("verificationMethod"),
                created_by=uuid.UUID(struct_data["createdBy"]) if struct_data.get("createdBy") else None,
            )
            db.add(struct)

        print("Loading entrances...")
        for ent_data in registry_data.get("entrances", []):
            ent = Entrance(
                id=uuid.UUID(ent_data["id"]),
                structure_id=uuid.UUID(ent_data["structureId"]),
                label=ent_data["label"],
                is_primary=ent_data["isPrimary"],
                location=ent_data["location"],
                photo_id=uuid.UUID(ent_data["photoId"]) if ent_data.get("photoId") else None,
            )
            db.add(ent)

        print("Loading units...")
        for unit_data in registry_data.get("units", []):
            unit = Unit(
                id=uuid.UUID(unit_data["id"]),
                structure_id=uuid.UUID(unit_data["structureId"]),
                number=unit_data["number"],
                label=unit_data["label"],
                entrance_id=uuid.UUID(unit_data["entranceId"]) if unit_data.get("entranceId") else None,
                status=unit_data.get("status", "active"),
            )
            db.add(unit)

        await db.flush()

        db.add_all([
            AccountZone(account_id=uuid.UUID(account["id"]), zone_id=uuid.UUID(zone["id"]))
            for account in registry_data.get("accounts", [])
            if account["role"] == "mapper"
            for zone in registry_data.get("zones", [])
        ])

        print("Loading service records...")
        for svc_data in registry_data.get("serviceRecords", []):
            # Get unit to derive structure_id
            unit_id = uuid.UUID(svc_data["unitId"])
            unit_result = await db.execute(select(Unit).where(Unit.id == unit_id))
            unit = unit_result.scalar_one_or_none()
            if not unit:
                print(f"Warning: Unit {unit_id} not found for service record {svc_data['id']}")
                continue

            svc = ServiceRecord(
                id=uuid.UUID(svc_data["id"]),
                structure_id=unit.structure_id,
                unit_id=unit_id,
                type=svc_data["type"],
                source=svc_data["source"],
                supply_hours=svc_data["supplyHours"],
                quality=svc_data["quality"],
                shared_with_count=svc_data["sharedWithCount"],
            )
            db.add(svc)

        print("Loading retired codes...")
        for rc_data in registry_data.get("retiredCodes", []):
            # Look up structure by replacementCode first, then by the retired code itself
            structure_id = None
            if rc_data.get("replacementCode"):
                struct_result = await db.execute(select(Structure).where(Structure.code == rc_data["replacementCode"]))
                struct = struct_result.scalar_one_or_none()
                if struct:
                    structure_id = struct.id
            
            if not structure_id:
                # Try looking up by the retired code itself
                struct_result = await db.execute(select(Structure).where(Structure.code == rc_data["code"]))
                struct = struct_result.scalar_one_or_none()
                if struct:
                    structure_id = struct.id

            rc = RetiredCode(
                id=uuid.uuid4(),
                code=rc_data["code"],
                structure_id=structure_id,
                reason=rc_data["reason"],
                replacement_code=rc_data.get("replacementCode"),
                retired_at=datetime.fromisoformat(rc_data["retiredAt"].replace("Z", "+00:00")),
            )
            db.add(rc)

        print("Loading duplicate candidates...")
        for dc_data in registry_data.get("duplicateCandidates", []):
            dc = DuplicateCandidate(
                id=uuid.UUID(dc_data["id"]),
                structure_a_id=uuid.UUID(dc_data["structureAId"]),
                structure_b_id=uuid.UUID(dc_data["structureBId"]),
                decision=DuplicateDecision(dc_data["decision"]) if dc_data.get("decision") else None,
                decided_by=uuid.UUID(dc_data["decidedBy"]) if dc_data.get("decidedBy") else None,
                decided_at=datetime.fromisoformat(dc_data["decidedAt"].replace("Z", "+00:00")) if dc_data.get("decidedAt") else None,
                signals=dc_data.get("signals", []),
            )
            db.add(dc)

        print("Loading resident bindings...")
        for rb_data in registry_data.get("residentBindings", []):
            rb = ResidentBinding(
                id=uuid.UUID(rb_data["id"]),
                device_id=uuid.UUID(rb_data["deviceId"]),
                unit_id=uuid.UUID(rb_data["unitId"]),
                status=rb_data.get("status", "active"),
            )
            db.add(rb)

        print("Loading walking graph versions...")
        for gv_data in registry_data.get("graphVersions", []):
            gv = GraphVersion(
                id=uuid.UUID(gv_data["id"]),
                zone_id=uuid.UUID(gv_data["zoneId"]),
                status=gv_data["status"],
                version_number=gv_data["versionNumber"],
                nodes=gv_data["nodes"],
                edges=gv_data["edges"],
                entrance_snaps=gv_data.get("entranceSnaps", {}),
                access_point_snaps=gv_data.get("accessPointSnaps", {}),
                trace_count=gv_data.get("traceCount", 0),
                metrics=gv_data.get("metrics"),
                published_at=datetime.fromisoformat(gv_data["publishedAt"].replace("Z", "+00:00")) if gv_data.get("publishedAt") else None,
                created_by=uuid.UUID(gv_data["createdBy"]) if gv_data.get("createdBy") else None,
            )
            db.add(gv)

        await seed_campus_graph(db, campus)
        await db.commit()
        print("Seed data loaded successfully!")


async def clear_field_capture(db: AsyncSession):
    """Clear field capture data (structures, entrances, units, traces, photos, etc.)"""
    # Delete in order of dependencies
    await db.execute(delete(Photo))
    await db.execute(delete(Trace))
    await db.execute(delete(ServiceRecord))
    await db.execute(delete(Unit))
    await db.execute(delete(Entrance))
    await db.execute(delete(Structure))
    await db.execute(delete(DuplicateCandidate))
    await db.execute(delete(RetiredCode))
    await db.execute(delete(ResidentBinding))
    await db.execute(delete(ClaimCode))
    await db.execute(delete(Task))
    await db.execute(delete(Grievance))
    await db.execute(delete(ImageryRun))
    await db.execute(delete(IncidentTimeline))
    await db.execute(delete(IncidentLock))
    await db.execute(delete(ResponderOutcomeRecord))
    await db.execute(delete(ResponderToken))
    await db.execute(delete(LocationShareToken))
    await db.execute(delete(Incident))
    await db.execute(delete(GraphVersion))
    await db.execute(delete(SyncOperation))
    await db.execute(delete(ChangeLog))
    await db.execute(delete(AuditLog))
    await db.execute(delete(LiveEvent))
    await db.execute(delete(IdempotencyKey))
    await db.commit()
    print("Field capture data cleared.")


async def main():
    include_field_capture = "--include-field-capture" in sys.argv

    async with RegistrySessionLocal() as db:
        if include_field_capture:
            await clear_field_capture(db)
        await load_seed(include_field_capture)


if __name__ == "__main__":
    asyncio.run(main())
