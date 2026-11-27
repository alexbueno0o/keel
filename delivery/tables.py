"""Sprints and work items."""

from __future__ import annotations

from keel import Table, choice, date, integer, longtext, ref, text
from keel.context import SaveContext

STATUSES = ("backlog", "todo", "doing", "review", "done")
POINTS = (1, 2, 3, 5, 8, 13)


def check_sprint(ctx: SaveContext) -> None:
    start, end = ctx.value("starts_on"), ctx.value("ends_on")
    if start and end and end < start:
        ctx.fail("ends_on", "The sprint ends before it starts.")


def check_item(ctx: SaveContext) -> None:
    points = ctx.value("points")
    if points is not None and points not in POINTS:
        ctx.fail("points", f"Use one of {', '.join(map(str, POINTS))}.")
    if ctx.value("status") not in ("backlog", None) and ctx.value("sprint_id") is None:
        ctx.fail("sprint_id", "Put the item in a sprint before you start it.")


tables = [
    Table(
        "dv_sprints",
        "Sprints",
        [
            text("name", required=True, unique=True),
            date("starts_on", required=True),
            date("ends_on", required=True),
            choice("status", ("planned", "active", "done"), required=True, default="planned"),
            longtext("goal"),
        ],
        description="Time boxes with a goal",
        list_columns=("name", "starts_on", "ends_on", "status"),
        order_by=("-starts_on",),
        before_save=check_sprint,
    ),
    Table(
        "dv_items",
        "Items",
        [
            text("title", required=True),
            choice("kind", ("story", "bug", "task", "chore"), required=True, default="story"),
            choice("status", STATUSES, required=True, default="backlog"),
            choice("priority", ("low", "normal", "high", "urgent"), required=True, default="normal"),
            integer("points", help="Fibonacci: 1, 2, 3, 5, 8 or 13"),
            ref("sprint_id", "dv_sprints", title="Sprint"),
            ref("assignee_id", "iam_users", title="Assignee"),
            ref("app_id", "sys_apps", title="App"),
            longtext("description"),
        ],
        description="Stories, bugs and tasks",
        record_name=("title",),
        list_columns=("title", "kind", "status", "priority", "points", "sprint_id", "assignee_id", "app_id"),
        order_by=("-id",),
        before_save=check_item,
    ),
]
