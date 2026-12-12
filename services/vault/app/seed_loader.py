"""Load synthetic vault fixtures idempotently."""
import asyncio
import json
from datetime import datetime
from pathlib import Path
from uuid import UUID

from sqlalchemy.dialects.postgresql import insert

from app.database import VaultSessionLocal, close_db
from app.models import Consent, ConsentScope, ConsentStatus, Persona


async def load_seed():
    fixture = Path("/app/fixtures/seed/vault.json")
    if not fixture.is_file():
        fixture = Path(__file__).resolve().parents[3] / "fixtures" / "seed" / "vault.json"
    data = json.loads(fixture.read_text(encoding="utf-8"))
    async with VaultSessionLocal.begin() as db:
        for persona in data["personas"]:
            await db.execute(
                insert(Persona).values(**{**persona, "id": UUID(persona["id"])})
                .on_conflict_do_nothing(index_elements=["id"])
            )
        for consent in data["consents"]:
            withdrawn_at = consent.get("withdrawnAt")
            await db.execute(
                insert(Consent).values(
                    persona_id=UUID(consent["personaId"]),
                    unit_ref=UUID(consent["unitRef"]),
                    scope=ConsentScope(consent["scope"]),
                    status=ConsentStatus(consent["status"]),
                    method=consent["method"],
                    captured_by=UUID(consent["capturedBy"]),
                    captured_at=datetime.fromisoformat(consent["capturedAt"]),
                    withdrawn_at=datetime.fromisoformat(withdrawn_at) if withdrawn_at else None,
                ).on_conflict_do_nothing(constraint="uq_consent_persona_unit_scope")
            )


async def main():
    try:
        await load_seed()
    finally:
        await close_db()


if __name__ == "__main__":
    asyncio.run(main())
