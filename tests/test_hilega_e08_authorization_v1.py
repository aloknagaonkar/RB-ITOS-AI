"""Isolated E08 authorize preflight; mocked HTTP, no real connection or token."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import hilega_e08_lifecycle_v1 as life

class AuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)
        self.proc = self.repo / "fake-proc"
        self.proc.mkdir()
        (self.proc / "cmdline").write_bytes(str(self.repo / "hilega_policy_live/publisher.py").encode() + b"\0")
        (self.proc / "environ").write_bytes(b"UPSTOX_ACCESS_TOKEN=fixture-inherited\0")
        (self.repo / ".env").write_text("UPSTOX_ACCESS_TOKEN=fixture-dotenv\n")
        self.system = life.System(self.repo)
        self.requests = []
        self.expected_token = "fixture-dotenv"
        self.real_client = httpx.Client
        self.response = httpx.Response(200, json={"status":"success","data":{"authorized_redirect_uri":"wss://example.invalid/feed?code=fixture-secret"}})
        self.enterContext(patch.object(life, "read", return_value={"child_pid": 123}))
        self.enterContext(patch.object(life, "Path", side_effect=lambda value: self.proc.parent if value == "/proc" else Path(value)))
        # Directory name must match mocked PID.
        self.proc.rename(self.repo / "123")
        self.proc = self.repo / "123"
        self.enterContext(patch.object(httpx, "Client", side_effect=self.client))

    def client(self, **kw):
        self.assertIs(kw["follow_redirects"], False)
        return self.real_client(**kw, transport=httpx.MockTransport(self.handle))

    def handle(self, request):
        self.requests.append(request)
        self.assertEqual(request.method, "GET")
        self.assertEqual(str(request.url), "https://api.upstox.com/v3/feed/market-data-feed/authorize")
        self.assertEqual(request.headers["Authorization"], "Bearer " + self.expected_token)
        self.assertEqual(request.headers["Accept"], "application/json")
        if isinstance(self.response, Exception):
            raise self.response
        return self.response

    def test_dotenv_preferred(self):
        self.assertTrue(self.system.token_ready())
        self.assertEqual(len(self.requests), 1)

    def test_inherited_token_fallback(self):
        (self.repo / ".env").write_text("")
        self.expected_token = "fixture-inherited"
        self.assertTrue(self.system.token_ready())

    def test_missing_token_no_request(self):
        (self.repo / ".env").write_text("")
        (self.proc / "environ").write_bytes(b"")
        with self.assertRaisesRegex(RuntimeError, "^UPSTOX_TOKEN_MISSING$"):
            self.system.token_ready()
        self.assertEqual(self.requests, [])

    def test_observer_identity_guard_preserved(self):
        (self.proc / "cmdline").write_bytes(b"wrong\0")
        with self.assertRaisesRegex(RuntimeError, "^OBSERVER_IDENTITY_MISMATCH$"):
            self.system.token_ready()
        self.assertEqual(self.requests, [])

    def test_http_error_no_redirect_or_secret(self):
        for code in (301, 401, 403, 429, 503):
            self.response = httpx.Response(code, text="fixture-secret", headers={"Location":"https://example.invalid/?code=fixture-secret"})
            with self.subTest(code=code), self.assertRaisesRegex(RuntimeError, f"^UPSTOX_WS_AUTH_HTTP_{code}$"):
                self.system.token_ready()
        self.assertEqual(len(self.requests), 5)

    def test_invalid_authorization_payload(self):
        for body in ({}, {"status":"success","data":{"authorized_redirect_uri":"https://example.invalid"}}, {"status":"error","data":{"authorized_redirect_uri":"wss://example.invalid"}}):
            self.response = httpx.Response(200, json=body)
            with self.subTest(body=body), self.assertRaisesRegex(RuntimeError, "^UPSTOX_TOKEN_AUTHORIZATION_FAILED$"):
                self.system.token_ready()
        self.response = httpx.Response(200, text="not-json")
        with self.assertRaisesRegex(RuntimeError, "^UPSTOX_TOKEN_AUTHORIZATION_FAILED$"):
            self.system.token_ready()

    def test_transport_error_sanitized(self):
        self.response = httpx.ConnectError("fixture-secret")
        with self.assertRaisesRegex(RuntimeError, "^UPSTOX_WS_AUTH_TRANSPORT_ERROR$"):
            self.system.token_ready()

if __name__ == "__main__":
    unittest.main()
