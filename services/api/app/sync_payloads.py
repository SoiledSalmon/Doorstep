"""Validate legacy operation payloads before writing them to the registry."""
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, create_model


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
    lat: float
    lon: float
    accuracyM: float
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


def validated_payload(operation: str, payload: dict) -> dict:
    schema = PAYLOADS.get(operation)
    if schema is None:
        raise ValueError("Unsupported sync operation")
    return schema.model_validate(payload).model_dump(mode="json", by_alias=True, exclude_unset=True)
