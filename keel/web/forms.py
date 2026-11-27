"""From a record to the widgets of its form, and from a submitted form back to values."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from starlette.datastructures import FormData

from keel.crud import Repo, display
from keel.spec import Field, Table


@dataclass
class Widget:
    field: Field
    value: Any
    text: str
    editable: bool
    error: str = ""

    @property
    def name(self) -> str:
        return self.field.name

    @property
    def input_value(self) -> str:
        if self.value is None:
            return ""
        if isinstance(self.value, datetime):
            return self.value.strftime("%Y-%m-%dT%H:%M")
        if isinstance(self.value, date):
            return self.value.isoformat()
        return str(self.value)


@dataclass
class Group:
    title: str
    widgets: list[Widget]


def groups(
    repo: Repo,
    spec: Table,
    row: dict[str, Any],
    errors: dict[str, str] | None = None,
    creating: bool = False,
    can_write: bool = True,
) -> list[Group]:
    hidden = repo.principal.hidden(spec.name)
    writable = (
        {f.name for f in repo.writable(spec.name, creating)} if can_write and (creating or spec.editable) else set()
    )
    labels = repo.references(spec.name, [row])
    out: dict[str, Group] = {}
    for f in spec.own_fields:
        if f.hidden or f.name in hidden:
            continue
        if creating and f.name not in writable and (f.fill or f.readonly):
            continue
        value = row.get(f.name)
        if f.type == "ref" and isinstance(value, str):
            value = int(value) if value.isdigit() else None
        text = (
            labels.get(f.name, {}).get(value, f"#{value}") if f.type == "ref" and value is not None else display(value)
        )
        group = out.setdefault(f.group or "Details", Group(f.group or "Details", []))
        group.widgets.append(Widget(f, value, text, f.name in writable, (errors or {}).get(f.name, "")))
    return list(out.values())


def submitted(form: FormData, fields: list[Field]) -> dict[str, Any]:
    """Only the fields the form showed. An unchecked box is not sent, so it means False."""
    data: dict[str, Any] = {}
    for f in fields:
        if f.type == "bool":
            data[f.name] = f.name in form
        elif f.name in form:
            data[f.name] = form.get(f.name)
    return data
