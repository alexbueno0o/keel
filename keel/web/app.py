"""Builds the web application from the settings and the installed apps."""

from __future__ import annotations

import asyncio
import importlib
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import sqlalchemy as sa
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from jinja2 import ChoiceLoader, Environment, FileSystemLoader
from starlette.exceptions import HTTPException

from keel import core
from keel.crud import display
from keel.db import connect, now
from keel.errors import KeelError
from keel.filters import describe
from keel.registry import Registry
from keel.security import Auth
from keel.settings import Settings
from keel.spec import OPERATIONS, App
from keel.web import pages_admin, pages_auth, pages_tables
from keel.web.kernel import CsrfFailed, Kernel, Redirect, queries

HERE = Path(__file__).parent
HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "DENY",
}


def load_apps(settings: Settings) -> list[App]:
    return [core.app, *(importlib.import_module(code).app for code in settings.app_codes)]


def number(value: Any) -> str:
    return "" if value is None else f"{value:,.0f}".replace(",", "\u202f")


def qs(query: dict[str, Any], **changes: Any) -> str:
    merged = {**query, **{k.replace("__", "."): v for k, v in changes.items()}}
    return "?" + urlencode({k: v for k, v in merged.items() if v not in ("", None)})


def ago(moment: datetime | None) -> str:
    if moment is None:
        return ""
    seconds = int((now() - moment).total_seconds())
    for size, unit in ((86400 * 30, "month"), (86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            n = seconds // size
            return f"{n} {unit}{'s' if n > 1 else ''} ago"
    return "just now"


EVENTS = {"create": "created it", "update": "changed", "archive": "archived it", "restore": "restored it"}


def event(code: str) -> str:
    return EVENTS.get(code, code.replace("_", " "))


def initials(name: str) -> str:
    parts = [p for p in (name or "?").split() if p]
    return "".join(p[0] for p in parts[:2]).upper()


def create_app(settings: Settings | None = None, apps: list[App] | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    apps = apps if apps is not None else load_apps(settings)
    registry = Registry(apps)
    engine = connect(settings.database_url)

    @sa.event.listens_for(engine, "before_cursor_execute")
    def _count(*_: Any) -> None:
        holder = queries.get(None)
        if holder is not None:
            holder[0] += 1

    loaders = [FileSystemLoader(a.templates) for a in apps if a.templates] + [FileSystemLoader(HERE / "templates")]
    templates = Jinja2Templates(env=Environment(loader=ChoiceLoader(loaders), autoescape=True))
    templates.env.globals.update(
        settings=settings, operations=OPERATIONS, display=display, number=number, qs=qs, describe=describe
    )
    templates.env.filters.update(display=display, number=number, ago=ago, initials=initials, event=event)

    web = FastAPI(title=settings.company, docs_url=None, redoc_url=None, openapi_url=None)
    web.state.kernel = Kernel(
        settings,
        registry,
        engine,
        templates,
        Auth(registry, settings),
        {p: s for a in apps for p, s in a.screens.items()},
    )
    web.mount("/static/keel", StaticFiles(directory=HERE / "static"), name="static")
    for a in apps:
        if a.static:
            web.mount(f"/static/{a.code}", StaticFiles(directory=a.static), name=f"static-{a.code}")
    web.include_router(pages_auth.router)
    web.include_router(pages_admin.router)
    web.include_router(pages_tables.router)
    for a in apps:
        if a.router is not None:
            web.include_router(a.router)

    @web.middleware("http")
    async def measure(request: Request, call_next: Any) -> Response:
        holder = [0]
        token = queries.set(holder)
        started = time.perf_counter()
        request.state.started = started
        try:
            response: Response = await call_next(request)
        finally:
            queries.reset(token)
        response.headers.update(HEADERS)
        path = request.url.path
        if settings.timing and not path.startswith("/static") and path != "/favicon.ico":
            ms = int((time.perf_counter() - started) * 1000)
            user = getattr(request.state, "user_id", None)
            record = (request.method, path[:255], response.status_code, ms, holder[0], user)
            asyncio.get_running_loop().run_in_executor(None, _save_timing, engine, registry, record)
        return response

    @web.exception_handler(Redirect)
    async def _redirect(request: Request, exc: Redirect) -> Response:
        if request.headers.get("HX-Request"):
            return Response(status_code=204, headers={"HX-Redirect": exc.url})
        return RedirectResponse(exc.url, status_code=303)

    @web.exception_handler(CsrfFailed)
    async def _csrf(request: Request, _: CsrfFailed) -> Response:
        return problem(request, 403, "This page has expired", "Reload it and try again.")

    @web.exception_handler(KeelError)
    async def _keel(request: Request, exc: KeelError) -> Response:
        return problem(request, exc.status, "That did not work", exc.message)

    @web.exception_handler(HTTPException)
    async def _http(request: Request, exc: HTTPException) -> Response:
        if exc.status_code == 404:
            return problem(request, 404, "Nothing here", "The page you are looking for does not exist.")
        return problem(request, exc.status_code, "That did not work", str(exc.detail))

    def problem(request: Request, status: int, title: str, message: str) -> Response:
        if request.headers.get("HX-Request"):
            return PlainTextResponse(message, status_code=status)
        page = templates.get_template("error.html").render(request=request, status=status, title=title, message=message)
        return HTMLResponse(page, status_code=status, headers=HEADERS)

    return web


def _save_timing(engine: Any, registry: Registry, record: tuple[Any, ...]) -> None:
    method, path, status, ms, count, user = record
    try:
        with engine.begin() as conn:
            conn.execute(
                registry.table("aud_timings")
                .insert()
                .values(
                    method=method, path=path, status=status, ms=ms, queries=count, created_by=user, created_at=now()
                )
            )
    except sa.exc.SQLAlchemyError:
        pass
