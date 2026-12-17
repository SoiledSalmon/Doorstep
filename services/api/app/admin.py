from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from app.database import get_registry_db
from app.security import require_admin
from app.models import Account
from app.live import require_console
from app.public_address import current_address, qr_payload
import structlog

logger = structlog.get_logger()

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/public-address")
async def get_public_address(
    request: Request,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_console),
):
    base_url, since = await current_address(db)
    if base_url == "http://localhost:8080":
        base_url = str(request.base_url).rstrip("/")
    return {"baseUrl": base_url, "since": since, "qrPayload": qr_payload(base_url)}


@router.post("/demo-reset")
async def demo_reset(
    include_field_capture: bool = False,
    db: AsyncSession = Depends(get_registry_db),
    admin: Account = Depends(require_admin),
):
    """Restore seed state; keep field capture unless include_field_capture=true."""
    from app.seed_loader import load_seed, clear_field_capture

    if include_field_capture:
        await clear_field_capture(db)

    await load_seed(include_field_capture=False)

    # Emit live event
    logger.info("demo_reset", include_field_capture=include_field_capture, admin_id=str(admin.id))

    return {"status": "reset complete", "includeFieldCapture": include_field_capture}
