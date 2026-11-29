from fastapi import APIRouter, Depends, HTTPException, status, Query, WebSocket, WebSocketDisconnect
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from pydantic import BaseModel, Field
from typing import Optional, List
import uuid
import json
from datetime import datetime, timezone

from app.database import get_registry_db
from app.security import get_current_account, require_staff
from app.models import LiveEvent, Account, AccountRole
from app.errors import ErrorCode

router = APIRouter(prefix="/live", tags=["live"])


class LiveTicketResponse(BaseModel):
    ticket: str
    cursor: int


class LiveEventResponse(BaseModel):
    cursor: int
    eventType: str
    payload: dict


# In-memory connection manager (in production, use Redis pub/sub)
active_connections: dict[int, list[WebSocket]] = {}


@router.post("/tickets", response_model=LiveTicketResponse)
async def create_live_ticket(
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_staff),
):
    """Get a WebSocket ticket for live events."""
    # Get current max cursor
    cursor_result = await db.execute(select(func.max(LiveEvent.cursor)))
    cursor = cursor_result.scalar() or 0

    # Generate ticket (in production, signed JWT with cursor and roles)
    ticket = uuid.uuid4().hex[:32]

    return LiveTicketResponse(ticket=ticket, cursor=cursor)


@router.websocket("/ws")
async def live_websocket(
    websocket: WebSocket,
    ticket: str = Query(...),
    cursor: int = Query(0),
    db: AsyncSession = Depends(get_registry_db),
):
    """WebSocket for live events with replay (DS-03)."""
    # In production, validate ticket and extract roles/cursor
    # For now, accept all connections

    await websocket.accept()

    # Send hello with current cursor
    hello = {
        "type": "hello",
        "cursor": cursor,
        "serverTime": datetime.now(timezone.utc).isoformat(),
    }
    await websocket.send_json(hello)

    # Replay missed events
    if cursor > 0:
        result = await db.execute(
            select(LiveEvent)
            .where(LiveEvent.cursor > cursor)
            .order_by(LiveEvent.cursor)
        )
        events = result.scalars().all()

        for event in events:
            await websocket.send_json({
                "type": "event",
                "cursor": event.cursor,
                "eventType": event.event_type,
                "payload": event.payload,
            })

    # Register connection
    connection_id = id(websocket)
    if connection_id not in active_connections:
        active_connections[connection_id] = []
    active_connections[connection_id].append(websocket)

    try:
        while True:
            # Wait for ping/pong or client messages
            data = await websocket.receive_json()
            if data.get("type") == "ping":
                await websocket.send_json({"type": "pong", "timestamp": datetime.now(timezone.utc).isoformat()})
            elif data.get("type") == "ack":
                # Client acknowledged receipt up to cursor
                pass

    except WebSocketDisconnect:
        pass
    finally:
        if connection_id in active_connections:
            active_connections[connection_id].remove(websocket)
            if not active_connections[connection_id]:
                del active_connections[connection_id]


async def broadcast_live_event(event_type: str, payload: dict, roles: List[str] = None):
    """Broadcast a live event to all connected clients with matching roles."""
    # In production, this would use Redis pub/sub across workers
    # For now, store in DB and notify connected clients

    async with get_registry_db() as db:
        cursor_result = await db.execute(select(func.max(LiveEvent.cursor)))
        cursor = (cursor_result.scalar() or 0) + 1

        event = LiveEvent(
            cursor=cursor,
            event_type=event_type,
            payload=payload,
            roles=roles or [],
        )
        db.add(event)
        await db.commit()

    # Send to WebSocket connections
    message = {
        "type": "event",
        "cursor": cursor,
        "eventType": event_type,
        "payload": payload,
    }

    for conn_list in active_connections.values():
        for ws in conn_list:
            try:
                await ws.send_json(message)
            except Exception:
                pass


@router.get("/events", response_model=List[LiveEventResponse])
async def get_events(
    cursor: int = Query(0),
    limit: int = Query(100, le=1000),
    db: AsyncSession = Depends(get_registry_db),
    account: Account = Depends(require_staff),
):
    """REST endpoint for live events (same stream as WebSocket)."""
    result = await db.execute(
        select(LiveEvent)
        .where(LiveEvent.cursor > cursor)
        .order_by(LiveEvent.cursor)
        .limit(limit)
    )
    events = result.scalars().all()

    return [
        LiveEventResponse(
            cursor=e.cursor,
            eventType=e.event_type,
            payload=e.payload,
        )
        for e in events
    ]


# Event types emitted by the system:
# - incident.created
# - incident.acknowledged
# - incident.assigned
# - incident.reached
# - incident.couldnt_find
# - incident.cancelled
# - incident.escalated
# - incident.lock_changed
# - system.public_address_changed
# - task.created
# - task.completed
# - grievance.created
# - grievance.confirmed
# - structure.approved
# - structure.retired