from typing import Annotated
"""Validate legacy operation payloads before writing them to the registry."""
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, create_model


class StrictPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Point(StrictPayload):
    type: Literal["Point"]
    coordinates: tuple[float, float]


class Polygon(StrictPayload):
    type: Literal["Polygon"]
    coordinates: list[list[tuple[float, float]]]


class Line(StrictPayload):
    type: Literal["LineString"]
    coordinates: list[tuple[float, float]]


class Fix(StrictPayload):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    accuracyM: float = Field(ge=0)
    capturedAt: datetime


class Gap(StrictPayload):
    from_: datetime
    to: datetime

    model_config = ConfigDict(extra="forbid", alias_generator=lambda field: field.removesuffix("_"))


def payload_model(name, required, optional=None):
    fields = {key: (type_, ...) for key, type_ in required.items()}
    fields.update({key: (type_ | None, None) for key, type_ in (optional or {}).items()})
    return create_model(name, __base__=StrictPayload, **fields)


ID = {"id": UUID}
LOCATION = {"location": Point}
STRUCTURE = {"structureId": UUID}
STRUCTURE_FIELDS = {"footprint": Polygon, "centroid": Point, "material": str, "colour": str}
ENTRANCE_FIELDS = {"label": str, "isPrimary": bool, **LOCATION}
UNIT_FIELDS = {"number": int, "label": str, "entranceId": UUID}
SERVICE_FIELDS = {"type": str, "source": str, "supplyHours": int, "quality": str, "sharedWithCount": int}

PAYLOADS = {
    "structure.create": payload_model("StructureCreate", ID | {"zoneId": UUID} | STRUCTURE_FIELDS, {"floors": int, "landmarkName": str}),
    "structure.update": payload_model("StructureUpdate", ID, STRUCTURE_FIELDS | {"floors": int, "landmarkName": str}),
    "structure.delete": payload_model("StructureDelete", ID),
    "entrance.create": payload_model("EntranceCreate", ID | STRUCTURE | {"label": str} | LOCATION, {"isPrimary": bool}),
    "entrance.update": payload_model("EntranceUpdate", ID, ENTRANCE_FIELDS),
    "entrance.delete": payload_model("EntranceDelete", ID),
    "unit.create": payload_model("UnitCreate", ID | STRUCTURE | {"number": int, "label": str}, {"entranceId": UUID}),
    "unit.update": payload_model("UnitUpdate", ID, UNIT_FIELDS),
    "unit.delete": payload_model("UnitDelete", ID),
    "service.create": payload_model("ServiceCreate", ID | STRUCTURE | {"unitId": UUID} |
                                    {key: value for key, value in SERVICE_FIELDS.items() if key != "sharedWithCount"},
                                    {"sharedWithCount": int}),
    "service.update": payload_model("ServiceUpdate", ID, SERVICE_FIELDS),
    "service.delete": payload_model("ServiceDelete", ID),
    "trace.submit": payload_model("TraceSubmit", ID | STRUCTURE | {"geometry": Line, "fixes": list[Fix]},
                                  {"startAccessPointId": UUID, "endEntranceId": UUID, "gaps": list[Gap]}),
    "photo.attach": payload_model("PhotoAttach", ID | STRUCTURE | {"sha256": str, "sizeBytes": int, "contentType": str}),
    "task.complete": payload_model("TaskComplete", {"taskId": UUID}, {"verificationMethod": str}),
    "grievance.create": payload_model("GrievanceCreate", ID | STRUCTURE | {"clientId": UUID, "source": str},
                                     {"weight": float, "position": Point, "photoIds": list[UUID], "description": str}),
}


class WalkCapture(StrictPayload):
    traceId: UUID
    zoneId: UUID
    purpose: Literal["walk", "evidence"]
    startedAt: datetime
    endedAt: datetime | None = None
    complete: bool
    startAccessPointId: UUID | None = None
    endEntranceId: UUID | None = None
    fixes: list[Fix] = Field(max_length=20_000)
    gaps: list[Gap] = Field(default_factory=list)


class StructureCapture(StrictPayload):
    structureId: UUID
    zoneId: UUID
    pin: Fix
    footprint: Polygon | None = None
    material: Literal["concrete", "brick", "tin_sheet", "wood", "tarpaulin", "mixed", "other", "unknown"] = "unknown"
    floors: int | None = Field(None, ge=0, le=50)
    colour: str | None = Field(None, max_length=30)
    landmarkName: str | None = Field(None, max_length=80)
    photoMissing: bool = False


class CandidateConfirm(StrictPayload):
    structureId: UUID
    adjustedFootprint: Polygon | None = None
    material: Literal["concrete", "brick", "tin_sheet", "wood", "tarpaulin", "mixed", "other", "unknown"] | None = None
    floors: int | None = Field(None, ge=0, le=50)
    colour: str | None = Field(None, max_length=30)
    landmarkName: str | None = Field(None, max_length=80)
    photoMissing: bool = False


class CandidateReject(StrictPayload):
    structureId: UUID
    reason: Literal["no_building", "wrong_shape", "duplicate_of_other", "other"]
    note: str | None = Field(None, max_length=300)


class EntranceCapture(StrictPayload):
    entranceId: UUID
    structureId: UUID
    label: str = Field(max_length=60)
    isPrimary: bool
    location: Fix
    baseVersion: int | None = None
    photoMissing: bool = False


class UnitCapture(StrictPayload):
    unitId: UUID
    structureId: UUID
    number: int = Field(ge=1, le=999)
    label: str | None = Field(None, max_length=60)
    entranceId: UUID | None = None
    baseVersion: int | None = None


class PhotoDeclaration(StrictPayload):
    photoId: UUID
    kind: Literal["building", "entrance", "unit", "evidence"]
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    sizeBytes: int = Field(ge=1, le=5 * 1024 * 1024)
    capturedAt: datetime


class PhotoCapture(StrictPayload):
    ownerType: Literal["structure", "entrance", "unit", "task", "grievance"]
    ownerId: UUID
    photo: PhotoDeclaration


def validated_payload(operation: str, payload: dict) -> dict:
    schema = PAYLOADS.get(operation)
    if operation == "structure.create" and "id" not in payload:
        schema = StructureCapture
    elif operation == "structure.update" and "structureId" in payload:
        details = payload_model("EditableFields", {}, {
            "material": Literal["concrete", "brick", "tin_sheet", "wood", "tarpaulin", "mixed", "other", "unknown"],
            "floors": Annotated[int, Field(ge=0, le=50)], "colour": Annotated[str, Field(max_length=30)],
            "landmarkName": Annotated[str, Field(max_length=80)],
        })
        schema = payload_model("StructureEdit", {"structureId": UUID, "baseVersion": int, "fields": details}, {"footprint": Polygon})
    elif operation == "candidate.confirm":
        schema = CandidateConfirm
    elif operation == "candidate.reject":
        schema = CandidateReject
    elif operation == "entrance.upsert":
        schema = EntranceCapture
    elif operation == "unit.upsert":
        schema = UnitCapture
    elif operation == "trace.submit" and "id" not in payload:
        schema = WalkCapture
    elif operation == "photo.attach" and "id" not in payload:
        schema = PhotoCapture
    elif operation == "task.complete" and "result" in payload:
        schema = payload_model("TaskResult", {"taskId": UUID, "result": Literal[
            "verified_unchanged", "corrected", "not_found", "demolished", "could_not_visit"
        ]}, {"note": str, "position": Fix, "evidencePhotoIds": list[UUID]})
    elif operation == "grievance.create" and "input" in payload:
        from app.grievances import Report
        schema = payload_model("GrievanceCapture", {"grievanceId": UUID, "input": Report})
    elif operation == "service_record.upsert":
        schema = payload_model("ServiceRecordUpsert", {"serviceRecordId": UUID,
            "type": Literal["water", "electricity", "sanitation", "drainage", "waste", "other"],
            "source": Annotated[str, Field(min_length=1, max_length=40)]}, {
                "structureId": UUID, "unitId": UUID, "supplyHours": Annotated[float, Field(ge=0, le=24)],
                "quality": Literal["good", "fair", "poor", "none"],
                "sharedWithCount": Annotated[int, Field(ge=0)],
            })
    elif operation == "service_record.verify":
        schema = payload_model("ServiceRecordVerify", {"serviceRecordId": UUID, "stillTrue": bool})
    if schema is None:
        raise ValueError("Unsupported sync operation")
    return schema.model_validate(payload).model_dump(mode="json", by_alias=True, exclude_unset=True)
