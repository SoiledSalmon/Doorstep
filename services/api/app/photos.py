from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File, Header, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from pydantic import BaseModel, Field
from typing import Literal, Optional
from pathlib import Path
from uuid import uuid5
import uuid
import hashlib
import os
import shutil
from io import BytesIO
from PIL import Image, ImageOps, UnidentifiedImageError
from app.errors import error_response
from datetime import datetime, timezone

from app.database import get_registry_db
from app.security import get_current_account, require_reviewer, require_staff
from app.registry_edits import lock_cursor, log_entities
from app.registry_query import can_view
from app.devices import verify_device_not_revoked
from app.models import AuditLog, Grievance, Photo, ResidentBinding, Structure, Device, Account, Entrance
from app.residents import authenticated_reporter

router = APIRouter(prefix="/photos", tags=["photos"])

PHOTO_DIR = "/app/photos"
MAX_PHOTO_SIZE = 5 * 1024 * 1024  # 5MB
ALLOWED_TYPES = {"image/jpeg", "image/png", "image/webp"}


class PhotoAttachRequest(BaseModel):
    id: str
    structureId: str
    sha256: str
    sizeBytes: int
    contentType: str


class PhotoAttachResponse(BaseModel):
    id: str
    uploadUrl: str


class PhotoUploadResponse(BaseModel):
    id: str
    status: str


class PhotoDeleteResponse(BaseModel):
    id: str
    status: str


@router.post("/attach", response_model=PhotoAttachResponse, status_code=201)
async def attach_photo(
    request: PhotoAttachRequest,
    db: AsyncSession = Depends(get_registry_db),
    device: Device = Depends(verify_device_not_revoked),
):
    """Declare a photo for upload (photo.attach sync op)."""
    # Verify structure exists
    struct_result = await db.execute(select(Structure).where(Structure.id == uuid.UUID(request.structureId)))
    structure = struct_result.scalar_one_or_none()
    if not structure:
        raise HTTPException(status_code=404, detail="Structure not found")

    # Check if photo with this SHA256 already exists (SY-11)
    existing = await db.execute(select(Photo).where(Photo.sha256 == request.sha256))
    existing_photo = existing.scalar_one_or_none()
    if existing_photo:
        if not existing_photo.deleted_at:
            return PhotoAttachResponse(id=str(existing_photo.id), uploadUrl=f"/photos/{existing_photo.id}/upload")
        # If deleted, allow re-upload
        existing_photo.deleted_at = None
        existing_photo.uploaded_at = None
        await db.commit()
        return PhotoAttachResponse(id=str(existing_photo.id), uploadUrl=f"/photos/{existing_photo.id}/upload")

    # Validate content type
    if request.contentType not in ALLOWED_TYPES:
        raise HTTPException(status_code=422, detail="Unsupported content type")

    # Validate size
    if request.sizeBytes > MAX_PHOTO_SIZE:
        raise HTTPException(status_code=422, detail="Photo exceeds maximum size (5MB)")

    photo = Photo(
        id=uuid.UUID(request.id),
        structure_id=uuid.UUID(request.structureId),
        uploaded_by=device.id,
        sha256=request.sha256,
        original_path="",
        thumbnail_path="",
        size_bytes=request.sizeBytes,
        content_type=request.contentType,
    )
    db.add(photo)
    await db.commit()

    return PhotoAttachResponse(id=str(photo.id), uploadUrl=f"/photos/{photo.id}/upload")


@router.put("/{photo_id}/upload", response_model=PhotoUploadResponse)
async def upload_photo(
    photo_id: str,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_registry_db),
    device: Device = Depends(verify_device_not_revoked),
):
    """Upload photo file with SHA-256 verification."""
    photo_uuid = uuid.UUID(photo_id)

    result = await db.execute(select(Photo).where(Photo.id == photo_uuid))
    photo = result.scalar_one_or_none()

    if not photo:
        raise HTTPException(status_code=404, detail="Photo not found")

    if photo.deleted_at:
        raise HTTPException(status_code=410, detail="Photo was deleted")

    # Read file and compute SHA-256
    content = await file.read()
    if len(content) > MAX_PHOTO_SIZE:
        raise HTTPException(status_code=422, detail="File exceeds maximum size")

    computed_sha256 = hashlib.sha256(content).hexdigest()
    if computed_sha256 != photo.sha256:
        raise HTTPException(status_code=422, detail="SHA-256 mismatch")

    # Save original
    original_path = os.path.join(PHOTO_DIR, "originals", f"{photo.id}.jpg")
    os.makedirs(os.path.dirname(original_path), exist_ok=True)
    with open(original_path, "wb") as f:
        f.write(content)

    # Generate thumbnail (simplified - in production use Pillow)
    thumbnail_path = os.path.join(PHOTO_DIR, "thumbnails", f"{photo.id}.jpg")
    os.makedirs(os.path.dirname(thumbnail_path), exist_ok=True)
    # For now, just copy as thumbnail
    shutil.copy2(original_path, thumbnail_path)

    # Update photo record
    photo.original_path = original_path
    photo.thumbnail_path = thumbnail_path
    photo.uploaded_at = func.now()
    photo.uploaded_by = device.id

    # The first photo of a building becomes its door photo, so responders and
    # staff see the same view the mapper captured. Later photos stay in the gallery.
    entrance = await db.scalar(select(Entrance).where(
        Entrance.structure_id == photo.structure_id, Entrance.is_primary.is_(True),
    ).order_by(Entrance.created_at).limit(1))
    if entrance and not entrance.photo_id:
        entrance.photo_id = photo.id
        entrance.photo_missing = False

    await db.commit()

    return PhotoUploadResponse(id=str(photo.id), status="uploaded")


@router.put("/{photo_id}", status_code=201)
async def upload_declared_photo(
    photo_id: uuid.UUID,
    request: Request,
    sha256: str = Header(alias="X-Content-Sha256", pattern=r"^[a-f0-9]{64}$"),
    authorization: str = Header(""),
    db: AsyncSession = Depends(get_registry_db),
):
    actor = await authenticated_reporter(db, authorization)
    photo = await db.get(Photo, photo_id, with_for_update=True)
    if not photo:
        return error_response("PHOTO_NOT_DECLARED", status_code=409)
    device = await db.get(Device, photo.uploaded_by) if photo.uploaded_by else None
    if isinstance(actor, Device):
        report = await db.scalar(select(Grievance).where(Grievance.source_device_id == actor.id,
                                 Grievance.photo_ids.contains([str(photo_id)])))
        binding = (report.report_info or {}).get("unitId") if report else None
        authorized = bool(binding and await db.scalar(select(ResidentBinding.id).where(
            ResidentBinding.device_id == actor.id, ResidentBinding.unit_id == uuid.UUID(binding),
            ResidentBinding.status == "active").limit(1)))
    else:
        authorized = bool(device and device.account_id == actor.id)
        if not authorized:
            authorized = bool(await db.scalar(select(Grievance.id).where(
                Grievance.source_account_id == actor.id, Grievance.photo_ids.contains([str(photo_id)])).limit(1)))
    if not authorized:
        return error_response("PHOTO_NOT_DECLARED", status_code=409)
    if device and device.revoked:
        return error_response("DEVICE_REVOKED", status_code=403)
    return await store_declared_jpeg(db, photo, request, sha256)


async def store_declared_jpeg(db, photo, request, sha256):
    if photo.deleted_at:
        return error_response("PHOTO_REMOVED", status_code=410)
    if request.headers.get("Content-Type", "").split(";")[0].strip().lower() != "image/jpeg":
        return error_response("UNSUPPORTED_MEDIA_TYPE", status_code=415)

    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > MAX_PHOTO_SIZE:
            return error_response("PHOTO_TOO_LARGE", status_code=413)
        content.extend(chunk)
    if len(content) != photo.size_bytes or sha256 != photo.sha256 or hashlib.sha256(content).hexdigest() != sha256:
        return error_response("PHOTO_ID_CONFLICT", status_code=409)
    if photo.uploaded_at:
        return Response(status_code=200)

    try:
        with Image.open(BytesIO(content), formats=["JPEG"]) as source:
            if source.width * source.height > 24_000_000:
                return error_response("PHOTO_TOO_LARGE", status_code=413)
            oriented = ImageOps.exif_transpose(source).convert("RGB")
            # Re-encode only pixels so neither EXIF nor other source metadata is carried forward.
            image = Image.new("RGB", oriented.size)
            image.paste(oriented)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError):
        return error_response("UNSUPPORTED_MEDIA_TYPE", status_code=415)

    original_path = os.path.join(PHOTO_DIR, "originals", f"{photo.id}.jpg")
    thumbnail_path = os.path.join(PHOTO_DIR, "thumbnails", f"{photo.id}.jpg")
    os.makedirs(os.path.dirname(original_path), exist_ok=True)
    os.makedirs(os.path.dirname(thumbnail_path), exist_ok=True)
    image.save(original_path, "JPEG", quality=90)
    image.thumbnail((360, 360))
    image.save(thumbnail_path, "JPEG", quality=85)
    photo.original_path = original_path
    photo.thumbnail_path = thumbnail_path
    photo.uploaded_at = func.now()
    await db.commit()
    return Response(status_code=201)


@router.get("/{photo_id}")
async def get_photo(
    photo_id: str,
    thumbnail: bool | None = None,
    variant: str = "thumbnail",
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_staff),
):
    """Get photo (original or thumbnail)."""
    from fastapi.responses import FileResponse

    photo_uuid = uuid.UUID(photo_id)
    result = await db.execute(select(Photo).where(Photo.id == photo_uuid))
    photo = result.scalar_one_or_none()

    if not photo:
        raise HTTPException(status_code=404, detail="Photo not found")
    structure = await db.get(Structure, photo.structure_id)
    if not structure or not await can_view(db, account, structure.zone_id):
        raise HTTPException(status_code=404, detail="Photo not found")
    if photo.deleted_at:
        return error_response("PHOTO_REMOVED", status_code=410)

    use_thumbnail = thumbnail if thumbnail is not None else variant == "thumbnail"
    path = photo.thumbnail_path if use_thumbnail else photo.original_path
    if not path or not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Photo file not found")

    return FileResponse(path, media_type=photo.content_type)


PhotoReason = Literal["face", "person", "private_interior", "other"]


class FlagRequest(BaseModel):
    reason: PhotoReason


@router.post("/{photo_id}/flags", status_code=201)
async def flag_photo(photo_id: uuid.UUID, body: FlagRequest, intent: uuid.UUID = Header(alias="Idempotency-Key"),
                     db: AsyncSession = Depends(get_registry_db), account: Account = Depends(require_staff)):
    photo = await db.get(Photo, photo_id, with_for_update=True)
    if not photo or photo.deleted_at:
        raise HTTPException(404)
    structure = await db.get(Structure, photo.structure_id)
    if not structure or not await can_view(db, account, structure.zone_id):
        raise HTTPException(404)
    key = uuid5(account.id, f"flag-photo:{photo_id}:{intent}")
    existing = await db.get(AuditLog, key)
    if existing and existing.details["reason"] != body.reason:
        return error_response("IDEMPOTENCY_KEY_REUSED", status_code=422)
    if not existing:
        db.add(AuditLog(id=key, account_id=account.id, action="photo.flagged", target_type="photo",
                        target_id=photo.id, details={"reason": body.reason}))
    await db.commit()
    return {"status": "flagged"}


@router.delete("/{photo_id}", status_code=204)
async def delete_photo(photo_id: uuid.UUID, reason: PhotoReason, db: AsyncSession = Depends(get_registry_db),
                       account: Account = Depends(require_reviewer)):
    await lock_cursor(db)
    photo = await db.get(Photo, photo_id, with_for_update=True)
    if not photo:
        raise HTTPException(404)
    if not photo.deleted_at:
        photo.deleted_at = datetime.now(timezone.utc)
        structure = await db.get(Structure, photo.structure_id)
        await log_entities(db, structure.zone_id, account.id, [("photos", photo.id, "DELETE")])
        db.add(AuditLog(account_id=account.id, action="photo.removed", target_type="photo",
                        target_id=photo.id, details={"reason": reason}))
    await db.commit()
    # Keep the tombstone if a disk error interrupts cleanup, so a retry can finish safely.
    for folder in ("originals", "thumbnails"):
        (Path(PHOTO_DIR) / folder / (str(photo_id) + ".jpg")).unlink(missing_ok=True)
    return Response(status_code=204)
