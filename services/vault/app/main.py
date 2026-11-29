from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
import structlog

from app.config import settings
from app.database import init_db, close_db, get_vault_db
from app.security import verify_service_token
from app.models import Persona, Consent, ConsentScope, ConsentStatus, DisclosureAudit, IdempotencyKey
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from pydantic import BaseModel, Field
from typing import Optional, List
from datetime import datetime, timezone
import uuid

structlog.configure(
    processors=[
        structlog.stdlib.filter_by_level,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.stdlib.PositionalArgumentsFormatter(),
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        structlog.processors.UnicodeDecoder(),
        structlog.processors.JSONRenderer(),
    ],
    context_class=dict,
    logger_factory=structlog.stdlib.LoggerFactory(),
    wrapper_class=structlog.stdlib.BoundLogger,
    cache_logger_on_first_use=True,
)

logger = structlog.get_logger()


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("vault_starting_up")
    await init_db()
    logger.info("vault_database_initialized")
    yield
    logger.info("vault_shutting_down")
    await close_db()


app = FastAPI(
    title="Doorstep Consent Vault",
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health_check(db: AsyncSession = Depends(get_vault_db)):
    """Health check for vault service."""
    try:
        await db.execute(select(1))
        return {"status": "healthy", "components": {"vault_db": "healthy"}}
    except Exception as e:
        logger.warning("vault_health_check_failed", error=str(e))
        return {"status": "unhealthy", "components": {"vault_db": "unhealthy"}}


# Pydantic models for API
class PersonaCreate(BaseModel):
    name: str = Field(..., max_length=80)
    phone: Optional[str] = Field(None, max_length=20)
    notes: Optional[str] = Field(None, max_length=500)


class ConsentCaptureRequest(BaseModel):
    unit_ref: str
    persona_ref: Optional[str] = None
    persona: Optional[PersonaCreate] = None
    scopes: List[ConsentScope] = Field(default_factory=list)
    method: str  # in_person_verbal, in_person_written
    captured_by: str  # Mapper account ID
    captured_at: datetime


class ConsentSummary(BaseModel):
    persona_ref: str
    scope: ConsentScope
    status: ConsentStatus
    captured_at: datetime
    withdrawn_at: Optional[datetime] = None


class WithdrawalRequest(BaseModel):
    persona_ref: str
    unit_ref: str
    scopes: Optional[List[ConsentScope]] = None
    delete_identity: bool = False
    requested_by: dict  # {kind: resident_device|mapper|admin, id: uuid}


class DisclosureCheckRequest(BaseModel):
    unit_ref: str
    requester: str  # Dispatcher account ID
    purpose: str = "dispatch"
    incident_ref: Optional[str] = None
    scopes_requested: List[ConsentScope] = [ConsentScope.name, ConsentScope.phone, ConsentScope.notes]


class DisclosureResponse(BaseModel):
    audit_id: str
    occupants: List[dict]


# POST /consents - Capture consent (B8.1, B8.3)
@app.post("/consents", status_code=201, dependencies=[Depends(verify_service_token)])
async def capture_consent(
    request: ConsentCaptureRequest,
    db: AsyncSession = Depends(get_vault_db),
):
    """Create a persona (or reuse one by personaRef) and record granted scopes."""
    # Check idempotency key (header would be passed via request in real implementation)
    # For now, skip idempotency check in this simplified version

    if request.persona_ref:
        # Reuse existing persona
        result = await db.execute(select(Persona).where(Persona.id == uuid.UUID(request.persona_ref)))
        persona = result.scalar_one_or_none()
        if not persona:
            raise HTTPException(status_code=404, detail="Persona not found")
    else:
        if not request.persona:
            raise HTTPException(status_code=422, detail="Either persona_ref or persona must be provided")
        # Create new persona
        persona = Persona(
            name=request.persona.name,
            phone=request.persona.phone,
            notes=request.persona.notes,
        )
        db.add(persona)
        await db.flush()

    consent_ids = []
    for scope in request.scopes:
        consent = Consent(
            persona_id=persona.id,
            unit_ref=uuid.UUID(request.unit_ref),
            scope=scope,
            status=ConsentStatus.granted,
            method=request.method,
            captured_by=uuid.UUID(request.captured_by),
            captured_at=request.captured_at,
        )
        db.add(consent)
        await db.flush()
        consent_ids.append(str(consent.id))

    await db.commit()

    return {"personaRef": str(persona.id), "consentIds": consent_ids}


# GET /units/{unitRef}/consents - List unit consents (B8.3)
@app.get("/units/{unit_ref}/consents", response_model=List[ConsentSummary], dependencies=[Depends(verify_service_token)])
async def list_unit_consents(unit_ref: str, db: AsyncSession = Depends(get_vault_db)):
    """Scope and status per persona for a unit. Never returns identity values."""
    result = await db.execute(
        select(Consent).where(
            Consent.unit_ref == uuid.UUID(unit_ref),
            Consent.status == ConsentStatus.granted,
        )
    )
    consents = result.scalars().all()

    return [
        ConsentSummary(
            persona_ref=str(c.persona_id),
            scope=c.scope,
            status=c.status,
            captured_at=c.captured_at,
            withdrawn_at=c.withdrawn_at,
        )
        for c in consents
    ]


# POST /withdrawals - Withdraw consent (B8.3, PV-03, PV-07)
@app.post("/withdrawals", dependencies=[Depends(verify_service_token)])
async def withdraw_consent(
    request: WithdrawalRequest,
    db: AsyncSession = Depends(get_vault_db),
):
    """Withdraw scopes; optionally delete the persona's identity."""
    # Check idempotency key

    result = await db.execute(select(Persona).where(Persona.id == uuid.UUID(request.persona_ref)))
    persona = result.scalar_one_or_none()
    if not persona:
        raise HTTPException(status_code=404, detail="Persona not found")

    # Build query for consents to withdraw
    query = select(Consent).where(
        Consent.persona_id == persona.id,
        Consent.unit_ref == uuid.UUID(request.unit_ref),
        Consent.status == ConsentStatus.granted,
    )
    if request.scopes:
        query = query.where(Consent.scope.in_(request.scopes))

    result = await db.execute(query)
    consents = result.scalars().all()

    if not consents:
        raise HTTPException(status_code=404, detail="No matching consents found")

    withdrawn_ids = []
    for consent in consents:
        consent.status = ConsentStatus.withdrawn
        consent.withdrawn_at = datetime.now(timezone.utc)
        consent.withdrawn_by = request.requested_by.get("kind")
        withdrawn_ids.append(str(consent.id))

    identity_deleted = False
    if request.delete_identity:
        # Check if persona has any remaining granted consents
        remaining = await db.execute(
            select(Consent).where(
                Consent.persona_id == persona.id,
                Consent.status == ConsentStatus.granted,
            )
        )
        if not remaining.scalars().first():
            # Delete persona identity
            await db.delete(persona)
            identity_deleted = True

    await db.commit()

    return {"withdrawnConsentIds": withdrawn_ids, "identityDeleted": identity_deleted}


# POST /disclosures - Check disclosure (B8.2, B8.4, PV-01, PV-02, PV-03)
@app.post("/disclosures", response_model=DisclosureResponse, dependencies=[Depends(verify_service_token)])
async def check_disclosure(
    request: DisclosureCheckRequest,
    db: AsyncSession = Depends(get_vault_db),
):
    """'What may dispatch see for this unit?' Answers per scope and audits the request and the answer."""
    # Get granted consents for this unit
    result = await db.execute(
        select(Consent, Persona).join(Persona).where(
            Consent.unit_ref == uuid.UUID(request.unit_ref),
            Consent.status == ConsentStatus.granted,
            Consent.scope.in_(request.scopes_requested),
        )
    )
    consents = result.all()

    occupants = []
    granted_scopes_by_persona = {}
    all_granted_scopes = []

    for consent, persona in consents:
        pid = str(persona.id)
        if pid not in granted_scopes_by_persona:
            granted_scopes_by_persona[pid] = {"persona": persona, "scopes": []}
        granted_scopes_by_persona[pid]["scopes"].append(consent.scope)
        all_granted_scopes.append(consent.scope)

    for pid, data in granted_scopes_by_persona.items():
        persona = data["persona"]
        scopes = data["scopes"]
        occupant = {"personaRef": pid, "grantedScopes": [s.value for s in scopes]}
        if ConsentScope.name in scopes:
            occupant["name"] = persona.name
        if ConsentScope.phone in scopes:
            occupant["phone"] = persona.phone
        if ConsentScope.notes in scopes:
            occupant["notes"] = persona.notes
        occupants.append(occupant)

    # Audit the disclosure check (PV-01: audit even when none granted)
    audit = DisclosureAudit(
        unit_ref=uuid.UUID(request.unit_ref),
        requester=uuid.UUID(request.requester),
        purpose=request.purpose,
        incident_ref=uuid.UUID(request.incident_ref) if request.incident_ref else None,
        scopes_requested=[s.value for s in request.scopes_requested],
        granted_scopes=[s.value for s in all_granted_scopes],
        granted_names=[o.get("name") for o in occupants if "name" in o] if occupants else None,
        granted_phones=[o.get("phone") for o in occupants if "phone" in o] if occupants else None,
        granted_notes=[o.get("notes") for o in occupants if "notes" in o] if occupants else None,
    )
    db.add(audit)
    await db.commit()

    return DisclosureResponse(audit_id=str(audit.id), occupants=occupants)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=settings.app_host, port=settings.app_port)