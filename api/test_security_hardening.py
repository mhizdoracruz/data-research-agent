"""
Security & Deployment Hardening Verification Suite (api/test_security_hardening.py).
"""

from __future__ import annotations

import hmac as _hmac_mod
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from api.main import (
    _SlidingWindowRateLimiter,
    _redact_sensitive_details,
    _redact_sensitive_text,
    _verify_upload_magic_bytes,
    create_app,
)


class TestSecurityHardening(unittest.TestCase):
    def tearDown(self) -> None:
        create_app(
            api_key="",
            allowed_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
            rate_limit_per_minute=120,
        )

    def test_01_bearer_auth_and_constant_time_comparison(self) -> None:
        protected_app = create_app(api_key="expected-secret-token")
        client = TestClient(protected_app)

        self.assertEqual(client.get("/health").status_code, 200)
        self.assertEqual(client.get("/sessions/sess_probe").status_code, 401)
        self.assertEqual(
            client.get("/sessions/sess_probe", headers={"Authorization": "Bearer wrong-token"}).status_code,
            401,
        )
        with patch("api.main.hmac.compare_digest", wraps=_hmac_mod.compare_digest) as spy_cmp:
            resp = client.get(
                "/sessions/sess_probe",
                headers={"Authorization": "Bearer expected-secret-token"},
            )
            self.assertGreaterEqual(spy_cmp.call_count, 1)
            self.assertEqual(resp.status_code, 404)

    def test_02_cors_allowlist_and_middleware_order_on_401(self) -> None:
        custom_app = create_app(
            api_key="secret-key",
            allowed_origins=["https://allowed.research.org"],
        )
        client = TestClient(custom_app)

        preflight_ok = client.options(
            "/sessions/sess_probe",
            headers={
                "Origin": "https://allowed.research.org",
                "Access-Control-Request-Method": "GET",
            },
        )
        self.assertEqual(preflight_ok.headers.get("access-control-allow-origin"), "https://allowed.research.org")

        unauth_with_origin = client.get(
            "/sessions/sess_probe",
            headers={"Origin": "https://allowed.research.org"},
        )
        self.assertEqual(unauth_with_origin.status_code, 401)
        self.assertEqual(
            unauth_with_origin.headers.get("access-control-allow-origin"),
            "https://allowed.research.org",
        )

        blocked = client.options(
            "/sessions/sess_probe",
            headers={
                "Origin": "https://untrusted.example.net",
                "Access-Control-Request-Method": "GET",
            },
        )
        self.assertNotEqual(blocked.headers.get("access-control-allow-origin"), "https://untrusted.example.net")

    def test_03_sliding_window_rate_limiter_timestamps_and_429_headers(self) -> None:
        limiter = _SlidingWindowRateLimiter()
        self.assertEqual(limiter.check("127.0.0.1", 2, 100.0), (True, 0))
        self.assertEqual(limiter.check("127.0.0.1", 2, 105.0), (True, 0))
        allowed_blocked, retry_after = limiter.check("127.0.0.1", 2, 110.0)
        self.assertFalse(allowed_blocked)
        self.assertGreaterEqual(retry_after, 1)
        self.assertEqual(limiter.check("127.0.0.1", 2, 161.0), (True, 0))

        throttled_app = create_app(rate_limit_per_minute=1)
        client = TestClient(throttled_app)
        first = client.get("/sessions/sess_alpha")
        second = client.get("/sessions/sess_bravo")
        self.assertEqual(first.status_code, 404)
        self.assertEqual(second.status_code, 429)
        self.assertIn("retry-after", {k.lower() for k in second.headers.keys()})

    def test_04_file_signature_and_encoding_validation(self) -> None:
        _verify_upload_magic_bytes(b"PK\x03\x04fake-zip-payload", ".xlsx")
        _verify_upload_magic_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1fake-ole2", ".xls")
        _verify_upload_magic_bytes(b"year,value\n2020,12.5\n", ".csv")

        client = TestClient(create_app())

        spoofed_xlsx = client.post(
            "/sessions",
            files={
                "file": (
                    "spoofed.xlsx",
                    b"plain,csv,text",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
        )
        self.assertEqual(spoofed_xlsx.status_code, 422)

        nul_csv = client.post(
            "/sessions",
            files={"file": ("nul.csv", b"a,b\n1,\x00bad\n", "text/csv")},
        )
        self.assertEqual(nul_csv.status_code, 422)

        invalid_utf8_csv = client.post(
            "/sessions",
            files={"file": ("latin.csv", b"col1,col2\n\xff\xfe,val\n", "text/csv")},
        )
        self.assertEqual(invalid_utf8_csv.status_code, 422)

    def test_05_redacts_secrets_and_paths_in_messages_and_details(self) -> None:
        msg = _redact_sensitive_text(
            "Error using api_key=abc123secret and Bearer tok987654 at C:\\Users\\HP PC\\Desktop\\data-research-agent\\run.py"
        )
        self.assertNotIn("abc123secret", msg)
        self.assertNotIn("tok987654", msg)
        self.assertNotIn("run.py", msg)

        details = _redact_sensitive_details(
            {
                "auth_token": "raw_token_value",
                "nested": {
                    "note": "Failed reading /var/tmp/sensitive.csv with secret=xyz999",
                    "safe_count": 3,
                },
            }
        )
        self.assertEqual(details["auth_token"], "[REDACTED]")
        self.assertNotIn("/var/tmp/sensitive.csv", details["nested"]["note"])
        self.assertNotIn("xyz999", details["nested"]["note"])
        self.assertEqual(details["nested"]["safe_count"], 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
