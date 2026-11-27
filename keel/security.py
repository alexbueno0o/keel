"""Passwords, sessions and one-time links.

Passwords are hashed with Argon2id. Session and link tokens are random and only their SHA-256
reaches the database, so a copy of the database cannot be used to sign in.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import sqlalchemy as sa
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy.engine import Connection

from keel.db import now
from keel.registry import Registry
from keel.settings import Settings

_hasher = PasswordHasher()
_DUMMY = _hasher.hash("timing equaliser")
COMMON = {"password", "123456789012", "qwertyuiopas", "passwordpassword", "letmeinletmein", "administrator"}


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored: str | None, password: str) -> bool:
    try:
        return _hasher.verify(stored or _DUMMY, password) and stored is not None
    except (VerificationError, InvalidHashError):
        return False


def password_problem(password: str, settings: Settings, email: str = "", name: str = "") -> str | None:
    if len(password) < settings.password_min_length:
        return f"Use at least {settings.password_min_length} characters."
    lowered = password.lower()
    if lowered in COMMON or len(set(lowered)) < 5:
        return "This password is too easy to guess."
    local = email.split("@")[0].lower()
    if (local and len(local) > 3 and local in lowered) or (name and name.lower().replace(" ", "") in lowered):
        return "Do not use your name or email in the password."
    return None


def token() -> str:
    return secrets.token_urlsafe(32)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@dataclass(frozen=True)
class Session:
    id: int
    user_id: int
    csrf: str


class Auth:
    def __init__(self, registry: Registry, settings: Settings) -> None:
        self.users = registry.table("iam_users")
        self.sessions = registry.table("iam_sessions")
        self.tokens = registry.table("iam_tokens")
        self.settings = settings

    def user_by_email(self, conn: Connection, address: str) -> Any:
        u = self.users
        return conn.execute(sa.select(u).where(sa.func.lower(u.c.email) == address.strip().lower())).first()

    def authenticate(self, conn: Connection, address: str, password: str) -> tuple[Any, str | None]:
        """Returns the user, or the reason the sign-in failed. Repeated failures lock the account for a while."""
        user = self.user_by_email(conn, address)
        moment = now()
        if user is None:
            verify_password(None, password)
            return None, "Wrong email or password."
        if user.locked_until and user.locked_until > moment:
            minutes = max(1, int((user.locked_until - moment).total_seconds() // 60) + 1)
            return None, f"Too many attempts. Try again in {minutes} minutes."
        if not verify_password(user.password_hash, password):
            failed = (user.failed_logins or 0) + 1
            lock = failed >= self.settings.lockout_attempts
            conn.execute(
                self.users.update()
                .where(self.users.c.id == user.id)
                .values(
                    failed_logins=0 if lock else failed,
                    locked_until=moment + timedelta(minutes=self.settings.lockout_minutes) if lock else None,
                )
            )
            return None, "Wrong email or password."
        if user.status == "pending":
            return None, "Your access request is still waiting for approval."
        if user.status != "active" or user.archived:
            return None, "This account is disabled."
        conn.execute(
            self.users.update()
            .where(self.users.c.id == user.id)
            .values(failed_logins=0, locked_until=None, last_login_at=moment)
        )
        return user, None

    def open_session(self, conn: Connection, user_id: int, ip: str = "", agent: str = "") -> str:
        raw, moment = token(), now()
        conn.execute(
            self.sessions.insert().values(
                user_id=user_id,
                token_hash=digest(raw),
                csrf=token(),
                created_at=moment,
                created_by=user_id,
                last_seen_at=moment,
                expires_at=moment + timedelta(hours=self.settings.session_hours),
                ip=ip[:45],
                user_agent=agent[:255],
            )
        )
        return raw

    def session(self, conn: Connection, raw: str | None) -> Session | None:
        if not raw:
            return None
        s, moment = self.sessions, now()
        row = conn.execute(
            sa.select(s.c.id, s.c.user_id, s.c.csrf, s.c.last_seen_at).where(
                s.c.token_hash == digest(raw), s.c.revoked_at.is_(None), s.c.expires_at > moment
            )
        ).first()
        if row is None:
            return None
        if row.last_seen_at is None or (moment - row.last_seen_at).total_seconds() > 60:
            conn.execute(s.update().where(s.c.id == row.id).values(last_seen_at=moment))
        return Session(row.id, row.user_id, row.csrf)

    def close_sessions(self, conn: Connection, user_id: int, keep: int | None = None) -> int:
        s = self.sessions
        query = s.update().where(s.c.user_id == user_id, s.c.revoked_at.is_(None))
        if keep is not None:
            query = query.where(s.c.id != keep)
        return conn.execute(query.values(revoked_at=now())).rowcount

    def close_session(self, conn: Connection, session_id: int) -> None:
        conn.execute(self.sessions.update().where(self.sessions.c.id == session_id).values(revoked_at=now()))

    def issue_link(self, conn: Connection, user_id: int, by: int | None = None) -> str:
        raw, moment, t = token(), now(), self.tokens
        conn.execute(t.update().where(t.c.user_id == user_id, t.c.used_at.is_(None)).values(used_at=moment))
        conn.execute(
            t.insert().values(
                user_id=user_id,
                purpose="password",
                token_hash=digest(raw),
                expires_at=moment + timedelta(minutes=self.settings.reset_token_minutes),
                created_at=moment,
                created_by=by or user_id,
            )
        )
        return raw

    def redeem_link(self, conn: Connection, raw: str, consume: bool = False) -> Any:
        t, moment = self.tokens, now()
        row = conn.execute(
            sa.select(t).where(t.c.token_hash == digest(raw), t.c.used_at.is_(None), t.c.expires_at > moment)
        ).first()
        if row is not None and consume:
            conn.execute(t.update().where(t.c.id == row.id).values(used_at=moment))
        return row

    def set_password(self, conn: Connection, user_id: int, password: str) -> None:
        conn.execute(
            self.users.update()
            .where(self.users.c.id == user_id)
            .values(
                password_hash=hash_password(password),
                password_changed_at=now(),
                must_change_password=False,
                failed_logins=0,
                locked_until=None,
                updated_at=now(),
                updated_by=user_id,
                version=self.users.c.version + 1,
            )
        )
