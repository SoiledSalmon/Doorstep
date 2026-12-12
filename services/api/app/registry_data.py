"""Registry shapes shared by the zone snapshot and sync pull."""

def version(record):
    return int(record.updated_at.timestamp() * 1_000_000)


def structure_data(record):
    return {
        "id": record.id, "zoneId": record.zone_id, "status": record.status.value,
        "code": record.code, "centroid": record.centroid, "footprint": record.footprint,
        "source": record.source, "version": version(record),
        "needsVerification": record.needs_verification, "material": record.material,
        "lastVerified": record.last_verified, "verificationMethod": record.verification_method,
        "floors": record.floors, "colour": record.colour, "landmarkName": record.landmark_name,
        "bootstrapConfidence": record.bootstrap_confidence, "bootstrapOutcome": record.bootstrap_outcome,
        "photoMissing": record.photo_missing, "mergedInto": record.merged_into,
        "createdAt": record.created_at, "updatedAt": record.updated_at,
    }


def entrance_data(record):
    return {
        "id": record.id, "structureId": record.structure_id, "label": record.label,
        "isPrimary": record.is_primary, "location": record.location, "photoId": record.photo_id,
        "routable": record.snapped_node_id is not None, "photoMissing": record.photo_missing, "snapDistanceM": record.snapped_distance,
        "version": version(record),
    }


def unit_data(record):
    return {
        "id": record.id, "structureId": record.structure_id, "number": record.number,
        "label": record.label, "entranceId": record.entrance_id, "status": record.status,
        "version": version(record),
    }


def photo_data(record):
    return {
        "id": record.id, "structureId": record.structure_id, "sha256": record.sha256,
        "sizeBytes": record.size_bytes, "uploadedAt": record.uploaded_at,
    }


def structure_detail(record):
    return {
        **structure_data(record),
        "entrances": [entrance_data(item) for item in record.entrances],
        "units": [unit_data(item) for item in record.units],
        "photoIds": [item.id for item in record.photos if not item.deleted_at],
    }



def retired_code_data(record):
    return {"code": record.code, "reason": record.reason, "replacementCode": record.replacement_code,
            "retiredAt": record.retired_at}



def service_data(record):
    return {"id": record.id, "structureId": record.structure_id, "unitId": record.unit_id, "type": record.type,
            "source": record.source, "supplyHours": record.supply_hours, "quality": record.quality,
            "sharedWithCount": record.shared_with_count, "status": "archived" if record.archived_at else "active",
            "lastVerified": record.last_verified, "verificationMethod": record.verification_method}


def zone_data(zone):
    return {"id": zone.id, "name": zone.name, "codePrefix": zone.code_prefix, "boundary": zone.boundary,
            "createdAt": zone.created_at, "updatedAt": zone.updated_at or zone.created_at}


def access_point_data(point):
    return {"id": point.id, "zoneId": point.zone_id, "label": point.label, "kind": point.kind,
            "location": point.location, "status": "archived" if point.archived_at else "active"}
