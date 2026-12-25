import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

from daily_report_harness import WebHarness
from app.modules.box.router import _resolve_redirect_url


class BoxRedirectTests(unittest.TestCase):
    def request(self, base="http://10.166.136.7:8888"):
        return Request({"type": "http", "method": "POST", "scheme": urlparse(base).scheme,
                        "server": (urlparse(base).hostname, urlparse(base).port or 443),
                        "path": "/api/box/oauth/start", "headers": []})

    def test_http_lan_callback_is_rejected_with_configuration_guidance(self):
        for host in ["10.166.136.7:8888", "contrack.example.test", "localhost.example.test", "127.0.0.1.example.test"]:
            with self.subTest(host=host), self.assertRaises(HTTPException) as error:
                _resolve_redirect_url(self.request(), f"http://{host}/api/box/oauth/callback")
            self.assertEqual(error.exception.status_code, 400)
            self.assertIn("HTTPS", error.exception.detail)
            self.assertIn("boxRedirectBase", error.exception.detail)

    def test_https_and_existing_desktop_loopback_callback_are_preserved_exactly(self):
        for uri in ["https://contrack.example.test/api/box/oauth/callback",
                    "https://10.166.136.7:8443/api/box/oauth/callback",
                    "https://contrack.example.test/service/api/box/oauth/callback",
                    "http://localhost:8888/api/box/oauth/callback",
                    "http://127.0.0.1:3219/box/oauth/callback",
                    "http://[::1]:8888/api/box/oauth/callback"]:
            with self.subTest(uri=uri):
                self.assertEqual(_resolve_redirect_url(self.request(), uri), uri)

    def test_scheme_and_callback_path_still_validate(self):
        for uri in ["ftp://contrack.example.test/api/box/oauth/callback", "https://contrack.example.test/unrelated", "/api/box/oauth/callback"]:
            with self.subTest(uri=uri), self.assertRaises(HTTPException) as error:
                _resolve_redirect_url(self.request(), uri)
            self.assertEqual(error.exception.status_code, 400)

    def test_authenticated_start_and_callback_reuse_configured_https_uri(self):
        harness = WebHarness()
        try:
            with TestClient(harness.app, base_url="http://10.166.136.7:8888") as client:
                self.assertEqual(client.post("/api/auth/login", json={"username": "daily-pm", "password": "DailyReport-test-123!"}).status_code, 200)
                self.assertEqual(client.put("/api/box/settings", json={"client_id": "test-client"}).status_code, 200)
                for payload in [{"redirect_uri": "http://10.166.136.7:8888/api/box/oauth/callback"}, None]:
                    with patch("app.modules.box.router.session_store._client") as state_store:
                        rejected = client.post("/api/box/oauth/start", json=payload)
                        self.assertEqual(rejected.status_code, 400, rejected.text)
                        self.assertIn("HTTPS", rejected.json()["detail"])
                        state_store.assert_not_called()

                uri = "https://contrack.example.test/api/box/oauth/callback"
                started = client.post("/api/box/oauth/start", json={"redirect_uri": uri})
                self.assertEqual(started.status_code, 200, started.text)
                self.assertEqual(started.json()["redirect_url"], uri)
                query = parse_qs(urlparse(started.json()["authorize_url"]).query)
                self.assertEqual(query["redirect_uri"], [uri])
                self.assertEqual(query["client_id"], ["test-client"])
                with patch("app.modules.box.router.service.exchange_code_for_tokens", return_value={"access_token": "test-token"}) as exchange, \
                        patch("app.modules.box.router.service.store_tokens"), \
                        patch("app.modules.box.router.service.status", return_value={"connected": True}):
                    callback = client.get("/api/box/oauth/callback", params={"code": "test-code", "state": query["state"][0]})
                    self.assertEqual(callback.status_code, 200, callback.text)
                    self.assertEqual(exchange.call_args.kwargs, {"code": "test-code", "redirect_uri": uri})
                    replay = client.get("/api/box/oauth/callback", params={"code": "test-code", "state": query["state"][0]})
                    self.assertEqual(replay.status_code, 400)
                    exchange.assert_called_once()
        finally:
            harness.close()


if __name__ == "__main__":
    unittest.main()
