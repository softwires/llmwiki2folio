from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from scripts.folio_mcp_client import FolioMcpClient


class FakeResponse:
    headers: dict[str, str] = {}

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self) -> bytes:
        return b'{"jsonrpc":"2.0","id":1,"result":{}}'


class FolioMcpClientTests(unittest.TestCase):
    def test_sends_configured_bearer_token(self) -> None:
        with patch.dict(os.environ, {"FOLIO_AUTH_TOKEN": "test-secret"}), patch(
            "scripts.folio_mcp_client.urlopen", return_value=FakeResponse()
        ) as open_url:
            FolioMcpClient("http://127.0.0.1:30037/api/v1/mcp").request("initialize")
        request = open_url.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Bearer test-secret")

    def test_omits_auth_header_without_token(self) -> None:
        with patch.dict(os.environ, {}, clear=True), patch(
            "scripts.folio_mcp_client.urlopen", return_value=FakeResponse()
        ) as open_url:
            FolioMcpClient("http://127.0.0.1:30037/api/v1/mcp").request("initialize")
        request = open_url.call_args.args[0]
        self.assertIsNone(request.get_header("Authorization"))


if __name__ == "__main__":
    unittest.main()
