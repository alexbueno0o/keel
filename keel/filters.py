"""Filters typed in the header of a column, read the way people write them.

text      ana            contains "ana", any case
number    >100  <=5  10..20  =7  7
date      2026  2026-03  2026-03-05  >2026-01-01  2026-01..2026-06
choice    open           exact value
yes/no    1  0
reference north  #12     name contains "north", or id 12
"""

from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

import sqlalchemy as sa

from keel.spec import Field, Table

COMPARE = {">=": "__ge__", "<=": "__le__", ">": "__gt__", "<": "__lt__", "=": "__eq__"}


def like(column: Any, text: str) -> Any:
    pattern = "%" + text.lower().replace("%", r"\%").replace("_", r"\_") + "%"
    return sa.func.lower(column).like(pattern, escape="\\")


def number(raw: str, scale: bool) -> Any:
    try:
        return Decimal(raw.replace(",", ".")) if scale else int(raw)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(raw) from exc


def period(raw: str) -> tuple[date, date]:
    """The first day of a year, month or day and the first day after it."""
    parts = [int(p) for p in raw.split("-")]
    if len(parts) == 1:
        return date(parts[0], 1, 1), date(parts[0] + 1, 1, 1)
    if len(parts) == 2:
        last = calendar.monthrange(parts[0], parts[1])[1]
        return date(parts[0], parts[1], 1), date(parts[0], parts[1], last) + timedelta(days=1)
    day = date(parts[0], parts[1], parts[2])
    return day, day + timedelta(days=1)


def numbers(column: Any, raw: str, parse: Any) -> Any:
    if ".." in raw:
        low, high = (p.strip() for p in raw.split("..", 1))
        return sa.and_(*([column >= parse(low)] if low else []), *([column <= parse(high)] if high else []))
    for op, method in COMPARE.items():
        if raw.startswith(op):
            return getattr(column, method)(parse(raw[len(op) :].strip()))
    return column == parse(raw)


def dates(column: Any, raw: str, as_datetime: bool) -> Any:
    def at(day: date) -> date | datetime:
        return datetime(day.year, day.month, day.day) if as_datetime else day

    if ".." in raw:
        low, high = (p.strip() for p in raw.split("..", 1))
        return sa.and_(
            *([column >= at(period(low)[0])] if low else []), *([column < at(period(high)[1])] if high else [])
        )
    for op in COMPARE:
        if raw.startswith(op):
            start, end = period(raw[len(op) :].strip())
            return {
                ">=": column >= at(start),
                ">": column >= at(end),
                "<=": column < at(end),
                "<": column < at(start),
                "=": sa.and_(column >= at(start), column < at(end)),
            }[op]
    start, end = period(raw)
    return sa.and_(column >= at(start), column < at(end))


def clause(spec: Table, table: sa.Table, f: Field, raw: str, registry: Any) -> Any:
    """The WHERE clause for one column filter. Raises ValueError when the text cannot be read."""
    raw = raw.strip()
    column = table.c[f.name]
    if f.type in ("text", "longtext", "email"):
        return like(column, raw)
    if f.type in ("int", "decimal"):
        return numbers(column, raw, lambda v: number(v, f.type == "decimal"))
    if f.type in ("date", "datetime"):
        return dates(column, raw, f.type == "datetime")
    if f.type == "bool":
        return column == (raw in ("1", "yes", "true"))
    if f.type == "choice":
        return column == raw
    if f.type == "ref" and f.ref:
        if raw.lstrip("#").isdigit():
            return column == int(raw.lstrip("#"))
        target = registry.spec(f.ref)
        names = [n for n in target.record_name if target.field(n).type in ("text", "email", "choice")]
        if not names:
            raise ValueError(raw)
        parent = registry.table(f.ref)
        return column.in_(sa.select(parent.c.id).where(sa.or_(*(like(parent.c[n], raw) for n in names))))
    raise ValueError(raw)


def describe(f: Field) -> str:
    """What the header filter of a column accepts, for its placeholder and tooltip."""
    return {
        "int": "=, >, <, a..b",
        "decimal": "=, >, <, a..b",
        "date": "2026, 2026-03, >2026-01-01",
        "datetime": "2026, 2026-03, >2026-01-01",
        "ref": "name or #id",
    }.get(f.type, "contains")
