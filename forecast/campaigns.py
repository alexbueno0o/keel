"""Campaign rules: who can still change it, how it is created from a release and what its actions do."""

from __future__ import annotations

from datetime import date
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from keel.access import Principal
from keel.context import ActionContext, SaveContext
from keel.crud import Repo
from keel.db import now
from keel.errors import Invalid
from keel.registry import Registry

LINE_COLUMNS = ("code", "customer_id", "region_id", "country", "plant", "brand", "nameplate", "platform", "sop", "eop")


def log(conn: Connection, registry: Registry, user: int, rows: list[dict[str, Any]]) -> None:
    """Writes campaign events: dicts with campaign_id, code and optionally program_id, year, old_value, new_value."""
    if not rows:
        return
    moment = now()
    base = {"program_id": None, "year": None, "old_value": None, "new_value": None}
    conn.execute(
        registry.table("fc_events").insert(),
        [{**base, **row, "created_at": moment, "created_by": user, "version": 1, "archived": False} for row in rows],
    )


def overrides_deadline(principal: Principal) -> bool:
    """Whoever may run campaign actions (the planners) can still edit after the deadline."""
    return principal.can_action("fc_campaigns", "extend")


def locked_reason(campaign: dict[str, Any], principal: Principal) -> str | None:
    if campaign["status"] != "open":
        return "This campaign is closed."
    if campaign["deadline"] and campaign["deadline"] < date.today() and not overrides_deadline(principal):
        return f"The deadline was {campaign['deadline']:%d %b %Y}. Ask the planning team to extend it."
    return None


def campaign_of_program(conn: Connection, registry: Registry, program_id: int) -> dict[str, Any]:
    p, c = registry.table("fc_programs"), registry.table("fc_campaigns")
    row = conn.execute(sa.select(c).join(p, p.c.campaign_id == c.c.id).where(p.c.id == program_id)).one()
    return dict(row._mapping)


# Hooks of the universal forms


def check_program(ctx: SaveContext) -> None:
    sop, eop = ctx.value("sop"), ctx.value("eop")
    if sop and eop and eop < sop:
        ctx.fail("eop", "The end of production comes before the start.")
    c = ctx.repo.registry.table("fc_campaigns")
    campaign = ctx.repo.conn.execute(sa.select(c).where(c.c.id == ctx.value("campaign_id"))).first()
    if campaign is not None and (reason := locked_reason(dict(campaign._mapping), ctx.repo.principal)):
        ctx.fail("campaign_id", reason)


def after_program(ctx: SaveContext) -> None:
    registry, conn, user = ctx.repo.registry, ctx.repo.conn, ctx.repo.principal.user_id
    program_id, campaign_id = ctx.values["id"], ctx.value("campaign_id")
    if ctx.creating:
        c = registry.table("fc_campaigns")
        campaign = conn.execute(sa.select(c).where(c.c.id == campaign_id)).one()
        conn.execute(
            registry.table("fc_volumes").insert(),
            [
                {
                    "program_id": program_id,
                    "year": y,
                    "created_at": now(),
                    "created_by": user,
                    "version": 1,
                    "archived": False,
                }
                for y in range(campaign.first_year, campaign.last_year + 1)
            ],
        )
        log(conn, registry, user, [{"campaign_id": campaign_id, "program_id": program_id, "code": "PROGRAM_NEW"}])
    else:
        for column in ("sop", "eop"):
            if column in ctx.values and ctx.values[column] != (ctx.old or {}).get(column):
                before, after = (ctx.old or {}).get(column), ctx.values[column]
                log(
                    conn,
                    registry,
                    user,
                    [
                        {
                            "campaign_id": campaign_id,
                            "program_id": program_id,
                            "code": f"{column.upper()}_EDIT",
                            "old_value": int(f"{before:%Y%m}") if before else None,
                            "new_value": int(f"{after:%Y%m}") if after else None,
                        }
                    ],
                )


def check_volume(ctx: SaveContext) -> None:
    campaign = campaign_of_program(ctx.repo.conn, ctx.repo.registry, ctx.value("program_id"))
    if reason := locked_reason(campaign, ctx.repo.principal):
        ctx.fail("volume", reason)


# Actions


def is_open(ctx: ActionContext) -> str | None:
    return None if (ctx.record or {}).get("status") == "open" else "The campaign is already closed."


def is_closed(ctx: ActionContext) -> str | None:
    return None if (ctx.record or {}).get("status") == "closed" else "The campaign is already open."


def _status(ctx: ActionContext, status: str, code: str) -> None:
    c = ctx.repo.registry.table("fc_campaigns")
    ctx.conn.execute(
        c.update()
        .where(c.c.id == ctx.id)
        .values(status=status, updated_at=now(), updated_by=ctx.principal.user_id, version=c.c.version + 1)
    )
    log(ctx.conn, ctx.repo.registry, ctx.principal.user_id, [{"campaign_id": ctx.id, "code": code}])
    ctx.audit(code.lower(), {"status": [(ctx.record or {}).get("status"), status]})


def close(ctx: ActionContext) -> str:
    _status(ctx, "closed", "CAMPAIGN_CLOSE")
    return "The campaign is closed."


def reopen(ctx: ActionContext) -> str:
    _status(ctx, "open", "CAMPAIGN_REOPEN")
    return "The campaign is open again."


def extend(ctx: ActionContext) -> str:
    deadline = ctx.inputs["deadline"]
    if deadline < date.today():
        raise Invalid({"deadline": "Choose today or a later day."})
    before = (ctx.record or {}).get("deadline")
    ctx.repo.update("fc_campaigns", ctx.id, {"deadline": deadline})
    log(ctx.conn, ctx.repo.registry, ctx.principal.user_id, [{"campaign_id": ctx.id, "code": "DEADLINE_EDIT"}])
    return f"The deadline moved from {before:%d %b} to {deadline:%d %b %Y}." if before else "Deadline set."


def untouched(ctx: ActionContext) -> str | None:
    e = ctx.repo.registry.table("fc_events")
    work = ctx.conn.execute(
        sa.select(e.c.id).where(e.c.campaign_id == ctx.id, e.c.code.not_in(("CAMPAIGN_NEW",))).limit(1)
    ).first()
    return "People have already worked on this campaign. Close it instead." if work else None


def purge(ctx: ActionContext) -> str:
    t = ctx.repo.registry.tables
    programs = sa.select(t["fc_programs"].c.id).where(t["fc_programs"].c.campaign_id == ctx.id)
    volumes = sa.select(t["fc_volumes"].c.id).where(t["fc_volumes"].c.program_id.in_(programs))
    ctx.conn.execute(t["fc_comments"].delete().where(t["fc_comments"].c.volume_id.in_(volumes)))
    ctx.conn.execute(t["fc_events"].delete().where(t["fc_events"].c.campaign_id == ctx.id))
    ctx.conn.execute(t["fc_volumes"].delete().where(t["fc_volumes"].c.program_id.in_(programs)))
    ctx.conn.execute(t["fc_programs"].delete().where(t["fc_programs"].c.campaign_id == ctx.id))
    ctx.conn.execute(t["fc_campaigns"].delete().where(t["fc_campaigns"].c.id == ctx.id))
    ctx.audit("purge", {"name": [(ctx.record or {}).get("name"), None]})
    return f"{(ctx.record or {}).get('name')} and all its data were deleted."


# Creating a campaign


def create(repo: Repo, values: dict[str, Any]) -> int:
    """Creates the campaign and copies the lines and volumes of its release, within its years."""
    campaign_id = repo.create("fc_campaigns", values)
    t, user, moment = repo.registry.tables, repo.principal.user_id, now()
    row = repo.require("fc_campaigns", campaign_id)
    lines, programs = t["fc_lines"], t["fc_programs"]
    copied = [lines.c[c] for c in LINE_COLUMNS]
    repo.conn.execute(
        programs.insert().from_select(
            ["campaign_id", "line_id", *LINE_COLUMNS, "reviewed", "created_at", "created_by", "version", "archived"],
            sa.select(
                sa.literal(campaign_id),
                lines.c.id,
                *copied,
                sa.literal(False),
                sa.literal(moment),
                sa.literal(user),
                sa.literal(1),
                sa.literal(False),
            ).where(lines.c.release_id == row["release_id"], sa.not_(lines.c.archived)),
        )
    )
    lv, volumes = t["fc_line_volumes"], t["fc_volumes"]
    repo.conn.execute(
        volumes.insert().from_select(
            ["program_id", "year", "volume", "base_volume", "created_at", "created_by", "version", "archived"],
            sa.select(
                programs.c.id,
                lv.c.year,
                lv.c.volume,
                lv.c.volume,
                sa.literal(moment),
                sa.literal(user),
                sa.literal(1),
                sa.literal(False),
            )
            .join(lv, lv.c.line_id == programs.c.line_id)
            .where(programs.c.campaign_id == campaign_id, lv.c.year.between(row["first_year"], row["last_year"])),
        )
    )
    log(repo.conn, repo.registry, user, [{"campaign_id": campaign_id, "code": "CAMPAIGN_NEW"}])
    return campaign_id
