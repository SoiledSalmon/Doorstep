"""Caller location sharing with capability-scoped access and receipt replay."""
from datetime import timedelta
from uuid import UUID, uuid5

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_registry_db
from app.dispatch import (ENDED, Intent, fingerprint, get_incident, location_share_data, lock_error, note_event,
                         private, problem, published_origin, sign, utc_now)
from app.models import Account, LocationShareToken
from app.residents import Fix
from app.security import require_dispatcher

router = APIRouter(tags=["incidents"])
SHARE_TTL = timedelta(minutes=15)
SUBMISSION_LIMIT = 5


class ShareSubmission(BaseModel):
    position: Fix | None = None
    landmarkText: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def require_content(self):
        if not self.position and not (self.landmarkText or "").strip():
            raise ValueError("Include a position or landmark")
        return self


@router.post("/incidents/{incident_id}/location-shares", status_code=201)
async def issue_share(incident_id: UUID, intent: Intent, request: Request, actor: Account = Depends(require_dispatcher),
                      db: AsyncSession = Depends(get_registry_db)):
    incident = await get_incident(db, incident_id, for_update=True)
    error = lock_error(incident, actor)
    if error:
        return error
    share_id = uuid5(actor.id, f"location-share:{incident.id}:{intent}")
    share = await db.get(LocationShareToken, share_id)
    secret = sign("location-share", share_id)
    if not share:
        base_url = await published_origin(db, request)
        share = LocationShareToken(id=share_id, incident_id=incident.id, token=fingerprint(secret),
                                   expires_at=utc_now() + SHARE_TTL, share_info={"baseUrl": base_url, "submissions": []})
        db.add(share)
        await note_event(db, incident, "location_share_sent", actor)
    result = location_share_data(share, incident)
    if result["status"] == "active":
        url = share.share_info["baseUrl"] + "/location-share/" + secret
        result.update(url=url, qrPayload=url)
    await db.commit()
    return private(result, 201)


async def checked_share(db, token, for_update=False):
    share = await db.scalar(select(LocationShareToken).where(LocationShareToken.token == fingerprint(token)))
    if not share or not share.share_info:
        return None, None, problem("LINK_INVALID", 404)
    incident = await get_incident(db, share.incident_id, for_update=for_update)
    if for_update:
        await db.refresh(share)
    if incident.status in ENDED:
        return None, None, problem("DISPATCH_ENDED", 410)
    if share.expires_at <= utc_now():
        return None, None, problem("LINK_EXPIRED", 410)
    return share, incident, None


@router.get("/public/location-shares/{token}")
async def share_status(token: str, db: AsyncSession = Depends(get_registry_db)):
    share, _, error = await checked_share(db, token)
    return error if error else private({"status": "active", "expiresAt": share.expires_at})


@router.post("/public/location-shares/{token}", status_code=201)
async def submit_share(token: str, body: ShareSubmission, intent: Intent, db: AsyncSession = Depends(get_registry_db)):
    share, incident, error = await checked_share(db, token, for_update=True)
    if error:
        return error
    previous = share.share_info["submissions"]
    digest = sign("share-submission", body.model_dump_json())
    for item in previous:
        if item["intent"] == str(intent):
            if item["hash"] != digest:
                return problem("IDEMPOTENCY_KEY_REUSED", 422)
            return private({"resubmission": item["resubmission"]}, 201)
    if len(previous) >= SUBMISSION_LIMIT:
        return problem("RATE_LIMITED", 429)
    now = utc_now()
    item = {"intent": str(intent), "hash": digest, "receivedAt": now.isoformat(), "resubmission": bool(previous),
            "landmarkText": body.landmarkText.strip() if body.landmarkText else None}
    if body.position:
        item["position"] = body.position.model_dump(mode="json")
        share.position = {"type": "Point", "coordinates": [body.position.lon, body.position.lat]}
    share.share_info = {**share.share_info, "submissions": [*previous, item]}
    share.submitted_at = now
    share.submission_count = len(previous) + 1
    await note_event(db, incident, "location_received", event_type="incident.location_received",
                     details={"shareId": str(share.id), "resubmission": item["resubmission"]})
    await db.commit()
    return private({"resubmission": item["resubmission"]}, 201)
