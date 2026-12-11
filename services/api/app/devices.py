from fastapi import APIRouter, Depends, HTTPException, status, Header
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from pydantic import BaseModel, Field
from typing import Optional, List
import uuid

from app.database import get_registry_db
from app.security import get_current_account, require_admin, require_staff, AccountRole
from app.models import Device, DeviceKind, Account, AuditLog
from app.errors import error_response, ErrorCode

router = APIRouter(prefix="/devices", tags=["devices"])


class DeviceRegisterRequest(BaseModel):
    deviceId: str = Field(..., description="Client-generated device UUID")
    label: str = Field(..., max_length=60)
    appVersion: Optional[str] = None


class DeviceRegisterResponse(BaseModel):
    id: str
    label: str
    kind: str
    revoked: bool
    createdAt: str


class DeviceListResponse(BaseModel):
    data: List[DeviceRegisterResponse]
    nextCursor: Optional[str] = None


class DeviceRevokeRequest(BaseModel):
    deviceId: str


@router.post("", response_model=DeviceRegisterResponse, status_code=201)
async def register_device(
    request: DeviceRegisterRequest,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_staff),
):
    """Register the mapper's phone (client-generated device ID); idempotent on deviceId."""
    device_id = uuid.UUID(request.deviceId)

    # Check if device already exists (idempotent)
    result = await db.execute(select(Device).where(Device.id == device_id))
    existing = result.scalar_one_or_none()

    if existing:
        # Update label if provided
        if request.label:
            existing.label = request.label
        if request.appVersion:
            # Could store app version in a separate field
            pass
        await db.commit()
        await db.refresh(existing)
        device = existing
    else:
        # Determine kind from account role
        kind = DeviceKind.mapper if account.role in (AccountRole.admin, AccountRole.mapper) else DeviceKind.resident
        device = Device(
            id=device_id,
            account_id=account.id,
            label=request.label,
            kind=kind,
        )
        db.add(device)
        await db.commit()
        await db.refresh(device)

    # Audit log
    audit = AuditLog(
        account_id=account.id,
        action="device.register",
        target_type="device",
        target_id=device.id,
        details={"label": device.label, "kind": device.kind.value},
    )
    db.add(audit)
    await db.commit()

    return DeviceRegisterResponse(
        id=str(device.id),
        label=device.label,
        kind=device.kind.value,
        revoked=device.revoked,
        createdAt=device.created_at.isoformat(),
    )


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
        data=[
            DeviceRegisterResponse(
                id=str(d.id),
                label=d.label,
                kind=d.kind.value,
                revoked=d.revoked,
                createdAt=d.created_at.isoformat(),
            )
            for d in devices
        ],
        nextCursor=next_cursor,
    )


@router.post("/revoke")
async def revoke_device(
    request: DeviceRevokeRequest,
    x_device_id: Optional[str] = Header(None, alias="X-Device-Id"),
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_admin),
):
    """Revoke a device (records last pending counts in audit)."""
    device_id = uuid.UUID(request.deviceId)

    result = await db.execute(select(Device).where(Device.id == device_id))
    device = result.scalar_one_or_none()

    if not device:
        raise HTTPException(status_code=404, detail="Device not found")

    # Record pending counts before revoking
    pending_ops = device.pending_ops_count
    pending_photos = device.pending_photos_count

    device.revoked = True
    device.revoked_at = func.now()

    # Audit log with at-risk counts (PV-06)
    audit = AuditLog(
        account_id=account.id,
        action="device.revoke",
        target_type="device",
        target_id=device.id,
        details={
            "label": device.label,
            "pendingOpsCount": pending_ops,
            "pendingPhotosCount": pending_photos,
            "pendingConsentsCount": device.pending_consents_count,
            "revokedBy": account.username,
        },
    )
    db.add(audit)
    await db.commit()

    return {"status": "revoked", "pendingOpsCount": pending_ops, "pendingPhotosCount": pending_photos}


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