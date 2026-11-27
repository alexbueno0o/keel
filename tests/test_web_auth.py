import re

import sqlalchemy as sa

from keel.security import Auth
from tests.conftest import PASSWORD, post


def test_pages_need_a_session(kit) -> None:
    client = kit.client()
    response = client.get("/forecast", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/login?next=/forecast"


def test_sign_in_redirects_back_and_sign_out_ends_the_session(kit) -> None:
    client = kit.client()
    response = post(client, "/login", {"email": "vera@keel.dev", "password": PASSWORD, "next": "/forecast"})
    assert response.headers["location"] == "/forecast"
    assert client.get("/forecast").status_code == 200
    post(client, "/logout")
    assert client.get("/forecast", follow_redirects=False).status_code == 303


def test_open_redirects_are_refused(kit) -> None:
    client = kit.client()
    response = post(client, "/login", {"email": "vera@keel.dev", "password": PASSWORD, "next": "//evil.example"})
    assert response.headers["location"] == "/"


def test_wrong_passwords_are_recorded(kit) -> None:
    client = kit.client()
    response = post(client, "/login", {"email": "vera@keel.dev", "password": "nope"})
    assert response.status_code == 400 and "Wrong email or password" in response.text
    with kit.engine.connect() as conn:
        a = kit.registry.table("aud_events")
        assert conn.execute(sa.select(a.c.id).where(a.c.event == "sign_in_failed")).first()


def test_forms_without_the_csrf_token_are_rejected(kit) -> None:
    client = kit.client("planner@keel.dev")
    response = client.post("/t/fc_regions/new", data={"name": "Atlantis"})
    assert response.status_code == 403 and "expired" in response.text


def test_security_headers(kit) -> None:
    response = kit.client().get("/login")
    assert "default-src 'self'" in response.headers["content-security-policy"]
    assert response.headers["x-frame-options"] == "DENY"


def test_registration_waits_for_approval(kit) -> None:
    client = kit.client()
    form = {
        "name": "Kim Kestrel",
        "email": "kim@keel.dev",
        "password": "a quiet harbour at dawn",
        "confirm": "a quiet harbour at dawn",
        "message": "Kestrel in Europe",
    }
    response = post(client, "/register", form)
    assert response.status_code == 200 and "Request sent" in response.text
    assert (
        "waiting for approval" in post(client, "/login", {"email": "kim@keel.dev", "password": form["password"]}).text
    )
    admin = kit.client("admin@keel.dev")
    with kit.engine.connect() as conn:
        r, u, s = (kit.registry.table(n) for n in ("iam_requests", "iam_users", "iam_scopes"))
        request = conn.execute(
            sa.select(r.c.id).join(u, r.c.user_id == u.c.id).where(u.c.email == "kim@keel.dev")
        ).scalar()
        scope = conn.execute(sa.select(s.c.id).where(s.c.name == "Everything")).scalars().first()
    assert post(admin, f"/t/iam_requests/{request}/actions/approve", {"scope_id": scope}).status_code == 303
    assert post(kit.client(), "/login", {"email": "kim@keel.dev", "password": form["password"]}).status_code == 303
    assert "already been decided" in admin.get(f"/t/iam_requests/{request}/actions/approve").text


def test_registration_does_not_reveal_existing_accounts(kit) -> None:
    form = {
        "name": "Someone",
        "email": "vera@keel.dev",
        "password": "a quiet harbour at dawn",
        "confirm": "a quiet harbour at dawn",
    }
    assert "Request sent" in post(kit.client(), "/register", form).text


def test_registration_checks_the_password(kit) -> None:
    form = {"name": "Short", "email": "short@keel.dev", "password": "short", "confirm": "short"}
    response = post(kit.client(), "/register", form)
    assert response.status_code == 400 and "at least" in response.text


def test_forgotten_password_flow(kit) -> None:
    client = kit.client()
    response = post(client, "/forgot", {"email": "sam@keel.dev"})
    link = re.search(r'href="http://127.0.0.1:8000(/reset/[^"]+)"', response.text).group(1)
    assert client.get(link).status_code == 200
    assert post(client, link, {"password": "x", "confirm": "x"}).status_code == 400
    new = "salt water and tide tables"
    assert post(client, link, {"password": new, "confirm": new}).headers["location"] == "/login"
    assert client.get(link).status_code == 410
    assert post(kit.client(), "/login", {"email": "sam@keel.dev", "password": new}).status_code == 303
    with kit.engine.begin() as conn:
        Auth(kit.registry, kit.settings).set_password(conn, kit.user(conn, "sam@keel.dev").id, PASSWORD)
    outbox = kit.client("admin@keel.dev").get("/t/sys_outbox")
    assert "Choose your password" in outbox.text


def test_temporary_passwords_must_be_changed_first(kit) -> None:
    with kit.engine.begin() as conn:
        users = kit.registry.table("iam_users")
        conn.execute(users.update().where(users.c.email == "vera@keel.dev").values(must_change_password=True))
    client = kit.client("vera@keel.dev")
    assert client.get("/forecast", follow_redirects=False).headers["location"] == "/account?first=1"
    response = post(
        client,
        "/account/password",
        {"current": PASSWORD, "password": "a brand new long phrase", "confirm": "a brand new long phrase"},
    )
    assert response.headers["location"] == "/"
    assert client.get("/forecast").status_code == 200
    post(
        client,
        "/account/password",
        {"current": "a brand new long phrase", "password": "keel-demo-2026 again", "confirm": "keel-demo-2026 again"},
    )
    with kit.engine.begin() as conn:
        Auth(kit.registry, kit.settings).set_password(conn, kit.user(conn, "vera@keel.dev").id, PASSWORD)


def test_closing_other_sessions(kit) -> None:
    first, second = kit.client("planner@keel.dev"), kit.client("planner@keel.dev")
    assert "This one" in second.get("/account").text
    post(second, "/account/sessions/close-others")
    assert first.get("/forecast", follow_redirects=False).status_code == 303
    assert second.get("/forecast").status_code == 200
