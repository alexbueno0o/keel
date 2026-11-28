"""Universal reads and writes for any declared table, always on behalf of someone.

Every read is narrowed to the rows the person may see. Every write is validated, checked
against the person's scopes before and after (so nobody can move a record out of reach),
versioned against lost updates and written to the audit trail in the same transaction.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from keel.access import Principal, Rows
from keel.context import SaveContext
from keel.db import new_id, now
from keel.errors import Conflict, Forbidden, Invalid, NotFound, OutOfScope
from keel.filters import clause as column_filter
from keel.registry import Registry
from keel.spec import Field, Table

EMPTY = ("", None)


@dataclass
class Page:
    rows: list[dict[str, Any]]
    total: int
    number: int
    size: int

    @property
    def pages(self) -> int:
        return max(1, math.ceil(self.total / self.size))


def coerce(f: Field, raw: Any) -> Any:
    """A value as the database expects it, from a form string or a Python value."""
    if f.type == "bool":
        return raw in (True, 1, "1", "on", "true", "yes")
    if raw in EMPTY or (isinstance(raw, str) and not raw.strip()):
        return None
    if not isinstance(raw, str):
        return raw
    raw = raw.strip()
    try:
        match f.type:
            case "int" | "ref":
                return int(raw)
            case "decimal":
                return Decimal(raw.replace(",", "."))
            case "date":
                return date.fromisoformat(raw[:10])
            case "datetime":
                return datetime.fromisoformat(raw)
            case "email":
                if "@" not in raw or " " in raw or raw.startswith("@") or raw.endswith("@"):
                    raise ValueError
                return raw.lower()
    except (ValueError, InvalidOperation) as exc:
        raise ValueError(f"Not a valid {'number' if f.type in ('int', 'decimal', 'ref') else f.type}.") from exc
    return raw


def display(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return str(value)


def _jsonable(value: Any) -> Any:
    return value if value is None or isinstance(value, (int, float, str, bool)) else str(value)


class Repo:
    def __init__(self, conn: Connection, registry: Registry, principal: Principal) -> None:
        self.conn = conn
        self.registry = registry
        self.principal = principal
        self.rows = Rows(registry, principal)
        self.ip = ""

    # Reading

    def spec(self, table: str) -> Table:
        if table not in self.registry.specs:
            raise NotFound("This table does not exist.")
        return self.registry.spec(table)

    def allow(self, table: str, op: str) -> None:
        if not self.principal.can(table, op):
            raise Forbidden("You do not have access to this.")

    def select(self, table: str, op: str = "R", archived: bool | None = False) -> sa.Select:
        t = self.registry.table(table)
        query = sa.select(t)
        if archived is not None:
            query = query.where(t.c.archived == archived)
        clause = self.rows.filter(table, op)
        return query if clause is None else query.where(clause)

    def page(
        self,
        table: str,
        *,
        search: str = "",
        filters: dict[str, str] | None = None,
        columns: dict[str, str] | None = None,
        sort: str = "",
        number: int = 1,
        size: int = 50,
        archived: bool = False,
    ) -> Page:
        self.allow(table, "R")
        query = self.narrow(table, self.select(table, archived=archived), search, filters, columns)
        total = self.conn.execute(sa.select(sa.func.count()).select_from(query.subquery())).scalar_one()
        number = max(1, min(number, max(1, math.ceil(total / size))))
        query = query.order_by(*self.ordering(table, sort)).limit(size).offset((number - 1) * size)
        return Page([dict(r._mapping) for r in self.conn.execute(query)], total, number, size)

    def all(
        self,
        table: str,
        *,
        search: str = "",
        filters: dict[str, str] | None = None,
        columns: dict[str, str] | None = None,
        sort: str = "",
    ) -> list[dict]:
        self.allow(table, "E")
        query = self.narrow(table, self.select(table, "E"), search, filters, columns)
        query = query.order_by(*self.ordering(table, sort))
        return [dict(r._mapping) for r in self.conn.execute(query)]

    def narrow(
        self,
        table: str,
        query: sa.Select,
        search: str,
        filters: dict[str, str] | None,
        columns: dict[str, str] | None = None,
    ) -> sa.Select:
        """Search across the text fields, exact filters (f.name) and the filters typed in each column (c.name)."""
        spec, t = self.spec(table), self.registry.table(table)
        hidden = self.principal.hidden(table)
        search = search.strip()
        if search:
            pattern = "%" + search.lower().replace("%", r"\%").replace("_", r"\_") + "%"
            clauses: list[Any] = [sa.func.lower(t.c[f.name]).like(pattern, escape="\\") for f in spec.searchable]
            if search.isdigit():
                clauses.append(t.c.id == int(search))
            query = query.where(sa.or_(*clauses) if clauses else sa.false())
        for name, raw in (filters or {}).items():
            if spec.has(name) and raw not in EMPTY and name not in hidden:
                try:
                    query = query.where(t.c[name] == coerce(spec.field(name), raw))
                except ValueError:
                    query = query.where(sa.false())
        for name, raw in (columns or {}).items():
            if spec.has(name) and raw and raw.strip() and name not in hidden:
                try:
                    query = query.where(column_filter(spec, t, spec.field(name), raw, self.registry))
                except (ValueError, IndexError):
                    query = query.where(sa.false())
        return query

    def ordering(self, table: str, sort: str) -> list[Any]:
        spec, t = self.spec(table), self.registry.table(table)
        keys = [sort] if sort and spec.has(sort.lstrip("-")) else list(spec.order_by)
        order = [t.c[k.lstrip("-")].desc() if k.startswith("-") else t.c[k].asc() for k in keys]
        return [*order, t.c.id.desc()] if all(k.lstrip("-") != "id" for k in keys) else order

    def get(self, table: str, record_id: int, op: str = "R") -> dict[str, Any] | None:
        self.spec(table)
        t = self.registry.table(table)
        row = self.conn.execute(self.select(table, op, archived=None).where(t.c.id == record_id)).first()
        return dict(row._mapping) if row else None

    def require(self, table: str, record_id: int, op: str = "R") -> dict[str, Any]:
        self.allow(table, op)
        row = self.get(table, record_id, op)
        if row is None:
            raise NotFound("This record does not exist or is outside your access.")
        return row

    def count(self, table: str, filters: dict[str, Any]) -> int:
        if not self.principal.can(table, "R"):
            return 0
        query = self.narrow(table, self.select(table), "", {k: str(v) for k, v in filters.items()})
        return self.conn.execute(sa.select(sa.func.count()).select_from(query.subquery())).scalar_one()

    # Names of records

    def label(self, table: str, row: dict[str, Any], depth: int = 1) -> str:
        spec = self.spec(table)
        parts = []
        for name in spec.record_name:
            value = row.get(name)
            f = spec.field(name)
            if f.type == "ref" and f.ref and value is not None and depth > 0:
                parts.append(self.labels(f.ref, [value], depth - 1).get(value, f"#{value}"))
            else:
                parts.append(display(value))
        return " · ".join(p for p in parts if p) or f"#{row.get('id')}"

    def labels(self, table: str, ids: list[Any], depth: int = 1) -> dict[int, str]:
        """Names of records by id, without access checks: a name is shown wherever its id already is."""
        ids = sorted({int(i) for i in ids if i is not None and str(i).isdigit()})
        if not ids:
            return {}
        t = self.registry.table(table)
        out: dict[int, str] = {}
        for start in range(0, len(ids), 500):
            rows = self.conn.execute(sa.select(t).where(t.c.id.in_(ids[start : start + 500])))
            out.update({r.id: self.label(table, dict(r._mapping), depth) for r in rows})
        return out

    def references(self, table: str, rows: list[dict[str, Any]]) -> dict[str, dict[int, str]]:
        spec = self.spec(table)
        return {
            f.name: self.labels(f.ref, [r.get(f.name) for r in rows]) for f in spec.fields if f.type == "ref" and f.ref
        }

    def options(self, table: str, search: str = "", limit: int = 20) -> list[tuple[int, str]]:
        """Choices for a reference field: only records the person can see."""
        if not self.principal.can(table, "R"):
            return []
        query = self.narrow(table, self.select(table), search, None).order_by(*self.ordering(table, ""))
        rows = self.conn.execute(query.limit(limit)).all()
        return [(r.id, self.label(table, dict(r._mapping))) for r in rows]

    # Writing

    def writable(self, table: str, creating: bool) -> list[Field]:
        spec = self.spec(table)
        blocked = self.principal.readonly(table) | self.principal.hidden(table)
        if not creating:
            blocked |= self.principal.condition_fields(table)
        return [
            f
            for f in spec.fields
            if f.writable and f.name not in blocked and not (f.readonly_on_update and not creating)
        ]

    def create(self, table: str, data: dict[str, Any]) -> int:
        self.allow(table, "C")
        spec = self.spec(table)
        if not spec.creatable:
            raise Forbidden("Records of this table are created by the system.")
        values = self._prepare(spec, data, None)
        moment, t = now(), self.registry.table(table)
        values.update(created_at=moment, created_by=self.principal.user_id, version=1, archived=False)
        record_id = new_id(self.conn.execute(t.insert().values(values)))
        self._in_scope(table, record_id, "C")
        shown = {k: [None, v] for k, v in values.items() if v not in EMPTY and not spec.field(k).system}
        self.audit("create", table, record_id, shown)
        self._after(spec, values, None, record_id)
        return record_id

    def update(self, table: str, record_id: int, data: dict[str, Any], version: int | None = None) -> int:
        spec = self.spec(table)
        if not spec.editable:
            raise Forbidden("Records of this table cannot be changed.")
        old = self.require(table, record_id, "U")
        values = self._prepare(spec, data, old)
        changes = {k: [old.get(k), v] for k, v in values.items() if old.get(k) != v}
        if not changes:
            return int(old["version"])
        new_version = self._write(table, record_id, values, old if version is None else {**old, "version": version})
        self._in_scope(table, record_id, "U")
        self.audit("update", table, record_id, changes)
        self._after(spec, values, old, record_id)
        return new_version

    def archive(self, table: str, record_id: int, version: int | None = None, restore: bool = False) -> int:
        old = self.require(table, record_id, "D")
        if bool(old["archived"]) == (not restore):
            return int(old["version"])
        new_version = self._write(
            table, record_id, {"archived": not restore}, old if version is None else {**old, "version": version}
        )
        self.audit("restore" if restore else "archive", table, record_id, None)
        return new_version

    def _write(self, table: str, record_id: int, values: dict[str, Any], old: dict[str, Any]) -> int:
        t = self.registry.table(table)
        result = self.conn.execute(
            t.update()
            .where(t.c.id == record_id, t.c.version == old["version"])
            .values(**values, updated_at=now(), updated_by=self.principal.user_id, version=t.c.version + 1)
        )
        if result.rowcount != 1:
            current = self.conn.execute(sa.select(t.c.updated_by, t.c.updated_at).where(t.c.id == record_id)).first()
            who = self.labels("iam_users", [current.updated_by]).get(current.updated_by) if current else None
            raise Conflict(who, current.updated_at if current else None)
        return int(old["version"]) + 1

    def _in_scope(self, table: str, record_id: int, op: str) -> None:
        clause = self.rows.filter(table, op)
        if clause is None:
            return
        t = self.registry.table(table)
        if self.conn.execute(sa.select(t.c.id).where(t.c.id == record_id, clause)).first() is None:
            raise OutOfScope()

    def _prepare(self, spec: Table, data: dict[str, Any], old: dict[str, Any] | None) -> dict[str, Any]:
        creating = old is None
        errors: dict[str, str] = {}
        values: dict[str, Any] = {}
        for f in self.writable(spec.name, creating):
            if f.name in data:
                try:
                    values[f.name] = coerce(f, data[f.name])
                except ValueError as exc:
                    errors[f.name] = str(exc)
        for f in spec.fields:
            if f.fill == "user" and creating:
                values[f.name] = self.principal.user_id
            elif f.fill == "now" and (creating or f.name in values):
                values[f.name] = now()
            elif creating and f.name not in values and f.default is not None and not f.system:
                values[f.name] = f.default
        for f in spec.own_fields:
            if f.name in errors:
                continue
            value = values[f.name] if f.name in values else (old or {}).get(f.name)
            if problem := self._check(spec, f, value, f.name in values, old):
                errors[f.name] = problem
        for group in spec.unique_together:
            if any(n in values for n in group) and not errors.keys() & set(group):
                current = {n: values.get(n, (old or {}).get(n)) for n in group}
                if None not in current.values() and self._taken(spec, current, old):
                    errors[group[-1]] = "This combination already exists."
        if errors:
            raise Invalid(errors)
        if spec.before_save:
            spec.before_save(SaveContext(self, spec, values, old))
        return values

    def _check(self, spec: Table, f: Field, value: Any, changed: bool, old: dict[str, Any] | None) -> str | None:
        if value is None:
            return "Required." if f.required and (changed or old is None) else None
        if not changed:
            return None
        if f.type in ("text", "email", "choice") and len(str(value)) > f.length:
            return f"At most {f.length} characters."
        if f.type == "choice" and value not in f.choices:
            return "Choose one of the options."
        if f.minimum is not None and value < f.minimum:
            return f"At least {f.minimum:g}."
        if f.maximum is not None and value > f.maximum:
            return f"At most {f.maximum:g}."
        if f.type == "ref" and f.ref:
            target = self.registry.table(f.ref)
            clause = self.rows.filter(f.ref, "R")
            query = sa.select(target.c.id).where(target.c.id == value)
            if f.ref != "iam_users" and clause is not None:
                query = query.where(clause)
            if self.conn.execute(query).first() is None:
                return "This record does not exist or is outside your access."
        if f.unique and self._taken(spec, {f.name: value}, old):
            return "Already in use."
        return None

    def _taken(self, spec: Table, values: dict[str, Any], old: dict[str, Any] | None) -> bool:
        t = self.registry.table(spec.name)
        query = sa.select(t.c.id).where(*(t.c[k] == v for k, v in values.items()))
        if old is not None:
            query = query.where(t.c.id != old["id"])
        return self.conn.execute(query.limit(1)).first() is not None

    def _after(self, spec: Table, values: dict[str, Any], old: dict[str, Any] | None, record_id: int) -> None:
        if spec.after_save:
            spec.after_save(SaveContext(self, spec, {**values, "id": record_id}, old))

    # Audit trail

    def audit(self, event: str, table: str | None, record_id: int | None, changes: dict[str, Any] | None) -> None:
        hidden = {f.name for f in self.spec(table).fields if f.hidden} if table else set()
        body = {k: [_jsonable(a) for a in v] for k, v in (changes or {}).items() if k not in hidden}
        self.conn.execute(
            self.registry.table("aud_events")
            .insert()
            .values(
                event=event,
                table_name=table,
                record_id=record_id,
                changes=json.dumps(body, ensure_ascii=False) if body else None,
                ip=self.ip[:45] or None,
                created_at=now(),
                created_by=self.principal.user_id or None,
                version=1,
                archived=False,
            )
        )

    def history(self, table: str, record_id: int, limit: int = 100) -> list[dict[str, Any]]:
        a = self.registry.table("aud_events")
        rows = self.conn.execute(
            sa.select(a).where(a.c.table_name == table, a.c.record_id == record_id).order_by(a.c.id.desc()).limit(limit)
        ).all()
        users = self.labels("iam_users", [r.created_by for r in rows])
        hidden = self.principal.hidden(table)
        spec = self.spec(table)
        parsed = [
            {k: v for k, v in json.loads(r.changes or "{}").items() if k not in hidden and spec.has(k)} for r in rows
        ]
        names: dict[str, dict[int, str]] = {}
        for f in spec.fields:
            if f.type == "ref" and f.ref:
                ids = [v for changes in parsed for v in changes.get(f.name, []) if isinstance(v, int)]
                names[f.name] = self.labels(f.ref, ids)
        out = []
        for r, changes in zip(rows, parsed, strict=True):
            named = {k: [names[k].get(v, v) if k in names else v for v in pair] for k, pair in changes.items()}
            out.append(
                {"event": r.event, "at": r.created_at, "by": users.get(r.created_by, "System"), "changes": named}
            )
        return out
