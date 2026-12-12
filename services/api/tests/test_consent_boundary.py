from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, AsyncMock, patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from app.database import get_registry_db
from app.devices import verify_device_not_revoked
from app.main import app
from app.security import require_mapper


class ConsentBoundaryTest(TestCase):
    def setUp(self):
        self.account = SimpleNamespace(id=uuid4())
        self.device = SimpleNamespace(account_id=self.account.id, kind=SimpleNamespace(value="mapper"))
        self.db = Mock()
        self.zone_id = uuid4()
        self.db.scalar = AsyncMock(return_value=self.zone_id)
        app.dependency_overrides.update({
            get_registry_db: lambda: self.db,
            require_mapper: lambda: self.account,
            verify_device_not_revoked: lambda: self.device,
        })
        self.addCleanup(app.dependency_overrides.clear)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_PV05_consent_sync_is_rejected_before_any_storage(self):
        response = self.client.post("/api/v1/sync/push", json={"operations": [{
            "clientOpId": str(uuid4()), "seq": 1, "opType": "consent.capture",
            "payload": {"persona": {"name": "Fixture Only"}},
        }]})
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("Fixture Only", response.text)
        self.assertEqual(self.db.mock_calls, [])

    def test_PV05_identity_fields_on_another_operation_are_also_rejected(self):
        response = self.client.post("/api/v1/sync/push", json={"operations": [{
            "clientOpId": str(uuid4()), "seq": 1, "opType": "structure.delete",
            "payload": {"id": str(uuid4()), "persona": {"name": "Fixture Only"}},
        }]})
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("Fixture Only", response.text)
        self.assertEqual(self.db.mock_calls, [])

    def test_PV05_consent_capture_waits_for_a_vault_receipt(self):
        payload = {
            "unitId": str(uuid4()), "persona": {"phone": "+910000000000"},
            "scopes": ["phone"], "method": "in_person_written", "capturedAt": "2026-01-01T00:00:00Z",
        }
        headers = {"Idempotency-Key": "fixture-intent", "X-Device-Id": str(uuid4())}
        consent_id = str(uuid4())
        with patch("app.consent.assigned_zones", return_value=[self.zone_id]), \
             patch("app.consent.call_vault", new_callable=AsyncMock) as vault:
            vault.side_effect = [httpx.ConnectError("fixture outage"), {"consentIds": [consent_id]}]
            failed = self.client.post("/api/v1/consents", json=payload, headers=headers)
            saved = self.client.post("/api/v1/consents", json=payload, headers=headers)
        self.assertEqual(failed.status_code, 503)
        self.assertEqual(failed.json()["error"]["code"], "VAULT_UNAVAILABLE")
        self.assertEqual(saved.status_code, 201)
        self.assertEqual(saved.json(), {"consentIds": [consent_id]})
        self.assertEqual(vault.await_args_list[0], vault.await_args_list[1])
        self.db.add.assert_not_called()
        self.db.commit.assert_not_called()

    def test_unassigned_mapper_does_not_contact_vault(self):
        with patch("app.consent.assigned_zones", return_value=[]), \
             patch("app.consent.call_vault", new_callable=AsyncMock) as vault:
            response = self.client.get(f"/api/v1/units/{uuid4()}/consents")
        self.assertEqual(response.status_code, 403)
        vault.assert_not_awaited()
