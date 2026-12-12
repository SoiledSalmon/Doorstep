from fastapi import APIRouter, Depends, HTTPException, status, Header, Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from datetime import datetime, timezone
from sqlalchemy.dialects.postgresql import insert
from pydantic import BaseModel, Field
from typing import Optional, List
import uuid

from app.database import get_registry_db
from app.security import get_current_account, require_admin, require_mapper, require_staff, AccountRole
from app.models import Device, DeviceKind, Account, AuditLog
from app.errors import error_response, ErrorCode

router = APIRouter(prefix="/devices", tags=["devices"])


class DeviceRegisterRequest(BaseModel):
    deviceId: uuid.UUID = Field(..., description="Client-generated device UUID")
    label: str = Field(..., max_length=60)
    appVersion: Optional[str] = None


class DeviceRegisterResponse(BaseModel):
    id: str
    label: str
    kind: str
    revoked: bool
    createdAt: str
    registeredAt: str
    status: str
    accountId: str | None = None


class DeviceListResponse(BaseModel):
    data: List[DeviceRegisterResponse]
    nextCursor: Optional[str] = None


class DeviceRevokeRequest(BaseModel):
    deviceId: str


def device_response(device):
    return DeviceRegisterResponse(
        id=str(device.id), label=device.label, kind=device.kind.value, revoked=device.revoked,
        status="revoked" if device.revoked else "active", createdAt=device.created_at.isoformat(),
        registeredAt=device.created_at.isoformat(), accountId=str(device.account_id) if device.account_id else None,
    )


@router.post("", response_model=DeviceRegisterResponse, status_code=201)
async def register_device(
    request: DeviceRegisterRequest,
    response: Response,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_mapper),
):
    """Register one device UUID to one mapper account."""
    created = await db.scalar(
        insert(Device).values(id=request.deviceId, account_id=account.id, label=request.label, kind=DeviceKind.mapper)
        .on_conflict_do_nothing(index_elements=[Device.id]).returning(Device)
    )
    if created is None:
        device = await db.get(Device, request.deviceId)
        if device.account_id != account.id or device.kind != DeviceKind.mapper:
            return error_response("DEVICE_OWNED_BY_OTHER", status_code=409)
        response.status_code = 200
        return device_response(device)

    db.add(AuditLog(
        account_id=account.id, action="device.register", target_type="device", target_id=created.id,
        details={"label": created.label, "kind": created.kind.value},
    ))
    await db.commit()
    return device_response(created)


@router.get("", response_model=DeviceListResponse)
async def list_devices(
    cursor: Optional[str] = None,
    limit: int = 50,
    account_id: Optional[str] = None,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_admin),
):
    """List devices (admin only)."""
    query = select(Device).order_by(Device.created_at.desc())

    if account_id:
        query = query.where(Device.account_id == uuid.UUID(account_id))

    if cursor:
        try:
            cursor_uuid = uuid.UUID(cursor)
            query = query.where(Device.id < cursor_uuid)
        except ValueError:
            pass

    query = query.limit(limit + 1)
    result = await db.execute(query)
    devices = result.scalars().all()

    has_more = len(devices) > limit
    if has_more:
        devices = devices[:limit]
        next_cursor = str(devices[-1].id)
    else:
        next_cursor = None

    return DeviceListResponse(
        data=[device_response(device) for device in devices],
        nextCursor=next_cursor,
    )


async def revoke_and_audit(db, device_id, account):
    device = await db.get(Device, device_id, with_for_update=True)
    if not device:
        raise HTTPException(404)
    counts = {"pendingOps": device.pending_ops_count, "pendingPhotos": device.pending_photos_count,
              "pendingConsents": device.pending_consents_count}
    if device.pending_reported_at:
        counts["reportedAt"] = device.pending_reported_at
    if not device.revoked:
        device.revoked = True
        device.revoked_at = datetime.now(timezone.utc)
        db.add(AuditLog(account_id=account.id, action="device.revoke", target_type="device", target_id=device.id,
                        details={"pendingOpsCount": counts["pendingOps"], "pendingPhotosCount": counts["pendingPhotos"],
                                 "pendingConsentsCount": counts["pendingConsents"]}))
    result = {"device": device_response(device), "atRisk": counts}
    await db.commit()
    return result


@router.post("/{device_id}/revoke")
async def revoke_device(device_id: uuid.UUID, intent: uuid.UUID = Header(alias="Idempotency-Key"),
                        db: AsyncSession = Depends(get_registry_db), account: Account = Depends(require_admin)):
    return await revoke_and_audit(db, device_id, account)


@router.post("/revoke", include_in_schema=False)
async def revoke_legacy(request: DeviceRevokeRequest, db: AsyncSession = Depends(get_registry_db),
                        account: Account = Depends(require_admin)):
    result = await revoke_and_audit(db, uuid.UUID(request.deviceId), account)
    counts = result["atRisk"]
    return {"status": "revoked", "pendingOpsCount": counts["pendingOps"], "pendingPhotosCount": counts["pendingPhotos"]}


# X-Device-Id check middleware would be applied globally
# For now, we document that endpoints requiring device auth should check this header
# The middleware in middleware.py handles DEVICE_REVOKED check

async def verify_device_not_revoked(
    x_device_id: str = Header(..., alias="X-Device-Id"),
    db: AsyncSession = Depends(get_registry_db),
) -> Device:
    """Dependency to verify device is not revoked."""
    try:
        device_id = uuid.UUID(x_device_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid X-Device-Id")

    result = await db.execute(select(Device).where(Device.id == device_id))
    device = result.scalar_one_or_none()

    if not device:
        raise HTTPException(status_code=404, detail="Device not found")

    if device.revoked:
        raise HTTPException(
            status_code=403,
            detail="DEVICE_REVOKED",
        )

    return device