from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File, Header
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from pydantic import BaseModel, Field
from typing import Optional
import uuid
import hashlib
import os
import shutil
from datetime import datetime, timezone

from app.database import get_registry_db
from app.security import get_current_account, require_staff
from app.devices import verify_device_not_revoked
from app.models import Photo, Structure, Device, Account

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

    await db.commit()

    return PhotoUploadResponse(id=str(photo.id), status="uploaded")


@router.get("/{photo_id}")
async def get_photo(
    photo_id: str,
    thumbnail: bool = False,
    db: AsyncSession = Depends(get_registry_db),
):
    """Get photo (original or thumbnail)."""
    from fastapi.responses import FileResponse

    photo_uuid = uuid.UUID(photo_id)
    result = await db.execute(select(Photo).where(Photo.id == photo_uuid))
    photo = result.scalar_one_or_none()

    if not photo or photo.deleted_at:
        raise HTTPException(status_code=404, detail="Photo not found")

    path = photo.thumbnail_path if thumbnail else photo.original_path
    if not path or not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Photo file not found")

    return FileResponse(path, media_type=photo.content_type)


@router.delete("/{photo_id}", response_model=PhotoDeleteResponse)
async def delete_photo(
    photo_id: str,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_staff),
):
    """Delete photo (GP-07: reviewers can flag for removal)."""
    photo_uuid = uuid.UUID(photo_id)
    result = await db.execute(select(Photo).where(Photo.id == photo_uuid))
    photo = result.scalar_one_or_none()

    if not photo:
        raise HTTPException(status_code=404, detail="Photo not found")

    # Soft delete
    photo.deleted_at = func.now()
    await db.commit()

    return PhotoDeleteResponse(id=str(photo.id), status="deleted")


# Import Account for the delete endpoint
from app.models import Account