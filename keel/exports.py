"""Tables to CSV and Excel, with names instead of ids and the columns the person may see."""

from __future__ import annotations

import csv
import io
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from keel.crud import Repo, display
from keel.spec import Field


def columns(repo: Repo, table: str) -> list[Field]:
    hidden = repo.principal.hidden(table)
    return [
        f
        for f in repo.spec(table).fields
        if not f.hidden and f.name not in hidden and f.name not in ("version", "archived")
    ]


def matrix(repo: Repo, table: str, rows: list[dict[str, Any]]) -> tuple[list[str], list[list[Any]]]:
    fields = columns(repo, table)
    names = repo.references(table, rows)
    body = [
        [
            names[f.name].get(r[f.name], r[f.name]) if f.type == "ref" and r[f.name] is not None else r[f.name]
            for f in fields
        ]
        for r in rows
    ]
    return [f.label for f in fields], body


def to_csv(header: list[str], body: list[list[Any]]) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    writer.writerows([[display(v) for v in row] for row in body])
    return ("\ufeff" + out.getvalue()).encode()


def to_xlsx(title: str, header: list[str], body: list[list[Any]], widths: dict[int, int] | None = None) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = title[:31] or "Data"
    sheet.append(header)
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="16324F")
    for row in body:
        sheet.append([display(v) if isinstance(v, bool) else v for v in row])
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for index, name in enumerate(header, start=1):
        longest = max([len(name), *(len(display(r[index - 1])) for r in body[:500])])
        sheet.column_dimensions[get_column_letter(index)].width = (widths or {}).get(index, min(48, longest + 2))
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
