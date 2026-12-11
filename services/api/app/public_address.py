"""Publish the active Quick Tunnel address from the local Compose CLI."""
import argparse
import asyncio
import re
from datetime import datetime, timezone
from urllib.parse import urlencode

from sqlalchemy import select

from app.config import settings
from app.database import RegistrySessionLocal, close_db
from app.live import append_event
from app.models import Incident, IncidentStatus, LiveEvent

ADDRESS_EVENT = "system.public_address_changed"
STARTED_AT = datetime.now(timezone.utc)


async def current_address(db):
    event = await db.scalar(
        select(LiveEvent).where(LiveEvent.event_type == ADDRESS_EVENT)
        .order_by(LiveEvent.cursor.desc()).limit(1)
    )
    if event:
        return event.payload["publicBaseUrl"], event.created_at
    return settings.public_address or "http://localhost:8080", STARTED_AT


async def publish(url):
    async with RegistrySessionLocal.begin() as db:
        old_url, _ = await current_address(db)
        if url == old_url:
            return
        active = await db.scalars(
            select(Incident.id).where(
                Incident.status.not_in([IncidentStatus.closed, IncidentStatus.cancelled])
            ).order_by(Incident.id)
        )
        await append_event(db, ADDRESS_EVENT, {
            "publicBaseUrl": url, "affectedIncidentIds": [str(incident_id) for incident_id in active]
        })


def qr_payload(url):
    return "doorstep://server?" + urlencode({"u": url})


async def main(url):
    try:
        await publish(url)
    finally:
        await close_db()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    args = parser.parse_args()
    if not re.fullmatch(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com", args.url):
        parser.error("Expected an HTTPS Cloudflare Quick Tunnel URL")
    asyncio.run(main(args.url))
