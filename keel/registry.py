"""Turns the apps into one SQLAlchemy schema and answers questions about it."""

from __future__ import annotations

import sqlalchemy as sa

from keel.spec import IDENTIFIER, App, Field, Has, Table, Through

NAMING = {
    "pk": "pk_%(table_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
}


def column_type(f: Field) -> sa.types.TypeEngine:
    match f.type:
        case "text" | "email" | "choice":
            return sa.Unicode(f.length)
        case "longtext":
            return sa.UnicodeText()
        case "int" | "ref":
            return sa.Integer()
        case "decimal":
            return sa.Numeric(18, f.scale)
        case "bool":
            return sa.Boolean()
        case "date":
            return sa.Date()
        case "datetime":
            return sa.DateTime()
    raise ValueError(f"Unknown field type {f.type!r}")


def server_default(f: Field) -> sa.TextClause | None:
    if f.type == "bool":
        return sa.false() if not f.default else sa.true()  # type: ignore[return-value]
    if f.name == "version":
        return sa.text("1")
    return None


class Registry:
    def __init__(self, apps: list[App]) -> None:
        self.apps = {a.code: a for a in apps}
        self.specs: dict[str, Table] = {}
        for app in apps:
            for t in app.tables:
                if t.name in self.specs:
                    raise ValueError(f"Table {t.name} is declared twice")
                self.specs[t.name] = t
        self.metadata = sa.MetaData(naming_convention=NAMING)
        self.tables: dict[str, sa.Table] = {}
        for t in self.specs.values():
            self._validate(t)
            self.tables[t.name] = self._build(t)
        self.children: dict[str, list[tuple[str, str]]] = {name: [] for name in self.specs}
        for t in self.specs.values():
            for f in t.own_fields:
                if f.type == "ref" and f.ref:
                    self.children[f.ref].append((t.name, f.name))

    def _validate(self, t: Table) -> None:
        if not IDENTIFIER.match(t.name):
            raise ValueError(f"Table name {t.name!r} must be lowercase snake_case")
        for f in t.fields:
            if not IDENTIFIER.match(f.name):
                raise ValueError(f"Field name {t.name}.{f.name} must be lowercase snake_case")
            if f.type == "ref" and f.ref not in self.specs:
                raise ValueError(f"{t.name}.{f.name} points to unknown table {f.ref}")
            if f.unique and not f.required:
                raise ValueError(f"{t.name}.{f.name} is unique, so it must be required (engines disagree on NULLs)")
            if f.type == "choice" and not f.choices:
                raise ValueError(f"{t.name}.{f.name} is a choice without choices")
        for name in (*t.record_name, *(t.list_columns or ()), *(t.search or ())):
            if not t.has(name):
                raise ValueError(f"{t.name} refers to unknown field {name}")
        for rule in t.inherit:
            if isinstance(rule, Through) and (not t.has(rule.column) or t.field(rule.column).type != "ref"):
                raise ValueError(f"{t.name} inherits through {rule.column}, which is not a reference")
            if isinstance(rule, Has) and rule.table not in self.specs:
                raise ValueError(f"{t.name} inherits from unknown table {rule.table}")
        if t.parent and (not t.has(t.parent) or t.field(t.parent).type != "ref"):
            raise ValueError(f"{t.name} hangs from {t.parent}, which is not a reference")

    def _build(self, t: Table) -> sa.Table:
        columns: list[sa.schema.SchemaItem] = []
        for f in t.fields:
            args: list[sa.schema.SchemaItem] = []
            if f.type == "ref" and f.ref:
                args.append(sa.ForeignKey(f"{f.ref}.id"))
            columns.append(
                sa.Column(
                    f.name,
                    column_type(f),
                    *args,
                    primary_key=f.name == "id",
                    autoincrement=f.name == "id",
                    nullable=f.name != "id" and not f.required and f.name != "version" and f.type != "bool",
                    unique=f.unique or None,
                    server_default=server_default(f),
                    default=f.default if f.default is not None and f.type != "bool" and f.name != "version" else None,
                    index=f.type == "ref" or None,
                    comment=f.help or None,
                )
            )
        for group in t.unique_together:
            columns.append(sa.UniqueConstraint(*group))
        return sa.Table(t.name, self.metadata, *columns, comment=t.description or None)

    def spec(self, name: str) -> Table:
        return self.specs[name]

    def table(self, name: str) -> sa.Table:
        return self.tables[name]

    def app_of(self, table: str) -> App:
        return self.apps[self.specs[table].app]

    def app_tables(self, app: str) -> list[sa.Table]:
        names = {t.name for t in self.apps[app].tables}
        return [t for t in self.metadata.sorted_tables if t.name in names]
