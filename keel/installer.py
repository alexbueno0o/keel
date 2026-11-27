"""Installs, repairs, checks and removes apps on any engine.

Repairs are additive: missing tables and columns are created, nothing is dropped or rewritten.
Roles and menus an app ships with are created once; after that they belong to the administrators.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import mssql, mysql, oracle, postgresql, sqlite
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.schema import CreateColumn, CreateIndex, CreateTable

from keel.db import new_id, now
from keel.registry import Registry
from keel.security import hash_password
from keel.spec import Scope

DIALECTS = {
    "sqlite": sqlite.dialect,
    "postgresql": postgresql.dialect,
    "mssql": mssql.dialect,
    "mysql": mysql.dialect,
    "oracle": oracle.dialect,
}


@dataclass
class Step:
    kind: str
    table: str
    detail: str
    sql: str = ""


@dataclass
class Report:
    steps: list[Step] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    password: str | None = None


def ddl(registry: Registry, dialect_name: str) -> str:
    """The whole schema as SQL for one engine, for a DBA to review or run by hand."""
    dialect = DIALECTS[dialect_name]()
    statements = []
    for table in registry.metadata.sorted_tables:
        statements.append(str(CreateTable(table).compile(dialect=dialect)).strip())
        statements += [
            str(CreateIndex(ix).compile(dialect=dialect)).strip()
            for ix in sorted(table.indexes, key=lambda i: i.name or "")
        ]
    return ";\n\n".join(statements) + ";\n"


class Installer:
    def __init__(self, engine: Engine, registry: Registry) -> None:
        self.engine = engine
        self.registry = registry

    def plan(self, bind: Connection | Engine | None = None) -> list[Step]:
        inspector = sa.inspect(bind if bind is not None else self.engine)
        existing = set(inspector.get_table_names())
        dialect = self.engine.dialect
        steps: list[Step] = []
        for table in self.registry.metadata.sorted_tables:
            if table.name not in existing:
                steps.append(
                    Step(
                        "create",
                        table.name,
                        f"Create table {table.name}",
                        str(CreateTable(table).compile(dialect=dialect)),
                    )
                )
                continue
            present = {c["name"].lower() for c in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name.lower() in present:
                    continue
                added = column._copy()
                added.nullable = column.nullable or column.server_default is not None
                if column.foreign_keys:
                    added.foreign_keys = set()
                    added.constraints = set()
                definition = str(CreateColumn(added).compile(dialect=dialect))
                quoted = dialect.identifier_preparer.format_table(table)
                steps.append(
                    Step(
                        "add",
                        table.name,
                        f"Add column {table.name}.{column.name}",
                        f"ALTER TABLE {quoted} ADD {definition}",
                    )
                )
            declared = {c.name.lower() for c in table.columns}
            for name in sorted(present - declared):
                steps.append(Step("warning", table.name, f"Column {table.name}.{name} is not declared: left as it is"))
        return steps

    def apply(
        self,
        admin_email: str | None = None,
        admin_password: str | None = None,
        demo: bool = False,
        conn: Connection | None = None,
    ) -> Report:
        if conn is None:
            with self.engine.begin() as own:
                return self.apply(admin_email, admin_password, demo, own)
        report = Report(self.plan(conn))
        for step in report.steps:
            if step.kind == "create":
                table = self.registry.table(step.table)
                conn.execute(CreateTable(table))
                for index in table.indexes:
                    index.create(conn, checkfirst=True)
            elif step.kind == "add":
                conn.exec_driver_sql(step.sql)
        self.sync_catalog(conn)
        report.notes += self.seed(conn)
        if admin_email:
            report.password = self.ensure_superuser(conn, admin_email, admin_password, report.notes)
        if demo:
            for app in self.registry.apps.values():
                if app.demo and not self._has_rows(conn, app.code):
                    app.demo(conn, self.registry)
                    report.notes.append(f"Demo data loaded for {app.title}")
        return report

    def _has_rows(self, conn: Connection, app: str) -> bool:
        tables = self.registry.app_tables(app)
        return any(conn.execute(sa.select(t.c.id).limit(1)).first() for t in tables if t.name != "iam_users")

    def sync_catalog(self, conn: Connection) -> None:
        t = self.registry.tables
        moment = now()
        for app in self.registry.apps.values():
            app_id = self._upsert(
                conn, t["sys_apps"], {"code": app.code}, {"name": app.title, "description": app.description}, moment
            )
            names = []
            for spec in app.tables:
                names.append(spec.name)
                table_id = self._upsert(
                    conn,
                    t["sys_tables"],
                    {"name": spec.name},
                    {"app_id": app_id, "title": spec.title, "description": spec.description},
                    moment,
                )
                for f in spec.fields:
                    if not f.hidden:
                        self._upsert(
                            conn,
                            t["sys_fields"],
                            {"table_id": table_id, "name": f.name},
                            {"title": f.label, "type": f.type, "help": f.help or None},
                            moment,
                        )
                for a in spec.actions:
                    self._upsert(
                        conn,
                        t["sys_actions"],
                        {"table_id": table_id, "code": a.code},
                        {"title": a.title, "help": a.help or None},
                        moment,
                    )
            stale = (
                t["sys_tables"].update().where(t["sys_tables"].c.app_id == app_id, t["sys_tables"].c.name.not_in(names))
            )
            conn.execute(stale.values(archived=True))

    def _upsert(
        self, conn: Connection, table: sa.Table, key: dict[str, Any], values: dict[str, Any], moment: Any
    ) -> int:
        found = conn.execute(sa.select(table).where(*(table.c[k] == v for k, v in key.items()))).first()
        if found is None:
            return new_id(conn.execute(table.insert().values(**key, **values, created_at=moment)))
        if any(getattr(found, k) != v for k, v in values.items()) or found.archived:
            conn.execute(
                table.update().where(table.c.id == found.id).values(**values, archived=False, updated_at=moment)
            )
        return int(found.id)

    def ids(self, conn: Connection, table: str, column: str) -> dict[str, int]:
        t = self.registry.table(table)
        return {getattr(r, column): r.id for r in conn.execute(sa.select(t.c.id, t.c[column]))}

    def seed(self, conn: Connection) -> list[str]:
        t, notes, moment = self.registry.tables, [], now()
        apps = self.ids(conn, "sys_apps", "code")
        tables = self.ids(conn, "sys_tables", "name")
        roles = self.ids(conn, "iam_roles", "name")
        fields = {
            (r.table, r.name): r.id
            for r in conn.execute(
                sa.select(t["sys_fields"].c.id, t["sys_fields"].c.name, t["sys_tables"].c.name.label("table")).join(
                    t["sys_tables"]
                )
            )
        }
        for app in self.registry.apps.values():
            for role in app.roles:
                if role.name in roles:
                    continue
                role_id = new_id(
                    conn.execute(
                        t["iam_roles"]
                        .insert()
                        .values(name=role.name, app_id=apps[app.code], description=role.description, created_at=moment)
                    )
                )
                for table, ops in role.grants.items():
                    conn.execute(
                        t["iam_permissions"]
                        .insert()
                        .values(
                            role_id=role_id,
                            table_id=tables[table],
                            operations=ops,
                            readonly_fields=role.readonly.get(table),
                            hidden_fields=role.hidden.get(table),
                            created_at=moment,
                        )
                    )
                for scope in role.scopes or (Scope("Everything"),):
                    scope_id = new_id(
                        conn.execute(
                            t["iam_scopes"].insert().values(role_id=role_id, name=scope.name, created_at=moment)
                        )
                    )
                    for target, operator, value in scope.conditions:
                        table, column = target.split(".")
                        conn.execute(
                            t["iam_conditions"]
                            .insert()
                            .values(
                                scope_id=scope_id,
                                field_id=fields[(table, column)],
                                operator=operator,
                                value=value,
                                created_at=moment,
                            )
                        )
                notes.append(f"Role created: {role.name}")
            menus = t["sys_menus"]
            if conn.execute(sa.select(menus.c.id).where(menus.c.app_id == apps[app.code]).limit(1)).first():
                continue
            for position, menu in enumerate(app.menus):
                menu_id = new_id(
                    conn.execute(
                        menus.insert().values(
                            app_id=apps[app.code], name=menu.title, position=position, created_at=moment
                        )
                    )
                )
                for index, item in enumerate(menu.items):
                    title, target = item if isinstance(item, tuple) else (self.registry.spec(item).title, item)
                    conn.execute(
                        t["sys_menu_items"]
                        .insert()
                        .values(menu_id=menu_id, name=title, target=target, position=index, created_at=moment)
                    )
            if app.menus:
                notes.append(f"Menus created for {app.title}")
        return notes

    def ensure_superuser(self, conn: Connection, address: str, password: str | None, notes: list[str]) -> str | None:
        users = self.registry.table("iam_users")
        if conn.execute(
            sa.select(users.c.id).where(users.c.is_superuser == sa.true(), users.c.status == "active")
        ).first():
            return None
        generated = None if password else secrets.token_urlsafe(12)
        conn.execute(
            users.insert().values(
                email=address.lower(),
                name=address.split("@")[0].replace(".", " ").title(),
                password_hash=hash_password(password or generated or ""),
                status="active",
                is_superuser=True,
                must_change_password=generated is not None,
                created_at=now(),
            )
        )
        notes.append(f"Superuser created: {address}")
        return generated

    def check(self, conn: Connection | None = None) -> list[Step]:
        if conn is None:
            with self.engine.connect() as own:
                return self.check(own)
        steps = self.plan(conn)
        if any(s.kind == "create" for s in steps):
            return steps
        t = self.registry.tables
        registered = self.ids(conn, "sys_tables", "name")
        for name in self.registry.specs:
            if name not in registered:
                steps.append(Step("catalog", name, f"Table {name} is not in the catalog yet"))
        users = t["iam_users"]
        if not conn.execute(
            sa.select(users.c.id).where(users.c.is_superuser == sa.true(), users.c.status == "active")
        ).first():
            steps.append(Step("warning", "iam_users", "There is no active superuser"))
        return steps

    def uninstall(self, code: str) -> list[str]:
        if code == "core":
            raise ValueError("The core app holds users and roles. It cannot be uninstalled.")
        app = self.registry.apps[code]
        t, notes = self.registry.tables, []
        with self.engine.begin() as conn:
            app_id = self.ids(conn, "sys_apps", "code").get(code)
            if app_id is not None:
                table_ids = sa.select(t["sys_tables"].c.id).where(t["sys_tables"].c.app_id == app_id)
                field_ids = sa.select(t["sys_fields"].c.id).where(t["sys_fields"].c.table_id.in_(table_ids))
                role_ids = sa.select(t["iam_roles"].c.id).where(t["iam_roles"].c.app_id == app_id)
                scope_ids = sa.select(t["iam_scopes"].c.id).where(t["iam_scopes"].c.role_id.in_(role_ids))
                menu_ids = sa.select(t["sys_menus"].c.id).where(t["sys_menus"].c.app_id == app_id)
                for table, clause in (
                    ("iam_conditions", t["iam_conditions"].c.field_id.in_(field_ids)),
                    ("iam_conditions", t["iam_conditions"].c.scope_id.in_(scope_ids)),
                    ("iam_assignments", t["iam_assignments"].c.scope_id.in_(scope_ids)),
                    ("iam_requests", t["iam_requests"].c.role_id.in_(role_ids)),
                    ("iam_requests", t["iam_requests"].c.scope_id.in_(scope_ids)),
                    ("iam_scopes", t["iam_scopes"].c.id.in_(scope_ids)),
                    ("iam_permissions", t["iam_permissions"].c.table_id.in_(table_ids)),
                    ("iam_permissions", t["iam_permissions"].c.role_id.in_(role_ids)),
                    ("iam_roles", t["iam_roles"].c.app_id == app_id),
                    ("sys_menu_items", t["sys_menu_items"].c.menu_id.in_(menu_ids)),
                    ("sys_menus", t["sys_menus"].c.app_id == app_id),
                    ("sys_actions", t["sys_actions"].c.table_id.in_(table_ids)),
                    ("sys_fields", t["sys_fields"].c.id.in_(field_ids)),
                    ("sys_tables", t["sys_tables"].c.app_id == app_id),
                    ("sys_apps", t["sys_apps"].c.id == app_id),
                ):
                    conn.execute(t[table].delete().where(clause))
            existing = set(sa.inspect(conn).get_table_names())
            for dropped in reversed(self.registry.app_tables(code)):
                if dropped.name in existing:
                    dropped.drop(conn)
                    notes.append(f"Dropped {dropped.name}")
        notes.append(f"{app.title} uninstalled")
        return notes
