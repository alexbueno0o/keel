"""Demo sprints and items: the next improvements of the platform itself."""

from __future__ import annotations

from datetime import date, timedelta

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from keel.db import new_id, now
from keel.registry import Registry

ITEMS = [
    ("Email a reminder one week before a campaign deadline", "story", "doing", "high", 5, "forecast"),
    ("Single sign-on with the company directory", "story", "todo", "high", 8, "core"),
    ("Show the baseline under each volume on demand", "story", "review", "normal", 3, "forecast"),
    ("Grid: paste a block of numbers from a spreadsheet", "story", "todo", "normal", 5, "forecast"),
    ("Release import fails on files saved with a semicolon", "bug", "done", "urgent", 2, "forecast"),
    ("Permission matrix: copy a role", "story", "done", "normal", 3, "core"),
    ("Explain access: show the inherited filters step by step", "task", "doing", "normal", 3, "core"),
    ("Archive campaigns older than three years", "chore", "todo", "low", 2, "forecast"),
    ("Dark theme for the printed Excel header", "chore", "done", "low", 1, "core"),
    ("Two-factor sign-in with an authenticator app", "story", "backlog", "high", 8, "core"),
    ("Per-app colour in the sidebar", "story", "backlog", "low", 2, "core"),
    ("Metrics: trend of reviewed programs per day", "story", "backlog", "normal", 5, "forecast"),
]


def load(conn: Connection, registry: Registry) -> None:
    t, moment, today = registry.tables, now(), date.today()
    users: dict[str, int] = dict(conn.execute(sa.select(t["iam_users"].c.email, t["iam_users"].c.id)).all())
    apps: dict[str, int] = dict(conn.execute(sa.select(t["sys_apps"].c.code, t["sys_apps"].c.id)).all())
    stamp = {"created_at": moment, "created_by": users.get("admin@keel.dev"), "version": 1, "archived": False}
    sprint = t["dv_sprints"]
    last = new_id(
        conn.execute(
            sprint.insert().values(
                name="Sprint 14",
                starts_on=today - timedelta(days=24),
                ends_on=today - timedelta(days=11),
                status="done",
                goal="Faster grid and safer imports.",
                **stamp,
            )
        )
    )
    active = new_id(
        conn.execute(
            sprint.insert().values(
                name="Sprint 15",
                starts_on=today - timedelta(days=10),
                ends_on=today + timedelta(days=4),
                status="active",
                goal="Deadlines people do not miss, and sign-in with the company account.",
                **stamp,
            )
        )
    )
    team = [users.get(e) for e in ("planner@keel.dev", "admin@keel.dev", "nora@keel.dev")]
    rows = []
    for n, (title, kind, status, priority, points, app) in enumerate(ITEMS):
        sprint_id = None if status == "backlog" else (last if status == "done" and n % 2 else active)
        rows.append(
            {
                "title": title,
                "kind": kind,
                "status": status,
                "priority": priority,
                "points": points,
                "sprint_id": sprint_id,
                "assignee_id": None if status == "backlog" else team[n % len(team)],
                "app_id": apps.get(app),
                "description": None,
                **stamp,
            }
        )
    conn.execute(t["dv_items"].insert(), rows)
    roles, scopes = t["iam_roles"], t["iam_scopes"]
    for address, role in (
        ("planner@keel.dev", "Product owner"),
        ("nora@keel.dev", "Team member"),
        ("sam@keel.dev", "Team member"),
    ):
        scope = conn.execute(
            sa.select(scopes.c.id)
            .join(roles, scopes.c.role_id == roles.c.id)
            .where(roles.c.name == role, scopes.c.name == "Everything")
        ).scalar()
        if scope and users.get(address):
            conn.execute(t["iam_assignments"].insert().values(user_id=users[address], scope_id=scope, **stamp))
