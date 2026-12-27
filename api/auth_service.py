from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy.orm import Session, sessionmaker

from api.db import Base, build_engine, create_session_factory
from api.models_auth import OAuthAccount, RevokedToken, User

AUTH_SECRET_ENV_VAR = "RESEARCH_AGENT_AUTH_SECRET"
AUTH_USERS_PATH_ENV_VAR = "AUTH_USERS_PATH"
TOKEN_TTL_SECONDS = 86_400
_PASSWORD_HASHER = PasswordHasher()


def resolve_auth_signing_key() -> bytes:
    secret = os.getenv(AUTH_SECRET_ENV_VAR, "").strip()
    if secret:
        return secret.encode("utf-8")
    key_file = Path(__file__).resolve().parent.parent / "data" / "auth" / ".signing_key"
    key_file.parent.mkdir(parents=True, exist_ok=True)
    if key_file.exists():
        return key_file.read_bytes().strip()
    generated = os.urandom(32).hex().encode("utf-8")
    key_file.write_bytes(generated)
    return generated


def hash_password(password: str) -> str:
    return _PASSWORD_HASHER.hash(password)


def verify_password(password: str, stored_hash: str | None) -> bool:
    if not stored_hash:
        return False
    if stored_hash.startswith("$argon2"):
        try:
            return _PASSWORD_HASHER.verify(stored_hash, password)
        except (VerificationError, InvalidHashError):
            return False
    parts = stored_hash.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    iterations = int(parts[1])
    salt = bytes.fromhex(parts[2])
    expected = bytes.fromhex(parts[3])
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(actual, expected)


def password_needs_rehash(stored_hash: str | None) -> bool:
    if not stored_hash:
        return False
    if not stored_hash.startswith("$argon2"):
        return True
    try:
        return _PASSWORD_HASHER.check_needs_rehash(stored_hash)
    except InvalidHashError:
        return True


def issue_oauth_state(redirect_to: str = "", ttl_seconds: int = 600, signing_key: bytes | None = None) -> str:
    key = signing_key or resolve_auth_signing_key()
    nonce = uuid.uuid4().hex
    payload = json.dumps(
        {
            "purpose": "google_oauth_state",
            "nonce": nonce,
            "redirect_to": redirect_to,
            "exp": int(time.time()) + ttl_seconds,
        },
        separators=(",", ":"),
    ).encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
    sig = hmac.new(key, payload_b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{payload_b64}.{sig}"


def verify_oauth_state(state: str, signing_key: bytes | None = None) -> dict[str, Any] | None:
    claims = verify_access_token(state, signing_key=signing_key)
    if not claims or claims.get("purpose") != "google_oauth_state":
        return None
    return claims


def issue_access_token(user_id: str, email: str, signing_key: bytes | None = None) -> str:
    key = signing_key or resolve_auth_signing_key()
    payload = json.dumps(
        {"sub": user_id, "email": email, "exp": int(time.time()) + TOKEN_TTL_SECONDS},
        separators=(",", ":"),
    ).encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
    sig = hmac.new(key, payload_b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{payload_b64}.{sig}"


def verify_access_token(token: str, signing_key: bytes | None = None) -> dict[str, Any] | None:
    if not token or "." not in token:
        return None
    key = signing_key or resolve_auth_signing_key()
    payload_b64, sig = token.rsplit(".", 1)
    expected = hmac.new(key, payload_b64.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    padded = payload_b64 + "=" * (-len(payload_b64) % 4)
    try:
        claims = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    except Exception:
        return None
    if not isinstance(claims, dict) or int(claims.get("exp", 0)) < int(time.time()):
        return None
    return claims


class AuthStore:
    def __init__(self, database_url: str | None = None, session_factory: sessionmaker[Session] | None = None) -> None:
        self.database_url = database_url
        self.engine = build_engine(database_url) if session_factory is None else None
        self.session_factory = session_factory or create_session_factory(database_url)

    def ensure_schema(self) -> None:
        target_engine = self.engine or self.session_factory.kw["bind"]
        Base.metadata.create_all(bind=target_engine)

    def import_legacy_users_if_empty(self, legacy_json_path: str | None = None) -> int:
        raw_path = legacy_json_path if legacy_json_path is not None else os.getenv(AUTH_USERS_PATH_ENV_VAR, "")
        if not raw_path:
            return 0
        path = Path(raw_path)
        if not path.is_absolute():
            path = (Path(__file__).resolve().parent.parent / path).resolve()
        if not path.exists():
            return 0
        with self.session_factory() as db:
            existing = db.execute(select(User.id).limit(1)).first()
            if existing is not None:
                return 0
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                return 0
            if not isinstance(data, dict):
                return 0
            imported = 0
            for email_key, record in data.items():
                if not isinstance(record, dict):
                    continue
                email = str(record.get("email") or email_key).strip().lower()
                if not email:
                    continue
                salt_hex = str(record.get("salt_hex", "")).strip()
                digest_hex = str(record.get("password_hash", "")).strip()
                if not salt_hex or not digest_hex:
                    continue
                pw_hash = f"pbkdf2_sha256$200000${salt_hex}${digest_hex}"
                db.add(
                    User(
                        id=str(record.get("user_id") or f"usr_{uuid.uuid4().hex[:12]}"),
                        email=email,
                        full_name=str(record.get("full_name") or email.split("@")[0]),
                        password_hash=pw_hash,
                        auth_provider="local",
                        is_active=True,
                    )
                )
                imported += 1
            if imported:
                db.commit()
            return imported

    def register_user(self, email: str, password: str, full_name: str = "") -> User:
        normalized = email.strip().lower()
        with self.session_factory() as db:
            existing = db.execute(select(User).where(User.email == normalized)).scalar_one_or_none()
            if existing is not None:
                raise ValueError("ACCOUNT_EXISTS")
            user = User(
                id=f"usr_{uuid.uuid4().hex[:12]}",
                email=normalized,
                full_name=full_name.strip() or normalized.split("@")[0],
                password_hash=hash_password(password),
                auth_provider="local",
                is_active=True,
            )
            db.add(user)
            db.commit()
            db.refresh(user)
            return user

    def authenticate_user(self, email: str, password: str) -> User | None:
        normalized = email.strip().lower()
        with self.session_factory() as db:
            user = db.execute(select(User).where(User.email == normalized)).scalar_one_or_none()
            if user is None or not user.is_active:
                return None
            if not verify_password(password, user.password_hash):
                return None
            if password_needs_rehash(user.password_hash):
                user.password_hash = hash_password(password)
            user.last_login_at = datetime.now(timezone.utc)
            db.commit()
            db.refresh(user)
            return user

    def get_user_by_id(self, user_id: str) -> User | None:
        with self.session_factory() as db:
            return db.get(User, user_id)

    def upsert_google_user(self, provider_subject: str, email: str, full_name: str = "") -> User:
        normalized = email.strip().lower()
        with self.session_factory() as db:
            oauth = db.execute(
                select(OAuthAccount).where(
                    OAuthAccount.provider == "google",
                    OAuthAccount.provider_subject == provider_subject,
                )
            ).scalar_one_or_none()
            if oauth is not None:
                user = db.get(User, oauth.user_id)
                if user is not None:
                    if not user.is_active:
                        raise PermissionError("ACCOUNT_INACTIVE")
                    user.last_login_at = datetime.now(timezone.utc)
                    db.commit()
                    db.refresh(user)
                    return user

            user = db.execute(select(User).where(User.email == normalized)).scalar_one_or_none()
            if user is None:
                user = User(
                    id=f"usr_{uuid.uuid4().hex[:12]}",
                    email=normalized,
                    full_name=full_name.strip() or normalized.split("@")[0],
                    password_hash=None,
                    auth_provider="google",
                    is_active=True,
                )
                db.add(user)
                db.flush()
            elif not user.is_active:
                raise PermissionError("ACCOUNT_INACTIVE")

            existing_link = db.execute(
                select(OAuthAccount).where(
                    OAuthAccount.provider == "google",
                    OAuthAccount.user_id == user.id,
                )
            ).scalar_one_or_none()
            if existing_link is None:
                db.add(
                    OAuthAccount(
                        id=f"oau_{uuid.uuid4().hex[:12]}",
                        user_id=user.id,
                        provider="google",
                        provider_subject=provider_subject,
                        email=normalized,
                    )
                )
            else:
                existing_link.provider_subject = provider_subject
                existing_link.email = normalized

            user.last_login_at = datetime.now(timezone.utc)
            db.commit()
            db.refresh(user)
            return user
    @staticmethod
    def _token_digest(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def revoke_token(self, token: str, user_id: str | None = None, expires_at: datetime | None = None) -> None:
        digest = self._token_digest(token)
        exp = expires_at or datetime.fromtimestamp(int(time.time()) + TOKEN_TTL_SECONDS, tz=timezone.utc)
        with self.session_factory() as db:
            existing = db.execute(
                select(RevokedToken).where(RevokedToken.token_hash == digest)
            ).scalar_one_or_none()
            if existing is None:
                db.add(
                    RevokedToken(
                        id=f"rtk_{uuid.uuid4().hex[:12]}",
                        token_hash=digest,
                        user_id=user_id,
                        expires_at=exp,
                    )
                )
                db.commit()

    def is_token_revoked(self, token: str) -> bool:
        if not token:
            return True
        digest = self._token_digest(token)
        with self.session_factory() as db:
            row = db.execute(
                select(RevokedToken.id).where(RevokedToken.token_hash == digest)
            ).first()
            return row is not None

    def prune_expired_tokens(self, now: datetime | None = None) -> int:
        cutoff = now or datetime.now(timezone.utc)
        with self.session_factory() as db:
            deleted = (
                db.query(RevokedToken)
                .filter(RevokedToken.expires_at < cutoff)
                .delete(synchronize_session=False)
            )
            db.commit()
            return int(deleted or 0)

    def close(self) -> None:
        if self.engine is not None:
            self.engine.dispose()

