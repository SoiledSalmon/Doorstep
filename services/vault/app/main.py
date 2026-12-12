from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, Header, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware
import structlog

from app.config import settings
from app.database import close_db, get_vault_db
from app.security import verify_service_token
from app.models import (
    Consent, ConsentAudit, ConsentScope, ConsentStatus, DisclosureAudit,
    IdempotencyKey, Persona, WithdrawalRequestedByKind,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import cast, literal, select, tuple_, union_all
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.dialects.postgresql import insert
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel
from hashlib import sha256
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


@app.get("/health", include_in_schema=False)
@app.get("/v1/health")
async def health_check(db: AsyncSession = Depends(get_vault_db)):
    """Health check for vault service."""
    try:
        await db.execute(select(1))
        return {"status": "healthy", "components": {"vault_db": "healthy"}}
    except Exception as e:
        logger.warning("vault_health_check_failed", exception_type=type(e).__name__)
        raise HTTPException(status_code=503, detail="Vault database unavailable") from None


# Pydantic models for API
class VaultRequest(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel)


class PersonaCreate(VaultRequest):
    name: Optional[str] = Field(None, max_length=80)
    phone: Optional[str] = Field(None, max_length=20)
    notes: Optional[str] = Field(None, max_length=500)


class ConsentCaptureRequest(VaultRequest):
    unit_ref: str
    persona_ref: Optional[str] = None
    persona: Optional[PersonaCreate] = None
    scopes: List[ConsentScope] = Field(default_factory=list)
    method: str  # in_person_verbal, in_person_written
    captured_by: str  # Mapper account ID
    captured_at: datetime


class ConsentSummary(VaultRequest):
    consent_id: str
    persona_ref: str
    scope: ConsentScope
    status: ConsentStatus
    captured_at: datetime
    withdrawn_at: Optional[datetime] = None


class WithdrawalActor(BaseModel):
    kind: WithdrawalRequestedByKind
    id: uuid.UUID


class WithdrawalRequest(VaultRequest):
    persona_ref: str
    unit_ref: str
    scopes: Optional[List[ConsentScope]] = None
    delete_identity: bool = False
    requested_by: WithdrawalActor


class DisclosureCheckRequest(VaultRequest):
    unit_ref: str
    requester: str  # Dispatcher account ID
    purpose: str = "dispatch"
    incident_ref: Optional[str] = None
    scopes_requested: List[ConsentScope] = [ConsentScope.name, ConsentScope.phone, ConsentScope.notes]


class DisclosureResponse(BaseModel):
    auditId: str
    occupants: List[dict]


async def claim_receipt(db: AsyncSession, action: str, key: str, request: VaultRequest):
    scoped_key = sha256(f"{action}:{key}".encode("utf-8")).hexdigest()
    fingerprint = sha256(request.model_dump_json().encode("utf-8")).hexdigest()
    inserted = await db.execute(
        insert(IdempotencyKey)
        .values(key=scoped_key, request_hash=fingerprint)
        .on_conflict_do_nothing(index_elements=["key"])
        .returning(IdempotencyKey.id)
    )
    new_id = inserted.scalar_one_or_none()
    if new_id is None:
        saved = await db.scalar(select(IdempotencyKey).where(IdempotencyKey.key == scoped_key))
        if saved.request_hash != fingerprint:
            raise HTTPException(status_code=422, detail="Idempotency key reused")
        return saved, saved.response_body
    return await db.get(IdempotencyKey, new_id), None



# POST /consents - Capture consent (B8.1, B8.3)
@app.post("/v1/consents", status_code=201, dependencies=[Depends(verify_service_token)])
async def capture_consent(
    request: ConsentCaptureRequest,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=8, max_length=128),
    db: AsyncSession = Depends(get_vault_db),
):
    """Create a persona (or reuse one by personaRef) and record granted scopes."""
    receipt, replay = await claim_receipt(db, "capture", idempotency_key, request)
    if replay is not None:
        return replay

    if request.persona_ref:
        # Reuse existing persona
        result = await db.execute(select(Persona).where(Persona.id == uuid.UUID(request.persona_ref)).with_for_update())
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

    db.add(ConsentAudit(
        kind="capture", actor_kind="mapper", actor_id=uuid.UUID(request.captured_by),
        unit_ref=uuid.UUID(request.unit_ref), persona_ref=persona.id,
        scopes=[scope.value for scope in request.scopes],
    ))
    result = {"personaRef": str(persona.id), "consentIds": consent_ids}
    receipt.response_status = 201
    receipt.response_body = result
    await db.commit()
    return result


# GET /units/{unitRef}/consents - List unit consents (B8.3)
@app.get("/v1/units/{unit_ref}/consents", response_model=List[ConsentSummary], dependencies=[Depends(verify_service_token)])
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
            consentId=str(c.id),
            personaRef=str(c.persona_id),
            scope=c.scope,
            status=c.status,
            capturedAt=c.captured_at,
            withdrawnAt=c.withdrawn_at,
        )
        for c in consents
    ]


# POST /withdrawals - Withdraw consent (B8.3, PV-03, PV-07)
@app.post("/v1/withdrawals", dependencies=[Depends(verify_service_token)])
async def withdraw_consent(
    request: WithdrawalRequest,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=8, max_length=128),
    db: AsyncSession = Depends(get_vault_db),
):
    """Withdraw scopes; optionally delete the persona's identity."""
    receipt, replay = await claim_receipt(db, "withdraw", idempotency_key, request)
    if replay is not None:
        return replay

    result = await db.execute(select(Persona).where(Persona.id == uuid.UUID(request.persona_ref)).with_for_update())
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
        consent.withdrawn_by = request.requested_by.kind.value
        withdrawn_ids.append(str(consent.id))

    await db.flush()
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

    audit = {
        "actor_kind": request.requested_by.kind.value,
        "actor_id": request.requested_by.id,
        "unit_ref": uuid.UUID(request.unit_ref),
        "persona_ref": persona.id,
        "scopes": [consent.scope.value for consent in consents],
    }
    db.add(ConsentAudit(kind="withdrawal", **audit))
    if identity_deleted:
        db.add(ConsentAudit(kind="identity_deleted", **audit))

    result = {"withdrawnConsentIds": withdrawn_ids, "identityDeleted": identity_deleted}
    receipt.response_status = 200
    receipt.response_body = result
    await db.commit()
    return result


# POST /disclosures - Check disclosure (B8.2, B8.4, PV-01, PV-02, PV-03)
@app.post("/v1/disclosures", response_model=DisclosureResponse, dependencies=[Depends(verify_service_token)])
async def check_disclosure(
    request: DisclosureCheckRequest,
    response: Response,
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

    response.headers["Cache-Control"] = "no-store"
    return DisclosureResponse(auditId=str(audit.id), occupants=occupants)


@app.get("/v1/audit", dependencies=[Depends(verify_service_token)])
async def list_audit(
    unit_ref: uuid.UUID | None = Query(None, alias="unitRef"),
    cursor: str | None = None,
    limit: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(get_vault_db),
):
    audits = union_all(
        select(
            ConsentAudit.id.label("id"), ConsentAudit.created_at.label("at"),
            ConsentAudit.kind.label("kind"), ConsentAudit.actor_id.label("requester"),
            ConsentAudit.unit_ref.label("unit_ref"), cast(None, UUID(as_uuid=True)).label("incident_ref"),
            ConsentAudit.scopes.label("requested"), cast(None, JSONB).label("granted"),
        ),
        select(
            DisclosureAudit.id, DisclosureAudit.created_at, literal("disclosure_check"),
            DisclosureAudit.requester, DisclosureAudit.unit_ref, DisclosureAudit.incident_ref,
            DisclosureAudit.scopes_requested, DisclosureAudit.granted_scopes,
        ),
    ).subquery()
    query = select(audits).order_by(audits.c.at.desc(), audits.c.id.desc()).limit(limit + 1)
    if unit_ref is not None:
        query = query.where(audits.c.unit_ref == unit_ref)
    if cursor:
        try:
            timestamp, row_id = cursor.split("|", 1)
            at = datetime.fromisoformat(timestamp)
            if at.tzinfo is None:
                raise ValueError
            row_id = uuid.UUID(row_id)
        except ValueError:
            raise HTTPException(status_code=422, detail="Invalid audit cursor") from None
        query = query.where(tuple_(audits.c.at, audits.c.id) < tuple_(at, row_id))
    rows = (await db.execute(query)).all()
    page = rows[:limit]
    return {
        "data": [
            {
                "id": row.id, "at": row.at, "kind": row.kind, "requester": row.requester,
                "unitRef": row.unit_ref, "incidentRef": row.incident_ref,
                "scopesRequested": row.requested or [], "scopesGranted": row.granted or [],
            }
            for row in page
        ],
        "nextCursor": f"{page[-1].at.isoformat()}|{page[-1].id}" if len(rows) > limit else None,
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=settings.app_host, port=settings.app_port)