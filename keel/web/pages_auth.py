"""Signing in and out, registering, recovering a password and the person's own account."""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends
from fastapi.responses import Response
from starlette.datastructures import FormData

from keel.access import Principal
from keel.admin import password_message
from keel.crud import Repo
from keel.db import new_id, now
from keel.errors import NotFound
from keel.mail import queue
from keel.security import hash_password, password_problem, verify_password
from keel.web import trail
from keel.web.kernel import SESSION_COOKIE, Web, anyone, form_of, signed_in

router = APIRouter()


def audit(web: Web, event: str, user_id: int | None, changes: dict[str, Any] | None = None) -> None:
    repo = Repo(web.conn, web.registry, web.principal or Principal(user_id or 0))
    repo.ip = web.ip
    repo.audit(event, "iam_users", user_id, changes)


def local(target: str) -> str:
    return target if target.startswith("/") and not target.startswith("//") else "/"


def demo_accounts(web: Web) -> list[tuple[str, str, str]]:
    seen: dict[str, tuple[str, str, str]] = {}
    for app in web.registry.apps.values():
        for account in app.accounts:
            seen.setdefault(account[0], account)
    return list(seen.values())


@router.get("/login")
def login_page(web: Web = Depends(anyone), next: str = "/") -> Response:
    if web.user:
        return web.redirect(local(next))
    return web.render("auth/login.html", next=local(next), accounts=demo_accounts(web))


@router.post("/login")
def login(web: Web = Depends(anyone), form: FormData = Depends(form_of)) -> Response:
    address, password = str(form.get("email", "")), str(form.get("password", ""))
    target = local(str(form.get("next", "/")))
    user, problem = web.kernel.auth.authenticate(web.conn, address, password)
    if user is None:
        known = web.kernel.auth.user_by_email(web.conn, address)
        audit(web, "sign_in_failed", known.id if known else None, {"email": [None, address[:120]]})
        return web.render(
            "auth/login.html", status=400, error=problem, email=address, next=target, accounts=demo_accounts(web)
        )
    raw = web.kernel.auth.open_session(web.conn, user.id, web.ip, web.request.headers.get("user-agent", ""))
    audit(web, "sign_in", user.id)
    web.cookies.append((SESSION_COOKIE, raw))
    return web.redirect("/account?first=1" if user.must_change_password else target)


@router.post("/logout")
def logout(web: Web = Depends(anyone)) -> Response:
    if web.session:
        web.kernel.auth.close_session(web.conn, web.session.id)
        audit(web, "sign_out", web.session.user_id)
    web.cookies.append((SESSION_COOKIE, None))
    return web.redirect("/login", "You are signed out.")


def requestable_roles(web: Web) -> list[Any]:
    roles, apps = web.registry.table("iam_roles"), web.registry.table("sys_apps")
    return list(
        web.conn.execute(
            sa.select(roles.c.id, roles.c.name, apps.c.name.label("app"))
            .join(apps, roles.c.app_id == apps.c.id)
            .where(apps.c.code != "core", sa.not_(roles.c.archived))
            .order_by(apps.c.name, roles.c.name)
        ).all()
    )


@router.get("/register")
def register_page(web: Web = Depends(anyone)) -> Response:
    if not web.settings.registration:
        raise NotFound("Registration is closed. Ask an administrator for an account.")
    return web.render("auth/register.html", roles=requestable_roles(web), values={})


@router.post("/register")
def register(web: Web = Depends(anyone), form: FormData = Depends(form_of)) -> Response:
    if not web.settings.registration:
        raise NotFound("Registration is closed. Ask an administrator for an account.")
    values = {k: str(form.get(k, "")).strip() for k in ("name", "email", "password", "confirm", "role_id", "message")}
    errors: dict[str, str] = {}
    if not values["name"]:
        errors["name"] = "Required."
    if "@" not in values["email"] or " " in values["email"]:
        errors["email"] = "Not a valid email."
    if problem := password_problem(values["password"], web.settings, values["email"], values["name"]):
        errors["password"] = problem
    elif values["password"] != values["confirm"]:
        errors["confirm"] = "The passwords do not match."
    roles = requestable_roles(web)
    role_id = int(values["role_id"]) if values["role_id"].isdigit() else None
    if role_id is not None and role_id not in {r.id for r in roles}:
        errors["role_id"] = "Choose one of the roles."
    if errors:
        return web.render("auth/register.html", status=400, roles=roles, values=values, errors=errors)
    if web.kernel.auth.user_by_email(web.conn, values["email"]) is None:
        t, moment = web.registry.tables, now()
        user_id = new_id(
            web.conn.execute(
                t["iam_users"]
                .insert()
                .values(
                    email=values["email"].lower(),
                    name=values["name"],
                    password_hash=hash_password(values["password"]),
                    status="pending",
                    created_at=moment,
                )
            )
        )
        web.conn.execute(
            t["iam_requests"]
            .insert()
            .values(
                user_id=user_id,
                role_id=role_id,
                message=values["message"] or None,
                created_at=moment,
                created_by=user_id,
            )
        )
        audit(web, "register", user_id)
        users = t["iam_users"]
        for admin in web.conn.execute(
            sa.select(users).where(users.c.is_superuser == sa.true(), users.c.status == "active")
        ):
            review = f"{web.settings.base_url}/t/iam_requests"
            body = f"{values['name']} ({values['email']}) asked for access.\n\nReview it: {review}"
            queue(web.conn, web.registry, admin.email, "New access request", body, user_id)
    return web.render(
        "auth/notice.html",
        title="Request sent",
        message="An administrator will review it. You will get an email when you can sign in.",
    )


@router.get("/forgot")
def forgot_page(web: Web = Depends(anyone)) -> Response:
    return web.render("auth/forgot.html")


@router.post("/forgot")
def forgot(web: Web = Depends(anyone), form: FormData = Depends(form_of)) -> Response:
    address = str(form.get("email", ""))
    user = web.kernel.auth.user_by_email(web.conn, address)
    link = ""
    if user is not None and user.status == "active" and not user.archived:
        raw = web.kernel.auth.issue_link(web.conn, user.id)
        link = f"{web.settings.base_url}/reset/{raw}"
        queue(
            web.conn,
            web.registry,
            user.email,
            "Choose your password",
            password_message(web.settings, user.name, link),
            user.id,
        )
        audit(web, "password_link", user.id)
    return web.render(
        "auth/notice.html",
        title="Check your inbox",
        message="If the email belongs to an account, a link to choose a new password is on its way.",
        demo_link=link if web.settings.demo else "",
    )


@router.get("/reset/{raw}")
def reset_page(raw: str, web: Web = Depends(anyone)) -> Response:
    if web.kernel.auth.redeem_link(web.conn, raw) is None:
        return web.render(
            "auth/notice.html", status=410, title="This link has expired", message="Ask for a new one.", retry=True
        )
    return web.render("auth/reset.html", raw=raw)


@router.post("/reset/{raw}")
def reset(raw: str, web: Web = Depends(anyone), form: FormData = Depends(form_of)) -> Response:
    link = web.kernel.auth.redeem_link(web.conn, raw)
    if link is None:
        return web.render(
            "auth/notice.html", status=410, title="This link has expired", message="Ask for a new one.", retry=True
        )
    users = web.registry.table("iam_users")
    user = web.conn.execute(sa.select(users).where(users.c.id == link.user_id)).one()
    password, confirm = str(form.get("password", "")), str(form.get("confirm", ""))
    problem = password_problem(password, web.settings, user.email, user.name)
    if not problem and password != confirm:
        problem = "The passwords do not match."
    if problem:
        return web.render("auth/reset.html", status=400, raw=raw, error=problem)
    web.kernel.auth.redeem_link(web.conn, raw, consume=True)
    web.kernel.auth.set_password(web.conn, user.id, password)
    web.kernel.auth.close_sessions(web.conn, user.id)
    audit(web, "password_reset", user.id)
    return web.redirect("/login", "Your password is set. Sign in with it.")


def account_context(web: Web) -> dict[str, Any]:
    s = web.registry.table("iam_sessions")
    sessions = web.conn.execute(
        sa.select(s)
        .where(s.c.user_id == web.user.id, s.c.revoked_at.is_(None), s.c.expires_at > now())
        .order_by(s.c.last_seen_at.desc())
    ).all()
    return {
        "sessions": sessions,
        "grants": web.principal.grants if web.principal else (),
        "trail": [trail.Crumb("Home", "/", "home"), trail.Crumb("Your account", "/account", "record")],
    }


@router.get("/account")
def account(web: Web = Depends(signed_in), first: int = 0) -> Response:
    return web.render("auth/account.html", first=bool(first or web.user.must_change_password), **account_context(web))


@router.post("/account")
def account_save(web: Web = Depends(signed_in), form: FormData = Depends(form_of)) -> Response:
    name = str(form.get("name", "")).strip()
    if not name:
        return web.render("auth/account.html", status=400, name_error="Required.", **account_context(web))
    users = web.registry.table("iam_users")
    web.conn.execute(
        users.update().where(users.c.id == web.user.id).values(name=name, updated_at=now(), updated_by=web.user.id)
    )
    audit(web, "update", web.user.id, {"name": [web.user.name, name]})
    return web.redirect("/account", "Saved.")


@router.post("/account/password")
def account_password(web: Web = Depends(signed_in), form: FormData = Depends(form_of)) -> Response:
    current, password, confirm = (str(form.get(k, "")) for k in ("current", "password", "confirm"))
    problem = None
    if not verify_password(web.user.password_hash, current):
        problem = "The current password is not right."
    elif password == current:
        problem = "Choose a password you have not used here."
    else:
        problem = password_problem(password, web.settings, web.user.email, web.user.name)
        if not problem and password != confirm:
            problem = "The passwords do not match."
    if problem:
        return web.render(
            "auth/account.html",
            status=400,
            password_error=problem,
            first=web.user.must_change_password,
            **account_context(web),
        )
    web.kernel.auth.set_password(web.conn, web.user.id, password)
    closed = web.kernel.auth.close_sessions(web.conn, web.user.id, keep=web.session.id if web.session else None)
    audit(web, "password_change", web.user.id, {"other_sessions_closed": [None, closed]})
    return web.redirect("/", "Your password is changed.")


@router.post("/account/sessions/{session_id}/close")
def account_close(session_id: int, web: Web = Depends(signed_in)) -> Response:
    s = web.registry.table("iam_sessions")
    web.conn.execute(s.update().where(s.c.id == session_id, s.c.user_id == web.user.id).values(revoked_at=now()))
    audit(web, "sign_out", web.user.id, {"session": [None, session_id]})
    return web.redirect("/account", "That session is closed.")


@router.post("/account/sessions/close-others")
def account_close_others(web: Web = Depends(signed_in)) -> Response:
    count = web.kernel.auth.close_sessions(web.conn, web.user.id, keep=web.session.id if web.session else None)
    audit(web, "sign_out_everywhere", web.user.id, {"sessions": [None, count]})
    return web.redirect("/account", f"{count} other session{'s' if count != 1 else ''} closed.")
