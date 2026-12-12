from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from app.client_address import client_address


class ClientAddressTest(IsolatedAsyncioTestCase):
    async def test_only_the_console_can_forward_a_client_address(self):
        console = SimpleNamespace(getaddrinfo=AsyncMock(return_value=[(None, None, None, "", ("172.18.0.8", 0))]))
        headers = {"X-Doorstep-Client-IP": "192.0.2.23"}
        with patch("app.client_address.get_running_loop", return_value=console):
            request = SimpleNamespace(client=SimpleNamespace(host="172.18.0.8"), headers=headers)
            self.assertEqual(await client_address(request), "192.0.2.23")
            request.client.host = "172.18.0.9"
            self.assertEqual(await client_address(request), "172.18.0.9")
            request.client.host = "172.18.0.8"
            request.headers["X-Doorstep-Client-IP"] = "192.0.2.23, 192.0.2.91"
            self.assertEqual(await client_address(request), "172.18.0.8")
