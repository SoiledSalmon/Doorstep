from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from pydantic import BaseModel, Field
from typing import Optional, List
import uuid
from datetime import datetime, timezone

from app.database import get_registry_db
from app.security import get_current_account, require_dispatcher, require_staff
from app.models import Account
from app.config import settings
import httpx

router = APIRouter(prefix="/consent", tags=["consent"])


class ConsentViewResponse(BaseModel):
    personaRef: str
    grantedScopes: List[str]
    capturedAt: str
    withdrawnAt: Optional[str]


class DisclosureResponse(BaseModel):
    auditId: str
    occupants: List[dict]


async def call_vault(endpoint: str, method: str = "GET", json_data: Optional[dict] = None) -> dict:
    """Call the vault service."""
    async with httpx.AsyncClient(timeout=5.0) as client:
        headers = {"Authorization": f"Bearer {settings.vault_service_token}"}
        url = f"{settings.vault_base_url}{endpoint}"
        if method == "GET":
            resp = await client.get(url, headers=headers, params=json_data)
        else:
            resp = await client.post(url, headers=headers, json=json_data)
        resp.raise_for_status()
        return resp.json()


@router.get("/units/{unit_id}/consents", response_model=List[ConsentViewResponse])
async def list_unit_consents(
    unit_id: str,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_staff),
):
    """List consent scopes for a unit (never returns identity values - PV-05)."""
    return await call_vault(f"/v1/units/{unit_id}/consents")


@router.post("/disclosure", response_model=DisclosureResponse)
async def check_disclosure(
    unit_id: str = Query(..., alias="unitRef"),
    scopes_requested: Optional[List[str]] = Query(None),
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_dispatcher),
):
    """Check what dispatch may see for a unit (PV-01, PV-02, PV-03, PV-04)."""
    request_data = {
        "unitRef": unit_id,
        "requester": str(account.id),
        "purpose": "dispatch",
        "scopesRequested": scopes_requested or ["name", "phone", "notes"],
    }

    try:
        result = await call_vault("/v1/disclosures", method="POST", json_data=request_data)
        return DisclosureResponse(**result)
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 503:
            # PV-04: Vault down - dispatch continues without occupant context
            return DisclosureResponse(auditId=str(uuid.uuid4()), occupants=[])
        raise HTTPException(status_code=e.response.status_code, detail="Vault error")


# Admin endpoints for consent management
@router.post("/capture", status_code=201)
async def capture_consent(
    unit_ref: str,
    scopes: List[str],
    method: str,
    captured_by: str,
    captured_at: str,
    persona_ref: Optional[str] = None,
    persona_name: Optional[str] = None,
    persona_phone: Optional[str] = None,
    persona_notes: Optional[str] = None,
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_staff),
):
    """Capture consent (forwarded to vault - B8.3)."""
    request_data = {
        "unitRef": unit_ref,
        "scopes": scopes,
        "method": method,
        "capturedBy": captured_by,
        "capturedAt": captured_at,
    }
    if persona_ref:
        request_data["personaRef"] = persona_ref
    else:
        request_data["persona"] = {
            "name": persona_name,
            "phone": persona_phone,
            "notes": persona_notes,
        }

    return await call_vault("/v1/consents", method="POST", json_data=request_data)


@router.post("/withdraw")
async def withdraw_consent(
    persona_ref: str,
    unit_ref: str,
    scopes: Optional[List[str]] = None,
    delete_identity: bool = False,
    requested_by_kind: str = "mapper",
    requested_by_id: str = "",
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_staff),
):
    """Withdraw consent (forwarded to vault - B8.3)."""
    request_data = {
        "personaRef": persona_ref,
        "unitRef": unit_ref,
        "deleteIdentity": delete_identity,
        "requestedBy": {"kind": requested_by_kind, "id": requested_by_id},
    }
    if scopes:
        request_data["scopes"] = scopes

    return await call_vault("/v1/withdrawals", method="POST", json_data=request_data)