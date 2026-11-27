from datetime import timedelta

import pytest
import sqlalchemy as sa

from keel.db import now
from keel.security import Auth, digest, hash_password, password_problem, verify_password
from keel.settings import Settings
from tests.conftest import PASSWORD


def test_passwords_are_hashed_with_argon2() -> None:
    stored = hash_password("correct horse battery")
    assert stored.startswith("$argon2id$")
    assert verify_password(stored, "correct horse battery")
    assert not verify_password(stored, "wrong")
    assert not verify_password(None, "timing equaliser")


@pytest.mark.parametrize(
    ("password", "problem"),
    [
        ("short", "at least"),
        ("aaaaaaaaaaaaaa", "too easy"),
        ("ada.lovelace-2026", "your name"),
        ("correct horse battery", None),
    ],
)
def test_password_policy(password: str, problem: str | None) -> None:
    found = password_problem(password, Settings(), "ada.lovelace@example.com", "Ada")
    assert (found is None) if problem is None else (problem in found.lower())


def test_repeated_failures_lock_the_account(kit, conn) -> None:
    auth = Auth(kit.registry, kit.settings)
    for _ in range(kit.settings.lockout_attempts):
        user, problem = auth.authenticate(conn, "vera@keel.dev", "nope")
        assert user is None
    user, problem = auth.authenticate(conn, "vera@keel.dev", PASSWORD)
    assert user is None and "Try again" in problem


def test_pending_and_unknown_accounts_cannot_sign_in(kit, conn) -> None:
    auth = Auth(kit.registry, kit.settings)
    assert "waiting" in auth.authenticate(conn, "riley@keel.dev", PASSWORD)[1]
    assert auth.authenticate(conn, "ghost@keel.dev", PASSWORD) == (None, "Wrong email or password.")


def test_sessions_store_only_a_digest_and_can_be_revoked(kit, conn) -> None:
    auth = Auth(kit.registry, kit.settings)
    user = kit.user(conn, "sam@keel.dev")
    raw = auth.open_session(conn, user.id)
    s = kit.registry.table("iam_sessions")
    assert conn.execute(sa.select(s.c.id).where(s.c.token_hash == raw)).first() is None
    assert conn.execute(sa.select(s.c.id).where(s.c.token_hash == digest(raw))).first() is not None
    assert auth.session(conn, raw).user_id == user.id
    auth.close_sessions(conn, user.id)
    assert auth.session(conn, raw) is None


def test_expired_sessions_do_not_work(kit, conn) -> None:
    auth = Auth(kit.registry, kit.settings)
    raw = auth.open_session(conn, kit.user(conn, "sam@keel.dev").id)
    s = kit.registry.table("iam_sessions")
    conn.execute(s.update().where(s.c.token_hash == digest(raw)).values(expires_at=now() - timedelta(hours=1)))
    assert auth.session(conn, raw) is None


def test_password_links_work_once(kit, conn) -> None:
    auth = Auth(kit.registry, kit.settings)
    user = kit.user(conn, "sam@keel.dev")
    old = auth.issue_link(conn, user.id)
    raw = auth.issue_link(conn, user.id)
    assert auth.redeem_link(conn, old) is None, "a new link cancels the previous one"
    assert auth.redeem_link(conn, raw, consume=True).user_id == user.id
    assert auth.redeem_link(conn, raw) is None
