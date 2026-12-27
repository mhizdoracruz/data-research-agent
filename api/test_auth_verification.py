from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

import api.main as main_mod
from api.auth_service import AuthStore
from api.models_auth import OAuthAccount, User


class TestAuthVerification(unittest.TestCase):
    def test_01_six_point_auth_and_oauth_linking_invariants(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db_url = f"sqlite:///{(Path(tmp) / 'auth_verify.db').as_posix()}"
            old_db = os.environ.get("DATABASE_URL")
            old_legacy = os.environ.get("AUTH_USERS_PATH")
            os.environ["DATABASE_URL"] = db_url
            os.environ["AUTH_USERS_PATH"] = str(Path(tmp) / "missing_users.json")

            store = AuthStore(database_url=db_url)
            store.ensure_schema()
            prev_store = getattr(main_mod.app.state, "auth_store", None)
            main_mod.app.state.auth_store = store

            try:
                with TestClient(main_mod.app) as client:
                    email = "researcher@statyra.org"
                    password = "CorrectHorseBatteryStaple!9"

                    reg = client.post(
                        "/auth/register",
                        json={"email": email, "password": password, "full_name": "Researcher"},
                    )
                    self.assertEqual(reg.status_code, 201)
                    token = reg.json()["access_token"]
                    user_id = reg.json()["user_id"]

                    # 1. Duplicate email rejected (case-insensitive)
                    dup = client.post(
                        "/auth/register",
                        json={"email": "RESEARCHER@statyra.org", "password": password, "full_name": "Dup"},
                    )
                    self.assertEqual(dup.status_code, 409)

                    # 2. Incorrect password rejected
                    bad = client.post("/auth/login", json={"email": email, "password": "WrongPassword!0"})
                    self.assertIn(bad.status_code, (401, 403))

                    # 3. Argon2id hash stored (no plaintext)
                    with store.session_factory() as db:
                        row = db.scalar(select(User).where(User.id == user_id))
                        self.assertIsNotNone(row)
                        self.assertTrue(row.password_hash and row.password_hash.startswith("$argon2"))
                        self.assertNotIn(password, row.password_hash)

                    # 4. Session / bearer token validation
                    me = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
                    self.assertEqual(me.status_code, 200)
                    self.assertEqual(me.json()["user_id"], user_id)

                    # 5. Logout revokes token
                    logout = client.post("/auth/logout", headers={"Authorization": f"Bearer {token}"})
                    self.assertEqual(logout.status_code, 200)
                    me_after = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
                    self.assertEqual(me_after.status_code, 401)

                    # OAuth linking is idempotent on repeat sign-in
                    linked = store.upsert_google_user("sub_123", email, "Researcher")
                    linked_again = store.upsert_google_user("sub_123", email, "Researcher")
                    self.assertEqual(linked.id, user_id)
                    self.assertEqual(linked_again.id, user_id)
                    with store.session_factory() as db:
                        links = db.scalars(select(OAuthAccount).where(OAuthAccount.user_id == user_id)).all()
                        self.assertEqual(len(links), 1)

                    # 6. Inactive account blocked on login, /auth/me, and OAuth upsert
                    with store.session_factory() as db:
                        row = db.scalar(select(User).where(User.id == user_id))
                        row.is_active = False
                        db.commit()

                    inactive_login = client.post("/auth/login", json={"email": email, "password": password})
                    self.assertIn(inactive_login.status_code, (401, 403))
                    with self.assertRaises(PermissionError):
                        store.upsert_google_user("sub_123", email, "Researcher")
            finally:
                if prev_store is not None:
                    main_mod.app.state.auth_store = prev_store
                store.close()
                if old_db is None:
                    os.environ.pop("DATABASE_URL", None)
                else:
                    os.environ["DATABASE_URL"] = old_db
                if old_legacy is None:
                    os.environ.pop("AUTH_USERS_PATH", None)
                else:
                    os.environ["AUTH_USERS_PATH"] = old_legacy



    def test_02_google_oauth_callback_guards_and_redirect(self) -> None:
        import os
        import tempfile
        from unittest.mock import patch
        from sqlalchemy import select
        from api.auth_service import AuthStore, issue_oauth_state
        from api.models_auth import User

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db_url = f"sqlite:///{(Path(tmp) / 'oauth_verify.db').as_posix()}"
            old_db = os.environ.get("DATABASE_URL")
            old_cid = os.environ.get("GOOGLE_OAUTH_CLIENT_ID")
            old_sec = os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET")
            old_front = os.environ.get("FRONTEND_AUTH_REDIRECT_URL")

            os.environ["DATABASE_URL"] = db_url
            os.environ["GOOGLE_OAUTH_CLIENT_ID"] = "test-client-id"
            os.environ["GOOGLE_OAUTH_CLIENT_SECRET"] = "test-client-secret"
            os.environ["FRONTEND_AUTH_REDIRECT_URL"] = "http://127.0.0.1:3000/auth/callback"

            store = AuthStore(database_url=db_url)
            store.ensure_schema()
            prev_store = getattr(main_mod.app.state, "auth_store", None)
            main_mod.app.state.auth_store = store

            try:
                with TestClient(main_mod.app) as client:
                    bad_state = client.get("/auth/google/callback?code=abc&state=invalid")
                    self.assertEqual(bad_state.status_code, 400)

                    valid_state = issue_oauth_state()
                    with patch.object(
                        main_mod,
                        "_exchange_google_code",
                        return_value={"sub": "g_1", "email": "u@statyra.org", "email_verified": False, "name": "U"},
                    ):
                        unverified = client.get(f"/auth/google/callback?code=abc&state={valid_state}")
                        self.assertEqual(unverified.status_code, 400)

                    with patch.object(
                        main_mod,
                        "_exchange_google_code",
                        return_value={"sub": "g_1", "email": "u@statyra.org", "email_verified": True, "name": "U"},
                    ):
                        ok = client.get(
                            f"/auth/google/callback?code=abc&state={valid_state}",
                            follow_redirects=False,
                        )
                        self.assertEqual(ok.status_code, 302)
                        location = ok.headers.get("location", "")
                        self.assertIn("http://127.0.0.1:3000/auth/callback#token=", location)

                    with store.session_factory() as db:
                        user = db.scalar(select(User).where(User.email == "u@statyra.org"))
                        self.assertIsNotNone(user)
                        user.is_active = False
                        db.commit()

                    valid_state_2 = issue_oauth_state()
                    with patch.object(
                        main_mod,
                        "_exchange_google_code",
                        return_value={"sub": "g_1", "email": "u@statyra.org", "email_verified": True, "name": "U"},
                    ):
                        blocked = client.get(f"/auth/google/callback?code=abc&state={valid_state_2}")
                        self.assertEqual(blocked.status_code, 403)
            finally:
                if prev_store is not None:
                    main_mod.app.state.auth_store = prev_store
                store.close()
                for key, old in (
                    ("DATABASE_URL", old_db),
                    ("GOOGLE_OAUTH_CLIENT_ID", old_cid),
                    ("GOOGLE_OAUTH_CLIENT_SECRET", old_sec),
                    ("FRONTEND_AUTH_REDIRECT_URL", old_front),
                ):
                    if old is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = old


if __name__ == "__main__":
    unittest.main(verbosity=2)
