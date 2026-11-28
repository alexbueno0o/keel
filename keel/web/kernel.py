"""The request context every page receives: connection, person, repository and rendering."""

from __future__ import annotations

import secrets
import time
from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, unquote

import sqlalchemy as sa
from fastapi import Depends, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.engine import Connection, Engine
from starlette.datastructures import FormData

from keel.access import Principal, load_principal
from keel.crud import Repo
from keel.errors import Forbidden
from keel.registry import Registry
from keel.security import Auth, Session
from keel.settings import Settings
from keel.spec import App

SESSION_COOKIE = "keel_session"
CSRF_COOKIE = "keel_csrf"
FLASH_COOKIE = "keel_flash"
SAFE = ("GET", "HEAD", "OPTIONS")
queries: ContextVar[list[int] | None] = ContextVar("queries", default=None)


@dataclass
class Kernel:
    settings: Settings
    registry: Registry
    engine: Engine
    templates: Jinja2Templates
    auth: Auth
    screens: dict[str, tuple[str, str]] = field(default_factory=dict)


class Redirect(Exception):
    def __init__(self, url: str) -> None:
        self.url = url


class LoginRequired(Redirect):
    def __init__(self, target: str) -> None:
        super().__init__(f"/login?next={quote(target)}" if target not in ("", "/") else "/login")


class CsrfFailed(Exception):
    pass


@dataclass
class NavItem:
    title: str
    url: str
    active: bool = False


@dataclass
class Web:
    request: Request
    kernel: Kernel
    conn: Connection
    session: Session | None = None
    user: Any = None
    principal: Principal | None = None
    csrf: str = ""
    new_csrf: bool = False
    flash_message: str = ""
    cookies: list[tuple[str, str | None]] = field(default_factory=list)

    @property
    def registry(self) -> Registry:
        return self.kernel.registry

    @property
    def settings(self) -> Settings:
        return self.kernel.settings

    @property
    def repo(self) -> Repo:
        if self.principal is None:
            raise LoginRequired(str(self.request.url.path))
        repo = Repo(self.conn, self.registry, self.principal)
        repo.ip = self.ip
        return repo

    @property
    def access(self) -> Principal:
        """The person signed in. Pages behind `signed_in` always have one."""
        if self.principal is None:
            raise LoginRequired(str(self.request.url.path))
        return self.principal

    @property
    def brand(self) -> App | None:
        """The app whose logo and colours the page wears: the current one, or the only one installed."""
        business = [a for a in self.registry.apps.values() if a.code != "core"]
        for app in (self.registry.apps.get(current_app(self)), business[0] if len(business) == 1 else None):
            if app is not None and app.logo:
                return app
        return None

    @property
    def elapsed(self) -> tuple[int, int] | None:
        """Milliseconds and SQL queries so far, shown small on every page."""
        started = getattr(self.request.state, "started", None)
        holder = queries.get(None)
        if started is None or holder is None:
            return None
        return int((time.perf_counter() - started) * 1000), holder[0]

    @property
    def ip(self) -> str:
        return self.request.client.host if self.request.client else ""

    def flash(self, message: str) -> None:
        self.cookies.append((FLASH_COOKIE, quote(message[:300])))

    def render(self, template: str, status: int = 200, **context: Any) -> Response:
        response = self.kernel.templates.TemplateResponse(
            self.request, template, {"web": self, "nav": navigation(self), **context}, status_code=status
        )
        return self.finish(response)

    def redirect(self, url: str, message: str = "") -> Response:
        if message:
            self.flash(message)
        if self.request.headers.get("HX-Request"):
            return self.finish(Response(status_code=204, headers={"HX-Redirect": url}))
        return self.finish(RedirectResponse(url, status_code=303))

    def finish(self, response: Response) -> Response:
        secure = self.settings.secure_cookies
        if self.new_csrf:
            response.set_cookie(CSRF_COOKIE, self.csrf, httponly=False, samesite="lax", secure=secure)
        if self.flash_message and not any(name == FLASH_COOKIE for name, _ in self.cookies):
            response.delete_cookie(FLASH_COOKIE)
        for name, value in self.cookies:
            if value is None:
                response.delete_cookie(name)
            elif name == SESSION_COOKIE:
                response.set_cookie(
                    name,
                    value,
                    httponly=True,
                    samesite="lax",
                    secure=secure,
                    max_age=self.settings.session_hours * 3600,
                )
            else:
                response.set_cookie(name, value, httponly=True, samesite="lax", secure=secure)
        return response

    def need(self, table: str, op: str = "R") -> None:
        if self.principal is None or not self.principal.can(table, op):
            raise Forbidden("You do not have access to this.")


def kernel_of(request: Request) -> Kernel:
    kernel: Kernel = request.app.state.kernel
    return kernel


async def csrf_guard(request: Request) -> None:
    """Double-submit check: every form and HTMX call echoes the CSRF cookie."""
    if request.method in SAFE:
        return
    sent = request.headers.get("X-CSRF-Token") or (await request.form()).get("csrf")
    if not sent or not secrets.compare_digest(str(sent), request.cookies.get(CSRF_COOKIE, "")):
        raise CsrfFailed()


async def form_of(request: Request) -> FormData:
    return await request.form()


def open_web(request: Request, _: None = Depends(csrf_guard)) -> Iterator[Web]:
    """One transaction per request, committed when the page succeeds and rolled back when it fails.

    Routes take it with scope="function", so the commit happens before the response leaves: a
    browser that follows a redirect at once always finds what the previous request saved."""
    kernel = kernel_of(request)
    with kernel.engine.begin() as conn:
        web = Web(request, kernel, conn)
        web.csrf = request.cookies.get(CSRF_COOKIE) or secrets.token_urlsafe(24)
        web.new_csrf = CSRF_COOKIE not in request.cookies
        web.flash_message = unquote(request.cookies.get(FLASH_COOKIE, ""))
        web.session = kernel.auth.session(conn, request.cookies.get(SESSION_COOKIE))
        if web.session:
            users = kernel.registry.table("iam_users")
            user = conn.execute(sa.select(users).where(users.c.id == web.session.user_id)).first()
            if user is not None and user.status == "active" and not user.archived:
                web.user = user
                request.state.user_id = user.id
                web.principal = load_principal(conn, kernel.registry, user)
        yield web


def anyone(web: Web = Depends(open_web, scope="function")) -> Web:
    """Pages open to everybody, signed in or not."""
    return web


def signed_in(web: Web = Depends(anyone)) -> Web:
    url = web.request.url
    if web.user is None:
        raise LoginRequired(url.path + (f"?{url.query}" if url.query else ""))
    if web.user.must_change_password and url.path not in ("/account", "/account/password", "/logout"):
        raise Redirect("/account?first=1")
    return web


def current_app(web: Web) -> str:
    path = web.request.url.path
    if path.startswith("/t/"):
        name = path.split("/")[2]
        return web.registry.specs[name].app if name in web.registry.specs else ""
    if path.startswith("/admin"):
        return "core"
    first = path.strip("/").split("/")[0]
    return first if first in web.registry.apps else ""


def can_open(web: Web, target: str) -> bool:
    principal = web.principal
    if principal is None:
        return False
    if not target.startswith("/"):
        return target in web.registry.specs and principal.can(target, "R")
    table, _, op = web.kernel.screens.get(target.split("?")[0], ("", ""))[1].partition(":")
    return principal.can(table, op or "R") if table else principal.superuser


def navigation(web: Web) -> dict[str, Any]:
    if web.principal is None:
        return {"apps": [], "menus": [], "app": None, "size": 0}
    t, registry = web.registry.tables, web.registry
    apps = []
    for code, app in sorted(registry.apps.items(), key=lambda item: item[0] == "core"):
        if any(web.principal.can(spec.name, "R") for spec in app.tables):
            apps.append({"code": code, "title": app.title, "url": app.home or f"/{code}", "accent": app.accent})
    active = current_app(web)
    menus: list[dict[str, Any]] = []
    if active:
        m, i, a = t["sys_menus"], t["sys_menu_items"], t["sys_apps"]
        rows = web.conn.execute(
            sa.select(m.c.id, m.c.name.label("menu"), i.c.name, i.c.target)
            .join(a, m.c.app_id == a.c.id)
            .join(i, i.c.menu_id == m.c.id)
            .where(a.c.code == active, sa.not_(m.c.archived), sa.not_(i.c.archived))
            .order_by(m.c.position, m.c.id, i.c.position, i.c.id)
        ).all()
        path = web.request.url.path
        for row in rows:
            if not can_open(web, row.target):
                continue
            url = row.target if row.target.startswith("/") else f"/t/{row.target}"
            if not menus or menus[-1]["id"] != row.id:
                menus.append({"id": row.id, "title": row.menu, "items": []})
            menus[-1]["items"].append(NavItem(row.name, url))
        # One current item, the most specific. The app's home only counts on itself, not below it.
        home = (registry.apps[active].home or f"/{active}") if active in registry.apps else ""

        def base(item: NavItem) -> str:
            return item.url.split("?")[0]

        items = [item for menu in menus for item in menu["items"]]
        matching = [i for i in items if path == base(i) or (base(i) != home and path.startswith(base(i) + "/"))]
        if matching:
            max(matching, key=lambda item: len(base(item))).active = True
        remembered = dict(
            pair.split(":", 1) for pair in web.request.cookies.get("keel_menus", "").split(",") if ":" in pair
        )
        small = len(items) <= 14
        for menu in menus:
            default = small or any(item.active for item in menu["items"])
            menu["open"] = remembered.get(str(menu["id"]), "1" if default else "0") == "1"
    size = sum(len(menu["items"]) for menu in menus)
    return {"apps": apps, "menus": menus, "app": registry.apps.get(active), "size": size}
