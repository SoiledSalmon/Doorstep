from contextlib import asynccontextmanager
from unittest import TestCase
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.main import app


class LiveTest(TestCase):
    def test_DS03_invalid_ticket_cannot_receive_events(self):
        @asynccontextmanager
        async def session():
            yield object()

        with patch("app.live.RegistrySessionLocal", session), patch(
            "app.live.consume_ticket", new_callable=AsyncMock, return_value=None
        ):
            with TestClient(app).websocket_connect("/api/v1/live?ticket=invalid") as socket:
                with self.assertRaises(WebSocketDisconnect) as closed:
                    socket.receive_json()
        self.assertEqual(closed.exception.code, 4401)
