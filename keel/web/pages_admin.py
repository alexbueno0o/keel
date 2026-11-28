"""Home, command palette and the administration screens: permission matrix, access explainer and health."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse, Response
from starlette.datastructures import FormData

from keel.access import Rows, describe, load_principal
from keel.db import engine_name, now, server_version
from keel.errors import Forbidden, NotFound
from keel.installer import Installer
from keel.web import trail
from keel.web.kernel import Web, can_open, form_of, navigation, signed_in

router = APIRouter()


@router.get("/")
def home(web: Web = Depends(signed_in)) -> Response:
    apps = navigation(web)["apps"]
    if len(apps) == 1 and not web.user.is_superuser:
        return web.redirect(apps[0]["url"])
    a = web.registry.table("aud_events")
    recent = web.conn.execute(
        sa.select(a)
        .where(a.c.created_by == web.user.id, a.c.event.not_in(("sign_in", "sign_out", "sign_in_failed", "demo")))
        .order_by(a.c.id.desc())
        .limit(8)
    ).all()
    pending = web.repo.count("iam_requests", {"status": "pending"}) if web.access.can("iam_requests", "R") else 0
    return web.render("home.html", recent=recent, pending=pending, trail=[trail.Crumb("Home", "/", "home")])


@router.get("/palette.json")
def palette(web: Web = Depends(signed_in)) -> Response:
    items: list[dict[str, str]] = []
    for code, app in web.registry.apps.items():
        for spec in app.tables:
            if web.access.can(spec.name, "R"):
                items.append({"title": spec.title, "hint": app.title, "url": f"/t/{spec.name}"})
                if web.access.can(spec.name, "C") and spec.creatable:
                    items.append(
                        {
                            "title": f"New {spec.title.lower().rstrip('s')}",
                            "hint": app.title,
                            "url": f"/t/{spec.name}/new",
                        }
                    )
        for path, (title, _table) in app.screens.items():
            if can_open(web, path):
                items.append({"title": title, "hint": app.title, "url": path})
        if app.home and code != "core" and can_open(web, app.home):
            items.append({"title": app.title, "hint": "App", "url": app.home})
    items += [{"title": "My account", "hint": "You", "url": "/account"}]
    return JSONResponse(items)


def tables_by_id(web: Web) -> dict[int, str]:
    st = web.registry.table("sys_tables")
    return {r.id: r.name for r in web.conn.execute(sa.select(st.c.id, st.c.name).where(sa.not_(st.c.archived)))}


@router.get("/admin/matrix")
def matrix(web: Web = Depends(signed_in), app: str = "") -> Response:
    web.need("iam_permissions", "R")
    others = [c for c in web.registry.apps if c != "core"]
    code = app if app in web.registry.apps else (others[0] if others else "core")
    t = web.registry.tables
    app_id = web.conn.execute(sa.select(t["sys_apps"].c.id).where(t["sys_apps"].c.code == code)).scalar()
    roles = web.conn.execute(
        sa.select(t["iam_roles"])
        .where(t["iam_roles"].c.app_id == app_id, sa.not_(t["iam_roles"].c.archived))
        .order_by(t["iam_roles"].c.name)
    ).all()
    ids = {name: i for i, name in tables_by_id(web).items()}
    tables = [(ids[s.name], s) for s in web.registry.apps[code].tables if s.name in ids]
    p = t["iam_permissions"]
    cells = {
        (r.role_id, r.table_id): r.operations
        for r in web.conn.execute(sa.select(p).where(p.c.role_id.in_([r.id for r in roles]), sa.not_(p.c.archived)))
    }
    return web.render(
        "admin/matrix.html",
        trail=trail.view(web, "iam_roles", "Permission matrix", "/admin/matrix"),
        code=code,
        roles=roles,
        tables=tables,
        cells=cells,
        editable=web.access.can("iam_permissions", "U") and web.access.can("iam_permissions", "C"),
    )


@router.post("/admin/matrix")
def matrix_toggle(web: Web = Depends(signed_in), form: FormData = Depends(form_of)) -> Response:
    role_id, table_id, op = int(str(form["role_id"])), int(str(form["table_id"])), str(form["op"])
    if op not in "CRUDEA" or len(op) != 1:
        raise NotFound("Unknown operation.")
    repo, p = web.repo, web.registry.table("iam_permissions")
    row = web.conn.execute(sa.select(p).where(p.c.role_id == role_id, p.c.table_id == table_id)).first()
    current = set(row.operations) if row is not None and not row.archived else set()
    wanted = current ^ {op}
    letters = "".join(o for o in "CRUDEA" if o in wanted)
    if row is None:
        repo.create("iam_permissions", {"role_id": role_id, "table_id": table_id, "operations": letters})
    elif not letters:
        repo.archive("iam_permissions", row.id)
    else:
        if row.archived:
            repo.archive("iam_permissions", row.id, restore=True)
        repo.update("iam_permissions", row.id, {"operations": letters})
    return web.render("admin/_cell.html", role_id=role_id, table_id=table_id, ops=letters, editable=True)


def condition_text(web: Web, c: Any) -> str:
    """A condition in words, with names instead of ids: Programs · Customer in Northwind Motors, Halvard Automotive."""
    spec = web.registry.spec(c.table)
    f = spec.field(c.field)
    value = c.value or ""
    if f.type == "ref" and f.ref and value and value != "{me}":
        ids = [int(x) for x in value.split(",") if x.strip().isdigit()]
        names = web.repo.labels(f.ref, ids)
        value = ", ".join(names.get(i, f"#{i}") for i in ids)
    return f"{spec.title} · {f.label} {c.operator} {value}".strip()


@router.get("/admin/explain")
def explain(web: Web = Depends(signed_in), user: int = 0, table: str = "") -> Response:
    web.need("iam_assignments", "R")
    repo = web.repo
    context: dict[str, Any] = {"user_id": user, "table": table, "user_label": "", "result": None}
    if user:
        users = web.registry.table("iam_users")
        person = web.conn.execute(sa.select(users).where(users.c.id == user)).first()
        if person is None:
            raise NotFound("This person does not exist.")
        context["user_label"] = person.name
        person_row = dict(person._mapping)
        principal = load_principal(web.conn, web.registry, person)
        context["grants"] = [(g, [condition_text(web, c) for c in g.conditions]) for g in principal.grants]
        context["superuser"] = principal.superuser
        if table in web.registry.specs:
            rows = Rows(web.registry, principal)
            clause = rows.filter(table, "R")
            t = web.registry.table(table)
            total = web.conn.execute(
                sa.select(sa.func.count()).select_from(t).where(sa.not_(t.c.archived))
            ).scalar_one()
            visible = total
            if clause is not None:
                visible = web.conn.execute(
                    sa.select(sa.func.count()).select_from(t).where(sa.not_(t.c.archived), clause)
                ).scalar_one()
            sql = ""
            if clause is not None:
                sql = str(clause.compile(dialect=web.kernel.engine.dialect, compile_kwargs={"literal_binds": True}))
            spec = web.registry.spec(table)
            context["result"] = {
                "spec": spec,
                "operations": "".join(o for o in "CRUDEA" if principal.can(table, o)),
                "hidden": sorted(principal.hidden(table)),
                "readonly": sorted(principal.readonly(table)),
                "scopes": describe(web.registry, principal, table),
                "visible": visible,
                "total": total,
                "sql": sql,
                "actions": [a.title for a in spec.actions if a.run and principal.can_action(table, a.code)],
            }
    tables = [(app.title, [(s.name, s.title) for s in app.tables]) for app in web.registry.apps.values()]
    path = (
        trail.view(web, "iam_users", "Explain access", "/admin/explain", person_row)
        if user
        else trail.view(web, "iam_users", "Explain access", "/admin/explain")
    )
    return web.render("admin/explain.html", trail=path, tables=tables, labels=repo.labels, **context)


@router.get("/admin/system")
def system(web: Web = Depends(signed_in)) -> Response:
    web.need("sys_apps", "R")
    t, moment = web.registry.tables, now()
    installer = Installer(web.kernel.engine, web.registry)

    def count(table: str, *where: Any) -> int:
        return int(web.conn.execute(sa.select(sa.func.count()).select_from(t[table]).where(*where)).scalar_one())

    timings = t["aud_timings"]
    since = moment - timedelta(days=7)
    slow = web.conn.execute(
        sa.select(
            timings.c.method,
            timings.c.path,
            sa.func.count().label("hits"),
            sa.func.avg(timings.c.ms).label("avg"),
            sa.func.max(timings.c.ms).label("max"),
            sa.func.avg(timings.c.queries).label("queries"),
        )
        .where(timings.c.created_at >= since)
        .group_by(timings.c.method, timings.c.path)
        .order_by(sa.func.avg(timings.c.ms).desc())
        .limit(10)
    ).all()
    stats = {
        "Active people": count("iam_users", t["iam_users"].c.status == "active"),
        "Waiting for access": count("iam_requests", t["iam_requests"].c.status == "pending"),
        "Open sessions": count(
            "iam_sessions", t["iam_sessions"].c.revoked_at.is_(None), t["iam_sessions"].c.expires_at > moment
        ),
        "Changes in 24 h": count("aud_events", t["aud_events"].c.created_at >= moment - timedelta(days=1)),
        "Messages to send": count("sys_outbox", t["sys_outbox"].c.sent_at.is_(None)),
    }
    return web.render(
        "admin/system.html",
        trail=trail.app_home(web, "core"),
        engine=engine_name(web.kernel.engine),
        version=server_version(web.kernel.engine),
        apps=list(web.registry.apps.values()),
        steps=installer.check(web.conn),
        stats=stats,
        slow=slow,
        tables=len(web.registry.specs),
    )


@router.post("/admin/system/repair")
def repair(web: Web = Depends(signed_in)) -> Response:
    if not web.access.superuser:
        raise Forbidden("Only a superuser can repair the installation.")
    report = Installer(web.kernel.engine, web.registry).apply(conn=web.conn)
    done = sum(1 for s in report.steps if s.kind in ("create", "add"))
    web.repo.audit("repair", None, None, {"steps": [None, done]})
    return web.redirect("/admin/system", f"Repair finished: {done} change{'s' if done != 1 else ''} applied.")
