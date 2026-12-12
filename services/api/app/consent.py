from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from pydantic import BaseModel, Field, model_validator
from typing import Literal, Optional, List
import uuid
from datetime import datetime, timezone

from app.database import get_registry_db
from app.security import require_dispatcher, require_mapper
from app.devices import verify_device_not_revoked
from app.errors import error_response
from app.models import Account, Device, Incident, IncidentStatus, ResidentBinding, Structure, Unit
from app.residents import current_resident, signed
from app.zone_scope import assigned_zones
from app.config import settings
import httpx

router = APIRouter(tags=["consent"])


async def call_vault(
    endpoint: str, method: str = "GET", json_data: Optional[dict] = None,
    idempotency_key: str | None = None,
) -> dict:

    """Call the vault service."""
    async with httpx.AsyncClient(timeout=5.0) as client:
        headers = {"Authorization": f"Bearer {settings.vault_service_token}"}
        if idempotency_key is not None:
            headers["Idempotency-Key"] = idempotency_key
        url = f"{settings.vault_base_url}{endpoint}"
        if method == "GET":
            resp = await client.get(url, headers=headers, params=json_data)
        else:
            resp = await client.post(url, headers=headers, json=json_data)
        resp.raise_for_status()
        return resp.json()


async def require_unit_scope(db, account, unit_id):
    zone_id = await db.scalar(select(Structure.zone_id).join(Unit).where(Unit.id == unit_id))
    if zone_id is None:
        raise HTTPException(status_code=404)
    if zone_id not in await assigned_zones(db, account.id):
        raise HTTPException(status_code=403, detail="ZONE_NOT_ASSIGNED")


@router.get("/units/{unit_id}/consents")
async def list_unit_consents(
    unit_id: uuid.UUID,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_mapper),
):
    """List consent scopes for a unit (never returns identity values - PV-05)."""
    await require_unit_scope(db, account, unit_id)
    try:
        return await call_vault(f"/v1/units/{unit_id}/consents")
    except httpx.HTTPError:
        return vault_unavailable()


class PersonaFields(BaseModel, extra="forbid"):
    name: str | None = Field(None, max_length=80)
    phone: str | None = Field(None, max_length=20)
    notes: str | None = Field(None, max_length=500)


class ConsentCapture(BaseModel):
    unitId: uuid.UUID
    scopes: list[Literal["name", "phone", "notes"]] = Field(min_length=1)
    method: Literal["in_person_verbal", "in_person_written"]
    capturedAt: datetime
    persona: PersonaFields

    @model_validator(mode="after")
    def check_scopes(self):
        if len(set(self.scopes)) != len(self.scopes):
            raise ValueError("Each scope must appear once")
        if set(self.persona.model_dump(exclude_none=True)) - set(self.scopes):
            raise ValueError("Every supplied identity field requires consent")
        return self


@router.post("/consents", status_code=201)
async def capture_consent(
    request: ConsentCapture,
    key: str = Header(alias="Idempotency-Key", min_length=8, max_length=128),
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_mapper),
    device: Device = Depends(verify_device_not_revoked),
):
    if device.account_id != account.id or device.kind.value != "mapper":
        raise HTTPException(status_code=403)
    await require_unit_scope(db, account, request.unitId)
    data = request.model_dump(mode="json", exclude_none=True)
    data["unitRef"] = data.pop("unitId")
    data["capturedBy"] = str(account.id)
    try:
        result = await call_vault("/v1/consents", "POST", data, idempotency_key=key)
    except httpx.HTTPStatusError as error:
        if error.response.status_code in {404, 422}:
            if error.response.status_code == 422 and error.response.json().get("detail") == "Idempotency key reused":
                return error_response("IDEMPOTENCY_KEY_REUSED", status_code=422)
            raise HTTPException(status_code=error.response.status_code) from None
    except httpx.RequestError:
        pass
    else:
        return {"consentIds": result["consentIds"]}
    return vault_unavailable()


def vault_unavailable():
    response = error_response("VAULT_UNAVAILABLE", "Consent information is temporarily unavailable.", status_code=503)
    response.headers["Retry-After"] = "5"
    return response


@router.get("/incidents/{incident_id}/occupant-context")
async def occupant_context(
    incident_id: uuid.UUID,
    response: Response,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_dispatcher),
):
    response.headers["Cache-Control"] = "no-store"
    incident = await db.get(Incident, incident_id)
    if incident is None:
        raise HTTPException(status_code=404, headers={"Cache-Control": "no-store"})
    context = {"status": "not_located", "occupants": [], "checkedAt": datetime.now(timezone.utc)}
    if incident.unit_id is None or incident.status in (IncidentStatus.closed, IncidentStatus.cancelled):
        return context
    try:
        result = await call_vault("/v1/disclosures", "POST", {
            "unitRef": str(incident.unit_id),
            "incidentRef": str(incident.id),
            "requester": str(account.id),
            "purpose": "dispatch",
        })
    except httpx.HTTPError:
        return {**context, "status": "vault_unavailable"}
    allowed = {"name", "phone", "notes", "grantedScopes"}
    occupants = [{key: value for key, value in entry.items() if key in allowed and value is not None}
                 for entry in result["occupants"]]
    return {**context, "status": "granted" if occupants else "none_granted", "occupants": occupants}


class ConsentWithdrawal(BaseModel):
    personaRef: uuid.UUID
    scopes: list[Literal["name", "phone", "notes"]] | None = Field(None, min_length=1)
    deleteIdentity: bool = False


@router.post("/units/{unit_id}/consents/withdrawals")
async def withdraw_consent(
    unit_id: uuid.UUID,
    request: ConsentWithdrawal,
    key: str = Header(alias="Idempotency-Key", min_length=8, max_length=128),
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_mapper),
):
    await require_unit_scope(db, account, unit_id)
    data = request.model_dump(mode="json", exclude_none=True)
    data["unitRef"] = str(unit_id)
    data["requestedBy"] = {"kind": account.role.value, "id": str(account.id)}
    try:
        return await call_vault("/v1/withdrawals", "POST", data, idempotency_key=key)
    except httpx.HTTPStatusError as error:
        if error.response.status_code in {404, 422}:
            raise HTTPException(status_code=error.response.status_code) from None
    except httpx.RequestError:
        pass
    return vault_unavailable()


async def active_unit_ids(db, device_id):
    return (await db.scalars(select(ResidentBinding.unit_id).where(
        ResidentBinding.device_id == device_id, ResidentBinding.status == "active").order_by(ResidentBinding.unit_id))).all()


@router.get("/residents/me/consents")
async def resident_consents(response: Response, db: AsyncSession = Depends(get_registry_db),
                           device: Device = Depends(current_resident)):
    response.headers["Cache-Control"] = "no-store"
    results = []
    try:
        for unit in await active_unit_ids(db, device.id):
            results.extend(await call_vault(f"/v1/units/{unit}/consents"))
    except httpx.HTTPError:
        return vault_unavailable()
    return results


@router.post("/residents/me/consents/withdrawals")
async def resident_withdraw(body: ConsentWithdrawal, response: Response,
                            key: str = Header(alias="Idempotency-Key", min_length=8, max_length=128),
                            db: AsyncSession = Depends(get_registry_db), device: Device = Depends(current_resident)):
    response.headers["Cache-Control"] = "no-store"
    for unit in await active_unit_ids(db, device.id):
        payload = {**body.model_dump(mode="json", exclude_none=True), "unitRef": str(unit),
                   "requestedBy": {"kind": "resident_device", "id": str(device.id)}}
        scoped = signed(f"withdraw:{unit}:{device.id}:{key}")
        try:
            return await call_vault("/v1/withdrawals", "POST", payload, idempotency_key=scoped)
        except httpx.HTTPStatusError as error:
            if error.response.status_code == 404:
                continue
            if error.response.status_code == 422:
                return error_response("IDEMPOTENCY_KEY_REUSED", status_code=422)
            return vault_unavailable()
        except httpx.RequestError:
            return vault_unavailable()
    raise HTTPException(404, headers={"Cache-Control": "no-store"})
