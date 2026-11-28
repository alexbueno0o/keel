"""Where a page sits in the tree: home, app, parent records, table and record.

A record hangs from its parent (the table's `parent` field, or its first required reference),
and a list filtered by that reference hangs from the parent record too. So the breadcrumb is the
same however the person arrived, and every step up keeps the filters of the level below.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from keel.spec import Table

if TYPE_CHECKING:
    from keel.web.kernel import Web

DEPTH = 6


@dataclass(frozen=True)
class Crumb:
    title: str
    url: str
    kind: str  # home, app, table, record, view, action


def parent_field(spec: Table) -> str | None:
    """The reference a record hangs from. Declared with Table(parent=...); "" makes the table a root."""
    if spec.parent is not None:
        return spec.parent or None
    return next((f.name for f in spec.own_fields if f.type == "ref" and f.required and f.ref != spec.name), None)


def app_crumbs(web: Web, spec: Table) -> list[Crumb]:
    app = web.registry.apps.get(spec.app)
    crumbs = [Crumb("Home", "/", "home")]
    if app is not None:
        crumbs.append(Crumb(app.title, app.home or f"/{app.code}", "app"))
    return crumbs


def list_url(spec: Table, filters: dict[str, Any] | None = None) -> str:
    query = urlencode({f"f.{k}": v for k, v in (filters or {}).items()})
    return f"/t/{spec.name}" + (f"?{query}" if query else "")


def for_record(web: Web, spec: Table, row: dict[str, Any], depth: int = 0) -> list[Crumb]:
    """The trail down to a record, including the record itself."""
    here = Crumb(web.repo.label(spec.name, row), f"/t/{spec.name}/{row['id']}", "record")
    return [*above(web, spec, row, depth), here]


def above(web: Web, spec: Table, row: dict[str, Any], depth: int = 0) -> list[Crumb]:
    """The trail down to the list a record belongs to, without the record."""
    name = parent_field(spec)
    value = row.get(name) if name else None
    if name and value is not None and depth < DEPTH:
        parent = web.registry.spec(spec.field(name).ref or "")
        parent_row = web.repo.get(parent.name, int(value)) if web.access.can(parent.name, "R") else None
        if parent_row is not None:
            return [
                *for_record(web, parent, parent_row, depth + 1),
                Crumb(spec.title, list_url(spec, {name: value}), "table"),
            ]
    return [*app_crumbs(web, spec), Crumb(spec.title, list_url(spec), "table")]


def for_list(web: Web, spec: Table, filters: dict[str, str]) -> tuple[list[Crumb], str | None]:
    """The trail to a list, and the reference that pins it to a parent record (locked in the list)."""
    candidates = [parent_field(spec), *(k for k in filters if spec.has(k) and spec.field(k).type == "ref")]
    for name in candidates:
        value = filters.get(name or "")
        if not name or not value or not str(value).isdigit():
            continue
        parent = web.registry.spec(spec.field(name).ref or "")
        parent_row = web.repo.get(parent.name, int(value)) if web.access.can(parent.name, "R") else None
        if parent_row is not None:
            crumbs = [*for_record(web, parent, parent_row), Crumb(spec.title, list_url(spec, {name: value}), "table")]
            return crumbs, name
    return [*app_crumbs(web, spec), Crumb(spec.title, list_url(spec), "table")], None


def view(web: Web, table: str, title: str, url: str, row: dict[str, Any] | None = None) -> list[Crumb]:
    """A screen reached as an action of a table or of one of its records."""
    spec = web.registry.spec(table)
    path = for_record(web, spec, row) if row else for_list(web, spec, {})[0]
    return [*path, Crumb(title, url, "view")]


def app_home(web: Web, code: str) -> list[Crumb]:
    app = web.registry.apps[code]
    return [Crumb("Home", "/", "home"), Crumb(app.title, app.home or f"/{code}", "app")]
