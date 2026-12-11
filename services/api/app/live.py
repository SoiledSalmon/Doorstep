"""Cursor-based event replay over HTTP and WebSockets."""
import asyncio
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import secrets

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect
from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import RegistrySessionLocal, get_registry_db
from app.models import Account, AccountRole, LiveEvent, LiveTicket
from app.security import require_role

router = APIRouter(tags=["live"])
CONSOLE_ROLES = (AccountRole.admin, AccountRole.reviewer, AccountRole.dispatcher)
require_console = require_role(*CONSOLE_ROLES)
PAGE_SIZE = 100


def digest(token: str) -> str:
    return sha256(token.encode("utf-8")).hexdigest()


async def latest_cursor(db: AsyncSession) -> int:
    return await db.scalar(select(func.max(LiveEvent.cursor))) or 0


async def read_events(db: AsyncSession, role: AccountRole, after: int, limit: int):
    query = (
        select(LiveEvent)
        .where(
            LiveEvent.cursor > after,
            or_(LiveEvent.roles == [], LiveEvent.roles.contains([role.value])),
        )
        .order_by(LiveEvent.cursor)
        .limit(limit)
    )
    return (await db.scalars(query)).all()


def serialize(event: LiveEvent) -> dict:
    return {
        "cursor": event.cursor,
        "type": event.event_type,
        "occurredAt": event.created_at.isoformat(),
        "data": event.payload,
    }


async def append_event(db: AsyncSession, event_type: str, data: dict, roles=CONSOLE_ROLES):
    """Append an ID/status event in the transaction that changes its source record."""
    # Allocate cursors under a transaction lock so they become visible in order.
    await db.execute(text("LOCK TABLE live_events IN SHARE ROW EXCLUSIVE MODE"))
    db.add(LiveEvent(
        cursor=await latest_cursor(db) + 1,
        event_type=event_type,
        payload=data,
        roles=[role.value for role in roles],
    ))
    await db.flush()


@router.post("/live/tickets", status_code=201)
async def create_live_ticket(
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_console),
):
    now = datetime.now(timezone.utc)
    token = secrets.token_urlsafe(32)
    expires = now + timedelta(seconds=45)
    await db.execute(delete(LiveTicket).where(LiveTicket.expires_at <= now))
    db.add(LiveTicket(token_hash=digest(token), account_id=account.id, role=account.role, expires_at=expires))
    await db.commit()
    return {"ticket": token, "expiresAt": expires}


async def consume_ticket(db: AsyncSession, token: str):
    statement = (
        delete(LiveTicket)
        .where(LiveTicket.token_hash == digest(token), LiveTicket.expires_at > func.now())
        .returning(LiveTicket.account_id, LiveTicket.role)
    )
    ticket = (await db.execute(statement)).one_or_none()
    await db.commit()
    return ticket


@router.websocket("/live")
async def live_websocket(websocket: WebSocket, ticket: str = Query(""), cursor: str | None = Query(None)):
    await websocket.accept()
    async with RegistrySessionLocal() as db:
        claimed = await consume_ticket(db, ticket)
        if claimed is None:
            await websocket.close(code=4401)
            return
        account_id, role = claimed
        account = await db.get(Account, account_id)
        if account is None or account.disabled:
            await websocket.close(code=4401)
            return
        if account.role != role or account.role not in CONSOLE_ROLES:
            await websocket.close(code=4403)
            return
        latest = await latest_cursor(db)

    try:
        after = latest if cursor is None else int(cursor)
        if not 0 <= after <= latest:
            raise ValueError
    except ValueError:
        await websocket.close(code=4409)
        return

    await websocket.send_json({"type": "hello", "serverCursor": latest, "replayFrom": after})
    next_ping = asyncio.get_running_loop().time() + 20
    try:
        while True:
            async with RegistrySessionLocal() as db:
                account = await db.get(Account, account_id)
                if account is None or account.disabled:
                    await websocket.close(code=4401)
                    return
                if account.role != role or account.role not in CONSOLE_ROLES:
                    await websocket.close(code=4403)
                    return
                events = await read_events(db, role, after, PAGE_SIZE)
            for event in events:
                await websocket.send_json({"type": "event", "event": serialize(event)})
                after = event.cursor
            if len(events) == PAGE_SIZE:
                continue
            now = asyncio.get_running_loop().time()
            if now >= next_ping:
                await websocket.send_json({"type": "ping"})
                next_ping = now + 20
            try:
                await asyncio.wait_for(websocket.receive_text(), timeout=1)
            except TimeoutError:
                continue
    except WebSocketDisconnect:
        return


@router.get("/events")
async def get_events(
    after: int = Query(ge=0),
    limit: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_console),
):
    latest = await latest_cursor(db)
    if after > latest:
        raise HTTPException(422, detail="CURSOR_INVALID")
    events = await read_events(db, account.role, after, limit)
    return {"events": [serialize(event) for event in events], "latestCursor": latest}
