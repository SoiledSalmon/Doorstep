from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from app.database import get_registry_db
from app.security import require_admin
from app.models import Account
import structlog

logger = structlog.get_logger()

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/public-address")
async def get_public_address():
    """Get the current public address (set by tunnel script)."""
    # Read from file written by tunnel script
    try:
        with open("/tmp/public_address.txt", "r") as f:
            address = f.read().strip()
        return {"publicAddress": address}
    except FileNotFoundError:
        return {"publicAddress": None}


@router.post("/internal/public-address-changed")
async def public_address_changed(address: str):
    """Internal endpoint called by tunnel script when address changes."""
    # Write to file for GET /admin/public-address
    with open("/tmp/public_address.txt", "w") as f:
        f.write(address)

    # Emit live event
    from app.main import app
    # In a real implementation, this would emit a live event
    logger.info("public_address_changed", address=address)

    return {"status": "ok"}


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