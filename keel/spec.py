"""The vocabulary an app uses to describe itself: fields, tables, actions, roles and menus.

An app is data. The kernel reads these declarations to build the schema on any engine,
register the catalog, render the screens and enforce permissions.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from fastapi import APIRouter

    from keel.context import ActionContext, SaveContext

FieldType = Literal["text", "longtext", "int", "decimal", "bool", "date", "datetime", "choice", "ref", "email"]
Operation = Literal["C", "R", "U", "D", "E", "A"]
OPERATIONS: dict[str, str] = {
    "C": "Create",
    "R": "Read",
    "U": "Update",
    "D": "Delete",
    "E": "Export",
    "A": "Actions",
}
IDENTIFIER = re.compile(r"^[a-z][a-z0-9_]{0,47}$")


@dataclass(frozen=True)
class Field:
    name: str
    type: FieldType = "text"
    title: str = ""
    required: bool = False
    unique: bool = False
    length: int = 255
    ref: str | None = None
    choices: tuple[str, ...] = ()
    default: Any = None
    help: str = ""
    readonly: bool = False
    readonly_on_update: bool = False
    fill: Literal["user", "now"] | None = None
    hidden: bool = False
    minimum: float | None = None
    maximum: float | None = None
    scale: int = 2
    group: str = ""
    system: bool = False

    @property
    def label(self) -> str:
        return self.title or humanize(self.name)

    @property
    def writable(self) -> bool:
        return not (self.readonly or self.system or self.fill or self.hidden)


def humanize(name: str) -> str:
    words = name.removesuffix("_id").replace("_", " ")
    return words[:1].upper() + words[1:]


def text(name: str, **kw: Any) -> Field:
    return Field(name, "text", **kw)


def longtext(name: str, **kw: Any) -> Field:
    return Field(name, "longtext", **kw)


def integer(name: str, **kw: Any) -> Field:
    return Field(name, "int", **kw)


def decimal(name: str, **kw: Any) -> Field:
    return Field(name, "decimal", **kw)


def boolean(name: str, **kw: Any) -> Field:
    return Field(name, "bool", default=kw.pop("default", False), **kw)


def date(name: str, **kw: Any) -> Field:
    return Field(name, "date", **kw)


def datetime(name: str, **kw: Any) -> Field:
    return Field(name, "datetime", **kw)


def email(name: str, **kw: Any) -> Field:
    return Field(name, "email", **kw)


def choice(name: str, choices: tuple[str, ...] | list[str], **kw: Any) -> Field:
    return Field(name, "choice", choices=tuple(choices), length=40, **kw)


def ref(name: str, table: str, **kw: Any) -> Field:
    return Field(name, "ref", ref=table, **kw)


STANDARD_FIELDS: tuple[Field, ...] = (
    Field("id", "int", title="ID", system=True),
    Field("created_at", "datetime", title="Created", system=True),
    Field("created_by", "ref", ref="iam_users", title="Created by", system=True),
    Field("updated_at", "datetime", title="Updated", system=True),
    Field("updated_by", "ref", ref="iam_users", title="Updated by", system=True),
    Field("version", "int", system=True, default=1),
    Field("archived", "bool", system=True, default=False),
)


@dataclass(frozen=True)
class Through:
    """Rows are visible when the parent they point to (through this foreign key) is visible."""

    column: str


@dataclass(frozen=True)
class Has:
    """Rows are visible when at least one child row in `table` (pointing back through `column`) is visible."""

    table: str
    column: str


Inherit = Through | Has


@dataclass(frozen=True)
class Action:
    """Something a person can do with a table or a record beyond editing it.

    A job has `run`; a screen has `view` (an URL relative to the app, with {id}).
    """

    code: str
    title: str
    on: Literal["table", "record"] = "record"
    run: Callable[[ActionContext], str | None] | None = None
    view: str | None = None
    help: str = ""
    confirm: str = ""
    inputs: tuple[Field, ...] = ()
    checks: tuple[Callable[[ActionContext], str | None], ...] = ()
    operation: Operation = "A"
    danger: bool = False
    after: Literal["record", "list"] = "record"
    upload: str = ""


@dataclass
class Table:
    name: str
    title: str
    fields: list[Field]
    description: str = ""
    record_name: tuple[str, ...] = ("name",)
    list_columns: tuple[str, ...] | None = None
    search: tuple[str, ...] | None = None
    order_by: tuple[str, ...] = ("-id",)
    unique_together: tuple[tuple[str, ...], ...] = ()
    inherit: tuple[Inherit, ...] = ()
    actions: tuple[Action, ...] = ()
    before_save: Callable[[SaveContext], None] | None = None
    after_save: Callable[[SaveContext], None] | None = None
    creatable: bool = True
    editable: bool = True
    hidden_children: tuple[str, ...] = ()
    new_view: str | None = None
    parent: str | None = None
    app: str = ""
    _by_name: dict[str, Field] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        own = {f.name for f in self.fields}
        self.fields = (
            [f for f in STANDARD_FIELDS if f.name not in own][:1]
            + self.fields
            + [f for f in STANDARD_FIELDS[1:] if f.name not in own]
        )
        self._by_name = {f.name: f for f in self.fields}

    def field(self, name: str) -> Field:
        return self._by_name[name]

    def has(self, name: str) -> bool:
        return name in self._by_name

    @property
    def own_fields(self) -> list[Field]:
        return [f for f in self.fields if not f.system]

    @property
    def columns(self) -> list[Field]:
        names = self.list_columns or tuple(f.name for f in self.own_fields if f.type != "longtext" and not f.hidden)[:8]
        return [self.field("id"), *(self.field(n) for n in names if n != "id")]

    @property
    def searchable(self) -> list[Field]:
        names = self.search or tuple(f.name for f in self.own_fields if f.type in ("text", "email") and not f.hidden)
        return [self.field(n) for n in names]

    def action(self, code: str) -> Action | None:
        return next((a for a in self.actions if a.code == code), None)


@dataclass(frozen=True)
class Role:
    """A role an app ships with. The installer creates it once; afterwards it belongs to the administrators."""

    name: str
    grants: dict[str, str]
    description: str = ""
    scopes: tuple[Scope, ...] = ()
    readonly: dict[str, str] = field(default_factory=dict)
    hidden: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Scope:
    name: str
    conditions: tuple[tuple[str, str, str], ...] = ()


@dataclass(frozen=True)
class Menu:
    """A sidebar section: table names, or (title, path) pairs for screens."""

    title: str
    items: tuple[str | tuple[str, str], ...]


@dataclass
class App:
    code: str
    title: str
    tables: list[Table]
    description: str = ""
    roles: tuple[Role, ...] = ()
    menus: tuple[Menu, ...] = ()
    router: APIRouter | None = None
    templates: str | None = None
    static: str | None = None
    demo: Callable[..., None] | None = None
    home: str | None = None
    accent: str = ""
    logo: str = ""
    stylesheet: str = ""
    screens: dict[str, tuple[str, str]] = field(default_factory=dict)
    accounts: tuple[tuple[str, str, str], ...] = ()

    def __post_init__(self) -> None:
        for table in self.tables:
            table.app = self.code
