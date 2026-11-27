"""Actions and rules of the administration tables."""

from __future__ import annotations

import sqlalchemy as sa

from keel.access import parse_value
from keel.context import ActionContext, SaveContext
from keel.db import now
from keel.mail import queue
from keel.security import Auth
from keel.settings import Settings


def _auth(ctx: ActionContext) -> Auth:
    return Auth(ctx.repo.registry, ctx.settings or Settings())


def password_message(settings: Settings, name: str, link: str) -> str:
    return (
        f"Hello {name},\n\nUse this link to choose your password for {settings.company}:\n\n{link}\n\n"
        f"It works once and expires in {settings.reset_token_minutes} minutes. "
        "If you did not expect it, you can ignore this message."
    )


def send_password_link(ctx: ActionContext) -> str:
    settings = ctx.settings or Settings()
    user = ctx.record or {}
    raw = _auth(ctx).issue_link(ctx.conn, ctx.id, ctx.principal.user_id)
    link = f"{settings.base_url}/reset/{raw}"
    queue(
        ctx.conn,
        ctx.repo.registry,
        user["email"],
        "Choose your password",
        password_message(settings, user["name"], link),
    )
    ctx.audit("password_link")
    return f"A password link was sent to {user['email']}."


def unlock(ctx: ActionContext) -> str:
    users = ctx.repo.registry.table("iam_users")
    ctx.conn.execute(users.update().where(users.c.id == ctx.id).values(failed_logins=0, locked_until=None))
    ctx.audit("unlock")
    return "The account is unlocked."


def revoke_sessions(ctx: ActionContext) -> str:
    count = _auth(ctx).close_sessions(ctx.conn, ctx.id)
    ctx.audit("sign_out_everywhere", {"sessions": [None, count]})
    return f"{count} open session{'s' if count != 1 else ''} closed."


def check_permission(ctx: SaveContext) -> None:
    ops = (ctx.value("operations") or "").upper().replace(" ", "")
    if not ops or set(ops) - set("CRUDEA"):
        ctx.fail("operations", "Use only the letters C R U D E A.")
    ctx.values["operations"] = "".join(op for op in "CRUDEA" if op in ops)
    tables = ctx.repo.registry.table("sys_tables")
    name = ctx.repo.conn.execute(sa.select(tables.c.name).where(tables.c.id == ctx.value("table_id"))).scalar()
    if name not in ctx.repo.registry.specs:
        ctx.fail("table_id", "This table is not installed.")
    spec = ctx.repo.registry.spec(str(name))
    for key in ("hidden_fields", "readonly_fields"):
        unknown = [n.strip() for n in (ctx.value(key) or "").split(",") if n.strip() and not spec.has(n.strip())]
        if unknown:
            ctx.fail(key, f"Unknown field: {', '.join(unknown)}.")
    codes = {a.code for a in spec.actions}
    unknown = [n.strip() for n in (ctx.value("actions") or "").split(",") if n.strip() and n.strip() not in codes]
    if unknown:
        ctx.fail("actions", f"Unknown action: {', '.join(unknown)}. Available: {', '.join(sorted(codes)) or 'none'}.")


def check_condition(ctx: SaveContext) -> None:
    registry = ctx.repo.registry
    fields, tables = registry.table("sys_fields"), registry.table("sys_tables")
    row = ctx.repo.conn.execute(
        sa.select(fields.c.name, tables.c.name.label("table"))
        .join(tables, fields.c.table_id == tables.c.id)
        .where(fields.c.id == ctx.value("field_id"))
    ).first()
    if row is None or row.table not in registry.specs or not registry.spec(row.table).has(row.name):
        ctx.fail("field_id", "This field is not installed.")
        return
    field = registry.spec(row.table).field(row.name)
    operator, value = ctx.value("operator"), ctx.value("value") or ""
    if operator in ("is empty", "is not empty"):
        return
    if not value.strip():
        ctx.fail("value", "This operator needs a value.")
    parts = value.split(",") if operator in ("in", "not in") else [value]
    try:
        for part in parts:
            parse_value(field, part)
    except ValueError:
        ctx.fail("value", f"Not a valid value for {field.label} ({field.type}).")


def is_pending(ctx: ActionContext) -> str | None:
    return None if (ctx.record or {}).get("status") == "pending" else "This request has already been decided."


def approve_request(ctx: ActionContext) -> str:
    registry, record = ctx.repo.registry, ctx.record or {}
    scope_id = int(ctx.inputs["scope_id"])
    assignments, users, requests = (registry.table(n) for n in ("iam_assignments", "iam_users", "iam_requests"))
    moment, me = now(), ctx.principal.user_id
    ctx.conn.execute(users.update().where(users.c.id == record["user_id"]).values(status="active", updated_at=moment))
    held = ctx.conn.execute(
        sa.select(assignments.c.id).where(
            assignments.c.user_id == record["user_id"], assignments.c.scope_id == scope_id
        )
    ).first()
    if held is None:
        ctx.conn.execute(
            assignments.insert().values(user_id=record["user_id"], scope_id=scope_id, created_at=moment, created_by=me)
        )
    ctx.conn.execute(
        requests.update()
        .where(requests.c.id == ctx.id)
        .values(status="approved", scope_id=scope_id, decided_by=me, decided_at=moment, version=requests.c.version + 1)
    )
    user = ctx.conn.execute(sa.select(users).where(users.c.id == record["user_id"])).one()
    settings = ctx.settings or Settings()
    queue(
        ctx.conn,
        registry,
        user.email,
        "Your access was approved",
        f"Hello {user.name},\n\nYou can now sign in to {settings.company}: {settings.base_url}/login\n",
    )
    ctx.audit("approve", {"scope_id": [None, scope_id]})
    return f"{user.name} can sign in now."


def reject_request(ctx: ActionContext) -> str:
    registry, record = ctx.repo.registry, ctx.record or {}
    users, requests = registry.table("iam_users"), registry.table("iam_requests")
    moment = now()
    ctx.conn.execute(users.update().where(users.c.id == record["user_id"]).values(status="disabled", updated_at=moment))
    ctx.conn.execute(
        requests.update()
        .where(requests.c.id == ctx.id)
        .values(status="rejected", decided_by=ctx.principal.user_id, decided_at=moment, version=requests.c.version + 1)
    )
    ctx.audit("reject")
    return "The request was rejected."
