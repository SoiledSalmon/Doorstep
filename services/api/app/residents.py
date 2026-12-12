"""One-time location claims, resident bindings, and simulated dispatch intake."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
import secrets
from typing import Annotated, Literal
from urllib.parse import urlencode
from uuid import UUID, uuid4, uuid5

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, AwareDatetime
from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.client_address import client_address
from app.code_module import spoken_form
from app.config import settings
from app.database import get_registry_db
from app.errors import error_response
from app.live import append_event
from app.models import (Account, AccountRole, AuditLog, ClaimCode, Device, DeviceKind, Incident, IncidentStatus,
                        IncidentTimeline, ResidentBinding, ResidentClaimLimit, SosReceipt, Structure,
                        StructureStatus, Unit)
from app.security import get_current_account, require_reviewer, require_role
from app.zone_scope import assigned_zones

router = APIRouter()
claim_issuer = require_role(AccountRole.admin, AccountRole.mapper)
dispatch_roles = (AccountRole.admin, AccountRole.dispatcher)
terminal_incident = (IncidentStatus.cancelled, IncidentStatus.closed)
Intent = Annotated[UUID, Header(alias="Idempotency-Key")]


def signed(value: str) -> str:
    return hmac.new(settings.secret_key.encode(), value.encode(), sha256).hexdigest()


def token_for(device):
    return f"{device.id}.{signed(f'resident:{device.id}:{device.resident_auth_nonce}')}"


def authenticates(device, header):
    return (device.kind == DeviceKind.resident and not device.revoked and device.resident_auth_nonce is not None
            and hmac.compare_digest(header.encode(), ("Bearer " + token_for(device)).encode()))


async def current_resident(authorization: str = Header(""), db: AsyncSession = Depends(get_registry_db)):
    try:
        key = UUID(authorization.removeprefix("Bearer ").split(".", 1)[0])
    except ValueError:
        raise HTTPException(401, detail="UNAUTHENTICATED") from None
    device = await db.get(Device, key)
    if not device or not authenticates(device, authorization):
        raise HTTPException(401, detail="UNAUTHENTICATED")
    return device


async def authenticated_reporter(db, header):
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer":
        raise HTTPException(401)
    if token.count(".") == 1:
        return await current_resident("Bearer " + token, db)
    return await get_current_account(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token), db)


class ClaimRequest(BaseModel):
    claimCode: str = Field(pattern=r"^[0-9]{6}$")
    deviceId: UUID
    deviceLabel: str = Field(default="Resident device", max_length=60)


class Fix(BaseModel):
    lon: float = Field(ge=-180, le=180)
    lat: float = Field(ge=-90, le=90)
    accuracyM: float = Field(ge=0)
    capturedAt: AwareDatetime


class SosRequest(BaseModel):
    bindingId: UUID
    pressedAt: AwareDatetime
    position: Fix | None = None


def confirmed_location(unit, structure):
    return unit.status == "active" and structure.status == StructureStatus.confirmed and bool(structure.code)


def binding_data(binding, unit, structure):
    code = structure.code or ""
    return {"id": binding.id, "unitId": unit.id, "status": binding.status, "code": code, "unitNumber": unit.number,
            "unitLabel": unit.label, "spokenForm": spoken_form(code, unit.number) if code else "",
            "createdAt": binding.bound_at, "registeredLocationRetired": not confirmed_location(unit, structure)}


async def get_location(db, unit_id, *, lock=False):
    query = select(Unit, Structure).join(Structure).where(Unit.id == unit_id)
    if lock:
        query = query.with_for_update(of=Unit)
    return (await db.execute(query)).one_or_none()


@router.post("/units/{unit_id}/claim-codes", status_code=201)
async def issue_claim(unit_id: UUID, intent: Intent, request: Request, db: AsyncSession = Depends(get_registry_db),
                      actor: Account = Depends(claim_issuer)):
    location = await get_location(db, unit_id, lock=True)
    if not location:
        raise HTTPException(404)
    unit, structure = location
    if structure.zone_id not in await assigned_zones(db, actor.id):
        return error_response("ZONE_NOT_ASSIGNED", status_code=403)
    if not confirmed_location(unit, structure):
        return error_response("CODE_NOT_ISSUED_YET", status_code=409)

    claim_id = uuid5(actor.id, f"claim:{unit.id}:{intent}")
    claim = await db.get(ClaimCode, claim_id)
    now = datetime.now(timezone.utc)
    if not claim:
        for _ in range(8):
            try:
                async with db.begin_nested():
                    claim = ClaimCode(id=claim_id, unit_id=unit.id, code=f"{secrets.randbelow(1000000):06d}",
                                      expires_at=now + timedelta(minutes=15))
                    db.add(claim)
                    await db.flush()
                break
            except IntegrityError:
                claim = None
        if claim is None:
            return error_response("SERVER_BUSY", status_code=503)
        db.add(AuditLog(account_id=actor.id, action="resident.claim_issued", target_type="unit", target_id=unit.id,
                        details={}))
    elif claim.expires_at <= now:
        return error_response("CLAIM_CODE_EXPIRED", status_code=410)
    elif claim.used_at:
        return error_response("CLAIM_CODE_USED", status_code=409)
    url = str(request.base_url).rstrip("/")
    qr = "doorstep://claim?" + urlencode({"c": claim.code, "s": url})
    result = {"unitId": unit.id, "claimCode": claim.code, "qrPayload": qr, "expiresAt": claim.expires_at}
    await db.commit()
    return JSONResponse(jsonable_encoder(result), status_code=201, headers={"Cache-Control": "no-store"})


async def check_attempt_limits(db, device_id, host, now):
    window = int(now.timestamp()) // 600
    # The source limit covers clients changing their device ID on every attempt.
    allowed = True
    for value, max_attempts in ((f"host:{host}", 100), (f"device:{device_id}", 5)):
        key = signed("claim-limit:" + value)
        upsert = insert(ResidentClaimLimit).values(scope=key, window=window, attempts=1)
        attempts = await db.scalar(upsert.on_conflict_do_update(
            index_elements=[ResidentClaimLimit.scope, ResidentClaimLimit.window],
            set_={"attempts": ResidentClaimLimit.attempts + 1}
        ).returning(ResidentClaimLimit.attempts))
        allowed = allowed and attempts <= max_attempts
    await db.execute(delete(ResidentClaimLimit).where(ResidentClaimLimit.window < window - 1))
    return allowed


@router.post("/residents/claims", status_code=201)
async def redeem_claim(body: ClaimRequest, intent: Intent, request: Request, authorization: str = Header(""),
                       db: AsyncSession = Depends(get_registry_db)):
    if intent.version != 4:
        return error_response("VALIDATION_ERROR", "Use a random UUID as the claim intent.", status_code=422)
    now = datetime.now(timezone.utc)
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                     {"key": "resident:" + str(body.deviceId)})
    claim = await db.scalar(select(ClaimCode).where(ClaimCode.code == body.claimCode).with_for_update())
    replay = (claim and claim.used_by_device_id == body.deviceId and claim.redeem_intent == intent
              and claim.used_at and claim.used_at > now - timedelta(minutes=10))
    if not replay:
        allowed = await check_attempt_limits(db, body.deviceId, await client_address(request), now)
        if not allowed:
            await db.commit()
            response = error_response("RATE_LIMITED", status_code=429)
            response.headers["Retry-After"] = str(600 - int(now.timestamp()) % 600)
            return response

    failure = None
    if claim is None:
        failure = ("CLAIM_CODE_INVALID", 404)
    elif not replay and claim.used_at:
        failure = ("CLAIM_CODE_USED", 409)
    elif not replay and claim.expires_at <= now:
        failure = ("CLAIM_CODE_EXPIRED", 410)
    if failure:
        await db.commit()
        return error_response(failure[0], status_code=failure[1])

    location = await get_location(db, claim.unit_id)
    if not location or not confirmed_location(*location):
        await db.commit()
        return error_response("CODE_NOT_ISSUED_YET", status_code=409)
    unit, structure = location
    device = await db.get(Device, body.deviceId)
    if device is not None and not replay and not authenticates(device, authorization):
        await db.commit()
        return error_response("DEVICE_OWNED_BY_OTHER", status_code=409)
    if device is None:
        device = Device(id=body.deviceId, kind=DeviceKind.resident, label=body.deviceLabel.strip() or "Resident device",
                        resident_auth_nonce=uuid4())
        db.add(device)
        await db.flush()
    binding = await db.scalar(select(ResidentBinding).where(
        ResidentBinding.unit_id == unit.id, ResidentBinding.device_id == device.id).with_for_update())
    if replay and (device.revoked or not binding or binding.status != "active"):
        return error_response("BINDING_REVOKED", status_code=401)
    if not replay:
        if not binding:
            binding = ResidentBinding(unit_id=unit.id, device_id=device.id, status="active")
            db.add(binding)
        elif binding.status != "active":
            binding.status, binding.revoked_at, binding.revoked_by, binding.bound_at = "active", None, None, now
        claim.used_at, claim.used_by_device_id, claim.redeem_intent = now, device.id, intent
        await db.flush()
    peers = await db.scalar(select(func.count(ResidentBinding.id)).where(
        ResidentBinding.unit_id == unit.id, ResidentBinding.status == "active", ResidentBinding.id != binding.id))
    result = {"deviceToken": token_for(device), "binding": binding_data(binding, unit, structure), "peerCount": peers}
    await db.commit()
    return JSONResponse(jsonable_encoder(result), status_code=201, headers={"Cache-Control": "no-store"})


@router.get("/residents/me")
async def bindings(db: AsyncSession = Depends(get_registry_db), device: Device = Depends(current_resident)):
    rows = await db.execute(select(ResidentBinding, Unit, Structure)
        .join(Unit, ResidentBinding.unit_id == Unit.id).join(Structure, Unit.structure_id == Structure.id).where(
        ResidentBinding.device_id == device.id).order_by(ResidentBinding.bound_at))
    return {"bindings": [binding_data(*row) for row in rows]}


@router.delete("/residents/me/bindings/{binding_id}", status_code=204)
async def unbind(binding_id: UUID, db: AsyncSession = Depends(get_registry_db),
                 device: Device = Depends(current_resident)):
    binding = await db.get(ResidentBinding, binding_id, with_for_update=True)
    if not binding or binding.device_id != device.id:
        raise HTTPException(404)
    if binding.status == "active":
        binding.status, binding.revoked_by, binding.revoked_at = "revoked", "resident_device", datetime.now(timezone.utc)
        await db.commit()
    return Response(status_code=204)


@router.get("/residents/me/bindings/{binding_id}/peers")
async def binding_peers(binding_id: UUID, db: AsyncSession = Depends(get_registry_db),
                        device: Device = Depends(current_resident)):
    binding = await db.get(ResidentBinding, binding_id)
    if not binding or binding.device_id != device.id or binding.status != "active":
        raise HTTPException(404)
    peers = await db.execute(select(ResidentBinding, Device.label).join(Device).where(
        ResidentBinding.unit_id == binding.unit_id, ResidentBinding.id != binding.id,
        ResidentBinding.status == "active", Device.revoked.is_(False)).order_by(ResidentBinding.bound_at))
    return [{"bindingId": peer.id, "deviceLabel": label, "createdAt": peer.bound_at} for peer, label in peers]


@router.delete("/residents/me/bindings/{binding_id}/peers/{peer_id}", status_code=204)
async def revoke_peer(binding_id: UUID, peer_id: UUID, db: AsyncSession = Depends(get_registry_db),
                      device: Device = Depends(current_resident)):
    if binding_id == peer_id:
        raise HTTPException(404)
    # Row order prevents deadlocks if peers try to revoke each other at the same time.
    rows = (await db.scalars(select(ResidentBinding).where(ResidentBinding.id.in_([binding_id, peer_id]))
                             .order_by(ResidentBinding.id).with_for_update())).all()
    bindings = {row.id: row for row in rows}
    binding, peer = bindings.get(binding_id), bindings.get(peer_id)
    if (not binding or binding.device_id != device.id or binding.status != "active"
            or not peer or peer.unit_id != binding.unit_id):
        raise HTTPException(404)
    if peer.status == "active":
        peer.status, peer.revoked_by, peer.revoked_at = "revoked", "resident_device", datetime.now(timezone.utc)
        db.add(AuditLog(action="resident.peer_revoked", target_type="resident_binding", target_id=peer.id,
                        details={"byBindingId": str(binding.id)}))
        await db.commit()
    return Response(status_code=204)


@router.post("/sos", status_code=201)
async def send_sos(body: SosRequest, intent: Intent, db: AsyncSession = Depends(get_registry_db),
                   device: Device = Depends(current_resident)):
    binding = await db.get(ResidentBinding, body.bindingId, with_for_update=True)
    if not binding or binding.device_id != device.id or binding.status != "active":
        return error_response("BINDING_REVOKED", status_code=401)
    digest = signed("sos:" + body.model_dump_json())
    existing = await db.get(SosReceipt, (binding.id, intent))
    if existing:
        if existing.request_hash != digest:
            return error_response("IDEMPOTENCY_KEY_REUSED", status_code=422)
        incident = await db.get(Incident, existing.incident_id)
        already_open = existing.already_open
    else:
        incident = await db.scalar(select(Incident).where(
            Incident.resident_binding_id == binding.id, Incident.status.not_in(terminal_incident),
        ).order_by(Incident.created_at.desc()).limit(1))
        already_open = incident is not None
        if not incident:
            position = body.position
            incident = Incident(client_id=uuid4(), source="sos", resident_binding_id=binding.id, unit_id=binding.unit_id,
                                sos_device_position=position.model_dump(mode="json")
                                if position else None, sos_gps_available=position is not None, location_method="sos")
            db.add(incident)
            await db.flush()
            db.add(IncidentTimeline(incident_id=incident.id, event_type="incident.created", actor_type="system",
                                    details={"source": "sos"}))
            await append_event(db, "incident.created", {"incidentId": str(incident.id), "status": "new"}, dispatch_roles)
        db.add(SosReceipt(binding_id=binding.id, intent=intent, incident_id=incident.id,
                          request_hash=digest, already_open=already_open))
    result = {"incidentId": incident.id, "alreadyOpen": already_open, "receivedAt": incident.created_at}
    await db.commit()
    return JSONResponse(jsonable_encoder(result), status_code=200 if already_open else 201,
                        headers={"Cache-Control": "no-store"})


class RevokeBindings(BaseModel):
    reason: Literal["removal_request", "device_lost", "admin"]
    bindingIds: list[UUID] | None = Field(None, max_length=100)


@router.post("/units/{unit_id}/resident-bindings/revocation")
async def revoke_unit_bindings(unit_id: UUID, body: RevokeBindings, intent: Intent,
                               actor: Account = Depends(require_reviewer), db: AsyncSession = Depends(get_registry_db)):
    if not await db.get(Unit, unit_id, with_for_update=True):
        raise HTTPException(404)
    receipt_id = uuid5(actor.id, f"revoke-bindings:{unit_id}:{intent}")
    receipt = await db.get(AuditLog, receipt_id)
    identity = signed(body.model_dump_json())
    if receipt:
        if receipt.details["requestHash"] != identity:
            return error_response("IDEMPOTENCY_KEY_REUSED", status_code=422)
        return {"revokedBindingIds": receipt.details["revokedBindingIds"]}
    selection = select(ResidentBinding).where(ResidentBinding.unit_id == unit_id)
    if body.bindingIds is not None:
        selection = selection.where(ResidentBinding.id.in_(body.bindingIds))
    bindings = (await db.scalars(selection.order_by(ResidentBinding.id).with_for_update())).all()
    ids = []
    now = datetime.now(timezone.utc)
    for binding in bindings:
        if binding.status == "active":
            binding.status, binding.revoked_by, binding.revoked_at = "revoked", actor.role.value, now
            ids.append(str(binding.id))
    db.add(AuditLog(id=receipt_id, account_id=actor.id, action="resident.unit_revocation", target_type="unit",
                    target_id=unit_id, details={"requestHash": identity, "reason": body.reason, "revokedBindingIds": ids}))
    await db.commit()
    return {"revokedBindingIds": ids}
