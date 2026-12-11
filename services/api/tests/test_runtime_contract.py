from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from app.database import get_registry_db
from app.main import app, issue_session
from app.models import AccountRole


class RuntimeContractTest(TestCase):
    def test_RT05_vault_outage_returns_degraded_health(self):
        db = SimpleNamespace(execute=AsyncMock())
        app.dependency_overrides[get_registry_db] = lambda: db
        self.addCleanup(app.dependency_overrides.clear)
        with patch("httpx.AsyncClient.get", side_effect=httpx.ConnectError("fixture outage")):
            response = TestClient(app).get("/api/v1/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "degraded")
        self.assertEqual(response.json()["components"]["vault"], "down")
        self.assertEqual(response.json()["components"]["registryDb"], "up")

    def test_B2_session_reports_both_expiries(self):
        timestamp = datetime.now(timezone.utc)
        account = SimpleNamespace(
            id=uuid4(), username="fixture-mapper", role=AccountRole.mapper, disabled=False,
            created_at=timestamp, updated_at=timestamp,
        )
        session = issue_session(account)
        self.assertEqual(session.account["status"], "active")
        self.assertGreater(session.accessExpiresAt, timestamp)
        self.assertGreater(session.refreshExpiresAt, session.accessExpiresAt)
