"""Who can do what, and on which rows.

A person holds scopes. Each scope belongs to a role, which grants operations per table, and adds
row conditions. A table that has no conditions of its own inherits them from its relatives
(`Through` a parent, or `Has` a child). Conditions of one scope combine with AND, scopes with OR,
and each scope is evaluated on its own, so two narrow scopes never add up to a wider one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection
from sqlalchemy.sql.elements import ColumnElement

from keel.db import now
from keel.registry import Registry
from keel.spec import Field, Has, Through

ME = "{me}"


@dataclass(frozen=True)
class Permission:
    operations: frozenset[str]
    actions: frozenset[str] = frozenset()
    hidden: frozenset[str] = frozenset()
    readonly: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Condition:
    table: str
    field: str
    operator: str
    value: str | None


@dataclass(frozen=True)
class Grant:
    scope_id: int
    scope: str
    role: str
    permissions: dict[str, Permission]
    conditions: tuple[Condition, ...] = ()


@dataclass
class Principal:
    user_id: int
    name: str = ""
    email: str = ""
    superuser: bool = False
    grants: tuple[Grant, ...] = ()
    _cache: dict[Any, Any] = field(default_factory=dict, repr=False)

    def _granting(self, table: str, op: str) -> list[tuple[Grant, Permission]]:
        found = ((g, g.permissions.get(table)) for g in self.grants)
        return [(g, p) for g, p in found if p and op in p.operations]

    def operations(self, table: str) -> set[str]:
        if self.superuser:
            return set("CRUDEA")
        return {op for g in self.grants for op in (g.permissions.get(table) or Permission(frozenset())).operations}

    def can(self, table: str, op: str) -> bool:
        return self.superuser or bool(self._granting(table, op))

    def can_action(self, table: str, code: str) -> bool:
        return self.superuser or any(not p.actions or code in p.actions for _, p in self._granting(table, "A"))

    def hidden(self, table: str) -> set[str]:
        """Hidden only when every scope that lets the person read the table hides it."""
        perms = [p for _, p in self._granting(table, "R")]
        return set() if self.superuser or not perms else set.intersection(*(set(p.hidden) for p in perms))

    def readonly(self, table: str) -> set[str]:
        perms = [p for _, p in self._granting(table, "U")]
        return set() if self.superuser or not perms else set.intersection(*(set(p.readonly) for p in perms))

    def condition_fields(self, table: str) -> set[str]:
        return {c.field for g, _ in self._granting(table, "U") for c in g.conditions if c.table == table}


def load_principal(conn: Connection, registry: Registry, user: Any) -> Principal:
    t = registry.tables
    a, s, r = t["iam_assignments"], t["iam_scopes"], t["iam_roles"]
    moment = now()
    rows = conn.execute(
        sa.select(s.c.id, s.c.name, r.c.id.label("role_id"), r.c.name.label("role"))
        .select_from(a.join(s, a.c.scope_id == s.c.id).join(r, s.c.role_id == r.c.id))
        .where(
            a.c.user_id == user.id,
            sa.not_(a.c.archived),
            sa.not_(s.c.archived),
            sa.not_(r.c.archived),
            sa.or_(a.c.valid_from.is_(None), a.c.valid_from <= moment),
            sa.or_(a.c.valid_to.is_(None), a.c.valid_to >= moment),
        )
    ).all()
    role_ids = {row.role_id for row in rows}
    scope_ids = {row.id for row in rows}
    permissions: dict[int, dict[str, Permission]] = {rid: {} for rid in role_ids}
    if role_ids:
        p, st = t["iam_permissions"], t["sys_tables"]
        for row in conn.execute(
            sa.select(p, st.c.name.label("table"))
            .join(st, p.c.table_id == st.c.id)
            .where(p.c.role_id.in_(role_ids), sa.not_(p.c.archived))
        ):
            permissions[row.role_id][row.table] = Permission(
                frozenset(row.operations.upper()),
                _names(row.actions),
                _names(row.hidden_fields),
                _names(row.readonly_fields),
            )
    conditions: dict[int, list[Condition]] = {sid: [] for sid in scope_ids}
    if scope_ids:
        c, sf, st = t["iam_conditions"], t["sys_fields"], t["sys_tables"]
        for row in conn.execute(
            sa.select(c.c.scope_id, c.c.operator, c.c.value, sf.c.name.label("field"), st.c.name.label("table"))
            .join(sf, c.c.field_id == sf.c.id)
            .join(st, sf.c.table_id == st.c.id)
            .where(c.c.scope_id.in_(scope_ids), sa.not_(c.c.archived))
        ):
            if row.table in registry.specs and registry.spec(row.table).has(row.field):
                conditions[row.scope_id].append(Condition(row.table, row.field, row.operator, row.value))
    grants = tuple(
        Grant(row.id, row.name, row.role, permissions[row.role_id], tuple(conditions[row.id])) for row in rows
    )
    return Principal(user.id, user.name, user.email, bool(user.is_superuser), grants)


def _names(raw: str | None) -> frozenset[str]:
    return frozenset(part.strip() for part in (raw or "").split(",") if part.strip())


def parse_value(f: Field, raw: str, principal: Principal | None = None) -> Any:
    raw = raw.strip()
    if raw == ME:
        return principal.user_id if principal else 0
    match f.type:
        case "int" | "ref":
            return int(raw)
        case "decimal":
            return Decimal(raw)
        case "bool":
            return raw.lower() in ("1", "true", "yes")
        case "date" | "datetime":
            return date.fromisoformat(raw[:10])
    return raw


def condition_clause(column: sa.Column, f: Field, op: str, value: str | None, principal: Principal) -> ColumnElement:
    if op == "is empty":
        return column.is_(None)
    if op == "is not empty":
        return column.is_not(None)
    raw = value or ""
    if op in ("in", "not in"):
        values = [parse_value(f, part, principal) for part in raw.split(",") if part.strip()]
        return column.in_(values) if op == "in" else sa.or_(column.is_(None), column.not_in(values))
    if op in ("contains", "starts with"):
        pattern = raw.lower().replace("%", r"\%").replace("_", r"\_")
        pattern = f"%{pattern}%" if op == "contains" else f"{pattern}%"
        return sa.func.lower(column).like(pattern, escape="\\")
    v = parse_value(f, raw, principal)
    return {
        "=": lambda: column == v,
        "!=": lambda: sa.or_(column.is_(None), column != v),
        "<": lambda: column < v,
        "<=": lambda: column <= v,
        ">": lambda: column > v,
        ">=": lambda: column >= v,
    }[op]()


class Rows:
    """Builds the row filter of one person on one table, for any operation."""

    def __init__(self, registry: Registry, principal: Principal) -> None:
        self.registry = registry
        self.principal = principal

    def filter(self, table: str, op: str = "R") -> ColumnElement | None:
        """None means every row. A false clause means none."""
        if self.principal.superuser:
            return None
        clauses = []
        for grant, _ in self.principal._granting(table, op):
            clause = self.visible(grant, table, frozenset())
            if clause is None:
                return None
            clauses.append(clause)
        return sa.or_(*clauses) if clauses else sa.false()

    def visible(self, grant: Grant, table: str, seen: frozenset[str]) -> ColumnElement | None:
        spec, t = self.registry.spec(table), self.registry.table(table)
        seen = seen | {table}
        parts: list[ColumnElement] = [
            condition_clause(t.c[c.field], spec.field(c.field), c.operator, c.value, self.principal)
            for c in grant.conditions
            if c.table == table
        ]
        for rule in spec.inherit:
            if isinstance(rule, Through):
                parent = spec.field(rule.column).ref or ""
                if parent in seen:
                    continue
                above = self.visible(grant, parent, seen)
                if above is not None:
                    pt = self.registry.table(parent)
                    inside = t.c[rule.column].in_(sa.select(pt.c.id).where(above))
                    parts.append(
                        inside if spec.field(rule.column).required else sa.or_(t.c[rule.column].is_(None), inside)
                    )
            elif isinstance(rule, Has) and rule.table not in seen:
                below = self.visible(grant, rule.table, seen)
                if below is not None:
                    ct = self.registry.table(rule.table)
                    parts.append(sa.exists().where(ct.c[rule.column] == t.c.id, sa.not_(ct.c.archived), below))
        return sa.and_(*parts) if parts else None


def describe(registry: Registry, principal: Principal, table: str) -> list[dict[str, Any]]:
    """The access of one person to one table, scope by scope, in words."""
    rows = Rows(registry, principal)
    out = []
    for grant in principal.grants:
        perm = grant.permissions.get(table)
        own = [c for c in grant.conditions if c.table == table]
        clause = rows.visible(grant, table, frozenset())
        out.append(
            {
                "role": grant.role,
                "scope": grant.scope,
                "operations": "".join(op for op in "CRUDEA" if perm and op in perm.operations),
                "actions": sorted(perm.actions) if perm else [],
                "hidden": sorted(perm.hidden) if perm else [],
                "readonly": sorted(perm.readonly) if perm else [],
                "own": [
                    f"{registry.spec(table).field(c.field).label} {c.operator} {c.value or ''}".strip() for c in own
                ],
                "inherited": clause is not None and len(own) == 0,
                "all_rows": clause is None,
            }
        )
    return out
