"""Releases: their rules and the CSV they are imported from."""

from __future__ import annotations

import csv
import io
from datetime import date
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from forecast.market import Line
from keel.context import ActionContext, SaveContext
from keel.db import new_id, now
from keel.errors import Invalid
from keel.registry import Registry

COLUMNS = ["code", "customer", "region", "country", "plant", "brand", "nameplate", "platform", "sop", "eop"]


def check_years(ctx: SaveContext) -> None:
    first, last = ctx.value("first_year"), ctx.value("last_year")
    if first and last and last < first:
        ctx.fail("last_year", "The last year comes before the first one.")
    if first and last and last - first > 25:
        ctx.fail("last_year", "At most 25 years.")


def to_csv(lines: list[Line], years: range) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([*COLUMNS, *years])
    for ln in lines:
        writer.writerow(
            [
                ln.code,
                ln.customer,
                ln.region,
                ln.country,
                ln.plant,
                ln.brand,
                ln.nameplate,
                ln.platform,
                f"{ln.sop:%Y-%m}" if ln.sop else "",
                f"{ln.eop:%Y-%m}" if ln.eop else "",
                *(ln.volumes.get(y, 0) for y in years),
            ]
        )
    return out.getvalue()


def month(raw: str) -> date | None:
    raw = raw.strip()
    if not raw:
        return None
    year, _, mon = raw.partition("-")
    return date(int(year), int(mon or 1), 1)


def parse(content: bytes) -> tuple[list[Line], list[int]]:
    text = content.decode("utf-8-sig")
    reader = csv.reader(io.StringIO(text))
    header = [h.strip().lower() for h in next(reader, [])]
    missing = [c for c in ("code", "customer", "region", "nameplate") if c not in header]
    if missing:
        raise Invalid({"file": f"Missing columns: {', '.join(missing)}."})
    years = [int(h) for h in header if h.isdigit()]
    if not years:
        raise Invalid({"file": "Add one column per year, such as 2027, 2028."})
    out, problems = [], []
    for number, row in enumerate(reader, start=2):
        if not any(cell.strip() for cell in row):
            continue
        cells = {k: v.strip() for k, v in zip(header, row, strict=False)}
        try:
            code, customer, region, country, plant, brand, nameplate, platform = (cells.get(c, "") for c in COLUMNS[:8])
            sop, eop = month(cells.get("sop", "")), month(cells.get("eop", ""))
            line = Line(code, customer, region, country, plant, brand, nameplate, platform, sop, eop)
            line.volumes = {y: int(float(cells.get(str(y), "") or 0)) for y in years}
        except ValueError:
            problems.append(str(number))
            continue
        if not line.code or not line.customer or not line.region or not line.nameplate:
            problems.append(str(number))
            continue
        out.append(line)
    if problems:
        raise Invalid(
            {"file": f"Rows that could not be read: {', '.join(problems[:12])}{'…' if len(problems) > 12 else ''}."}
        )
    return out, years


def ids_by_name(conn: Connection, registry: Registry, table: str, names: set[str], user: int) -> dict[str, int]:
    t = registry.table(table)
    found = {r.name: r.id for r in conn.execute(sa.select(t.c.id, t.c.name))}
    for name in sorted(names - found.keys()):
        found[name] = new_id(conn.execute(t.insert().values(name=name, created_at=now(), created_by=user)))
    return found


def store(conn: Connection, registry: Registry, release_id: int, lines: list[Line], user: int) -> int:
    """Replaces the lines of a release that share a code and adds the new ones."""
    t, moment = registry.tables, now()
    customers = ids_by_name(conn, registry, "fc_customers", {ln.customer for ln in lines}, user)
    regions = ids_by_name(conn, registry, "fc_regions", {ln.region for ln in lines}, user)
    existing = {
        r.code: r.id
        for r in conn.execute(
            sa.select(t["fc_lines"].c.id, t["fc_lines"].c.code).where(t["fc_lines"].c.release_id == release_id)
        )
    }
    stamp = {"created_at": moment, "created_by": user, "version": 1, "archived": False}
    for ln in lines:
        values: dict[str, Any] = {
            "customer_id": customers[ln.customer],
            "region_id": regions[ln.region],
            **{k: getattr(ln, k) or None for k in ("country", "plant", "brand", "nameplate", "platform", "sop", "eop")},
        }
        if ln.code in existing:
            line_id = existing[ln.code]
            conn.execute(
                t["fc_lines"]
                .update()
                .where(t["fc_lines"].c.id == line_id)
                .values(**values, updated_at=moment, updated_by=user)
            )
            conn.execute(t["fc_line_volumes"].delete().where(t["fc_line_volumes"].c.line_id == line_id))
        else:
            line_id = new_id(
                conn.execute(t["fc_lines"].insert().values(release_id=release_id, code=ln.code, **values, **stamp))
            )
        conn.execute(
            t["fc_line_volumes"].insert(),
            [{"line_id": line_id, "year": y, "volume": v, **stamp} for y, v in ln.volumes.items()],
        )
    return len(lines)


def import_csv(ctx: ActionContext) -> str:
    lines, years = parse(ctx.upload or b"")
    count = store(ctx.conn, ctx.repo.registry, ctx.id, lines, ctx.principal.user_id)
    ctx.audit("import", {"lines": [None, count], "years": [None, f"{min(years)}-{max(years)}"]})
    return f"{count} lines imported for {min(years)} to {max(years)}."
