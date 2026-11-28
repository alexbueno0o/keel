"""The screens of the forecast app: campaigns, the volume grid, metrics and the new-campaign form."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse, Response
from starlette.datastructures import FormData

from forecast import campaigns
from forecast.campaigns import log
from forecast.market import lines
from forecast.releases import to_csv
from keel.crud import Repo, coerce
from keel.db import now
from keel.errors import Forbidden, Invalid
from keel.exports import to_xlsx
from keel.web import trail
from keel.web.kernel import Web, form_of, signed_in

router = APIRouter(prefix="/forecast")
GRID_FILTERS = ("customer_id", "region_id", "platform", "code", "q", "reviewed", "changed")


def progress(repo: Repo, campaign_ids: list[int]) -> dict[int, dict[str, int]]:
    if not campaign_ids:
        return {}
    p = repo.registry.table("fc_programs")
    visible = repo.select("fc_programs").where(p.c.campaign_id.in_(campaign_ids)).subquery()
    rows = repo.conn.execute(
        sa.select(
            visible.c.campaign_id,
            sa.func.count().label("programs"),
            sa.func.sum(sa.case((visible.c.reviewed == sa.true(), 1), else_=0)).label("reviewed"),
        ).group_by(visible.c.campaign_id)
    )
    return {r.campaign_id: {"programs": r.programs, "reviewed": int(r.reviewed or 0)} for r in rows}


@router.get("")
def home(web: Web = Depends(signed_in)) -> Response:
    web.need("fc_campaigns")
    repo = web.repo
    c = repo.registry.table("fc_campaigns")
    rows = [dict(r._mapping) for r in repo.conn.execute(repo.select("fc_campaigns").order_by(c.c.deadline.desc()))]
    return web.render(
        "forecast/home.html",
        trail=trail.app_home(web, "forecast"),
        campaigns=rows,
        progress=progress(repo, [r["id"] for r in rows]),
        releases=repo.references("fc_campaigns", rows)["release_id"],
        today=date.today(),
        can_create=web.access.can("fc_campaigns", "C"),
    )


def releases_for(repo: Repo) -> list[Any]:
    r = repo.registry.table("fc_releases")
    return list(repo.conn.execute(repo.select("fc_releases").order_by(r.c.published_on.desc())).all())


def new_trail(web: Web) -> list[trail.Crumb]:
    return [
        *trail.for_list(web, web.registry.spec("fc_campaigns"), {})[0],
        trail.Crumb("New", "/forecast/campaigns/new", "new"),
    ]


@router.get("/campaigns/new")
def new_page(web: Web = Depends(signed_in)) -> Response:
    web.need("fc_campaigns", "C")
    options = releases_for(web.repo)
    first = options[0] if options else None
    values = {
        "release_id": first.id if first else "",
        "first_year": date.today().year + 1,
        "last_year": first.last_year if first else date.today().year + 8,
        "deadline": date.today() + timedelta(days=14),
    }
    return web.render("forecast/new.html", trail=new_trail(web), releases=options, values=values, errors={})


@router.post("/campaigns/new")
def create(web: Web = Depends(signed_in), form: FormData = Depends(form_of)) -> Response:
    web.need("fc_campaigns", "C")
    repo = web.repo
    values = {k: form.get(k) for k in ("name", "release_id", "first_year", "last_year", "deadline", "notes")}
    try:
        with web.conn.begin_nested():
            campaign_id = campaigns.create(repo, values)
    except Invalid as exc:
        return web.render(
            "forecast/new.html",
            status=422,
            trail=new_trail(web),
            releases=releases_for(repo),
            values=values,
            errors=exc.errors,
        )
    count = progress(repo, [campaign_id]).get(campaign_id, {}).get("programs", 0)
    return web.redirect(f"/forecast/campaigns/{campaign_id}", f"Campaign created with {count} programs.")


def grid_query(repo: Repo, campaign: dict[str, Any], filters: dict[str, str]) -> sa.Select:
    p, v = repo.registry.table("fc_programs"), repo.registry.table("fc_volumes")
    query = repo.select("fc_programs").where(p.c.campaign_id == campaign["id"])
    for name in ("customer_id", "region_id"):
        if filters.get(name, "").isdigit():
            query = query.where(p.c[name] == int(filters[name]))
    if filters.get("platform"):
        query = query.where(p.c.platform == filters["platform"])
    if code := filters.get("code", "").strip().lower():
        query = query.where(sa.func.lower(p.c.code).like(f"%{code}%"))
    if filters.get("reviewed") in ("0", "1"):
        query = query.where(p.c.reviewed == (filters["reviewed"] == "1"))
    if search := filters.get("q", "").strip().lower():
        pattern = f"%{search}%"
        query = query.where(
            sa.or_(*(sa.func.lower(p.c[c]).like(pattern) for c in ("code", "nameplate", "brand", "plant", "country")))
        )
    if filters.get("changed") == "1":
        differs = sa.or_(
            v.c.volume != v.c.base_volume,
            sa.and_(v.c.volume.is_(None), v.c.base_volume.is_not(None)),
            sa.and_(v.c.volume.is_not(None), v.c.base_volume.is_(None)),
        )
        query = query.where(sa.exists().where(v.c.program_id == p.c.id, differs))
    return query


def grid_data(repo: Repo, campaign: dict[str, Any], filters: dict[str, str]) -> dict[str, Any]:
    t = repo.registry.tables
    p, v, cm = t["fc_programs"], t["fc_volumes"], t["fc_comments"]
    programs = [dict(r._mapping) for r in repo.conn.execute(grid_query(repo, campaign, filters).order_by(p.c.code))]
    ids = [r["id"] for r in programs]
    years = list(range(campaign["first_year"], campaign["last_year"] + 1))
    cells: dict[int, dict[int, dict[str, Any]]] = {i: {} for i in ids}
    editable: set[int] = set()
    notes: dict[int, int] = {}
    for chunk in (ids[i : i + 500] for i in range(0, len(ids), 500)):
        for row in repo.conn.execute(repo.select("fc_volumes").where(v.c.program_id.in_(chunk))):
            cells[row.program_id][row.year] = {
                "id": row.id,
                "volume": row.volume,
                "base": row.base_volume,
                "version": row.version,
            }
        if repo.principal.can("fc_volumes", "U"):
            update = repo.select("fc_volumes", "U").with_only_columns(v.c.id).where(v.c.program_id.in_(chunk))
            editable |= set(repo.conn.execute(update).scalars())
        counted = sa.select(cm.c.volume_id, sa.func.count()).join(v, v.c.id == cm.c.volume_id)
        counted = counted.where(v.c.program_id.in_(chunk), sa.not_(cm.c.archived)).group_by(cm.c.volume_id)
        notes.update(dict(repo.conn.execute(counted).all()))
    totals = {y: sum(cells[i].get(y, {}).get("volume") or 0 for i in ids) for y in years}
    base = {y: sum(cells[i].get(y, {}).get("base") or 0 for i in ids) for y in years}
    labels = repo.references("fc_programs", programs)
    return {
        "programs": programs,
        "years": years,
        "cells": cells,
        "editable": editable,
        "notes": notes,
        "totals": totals,
        "base": base,
        "labels": labels,
    }


def facets(repo: Repo, campaign: dict[str, Any], filters: dict[str, str]) -> dict[str, list[tuple[Any, str]]]:
    """The options of each column filter, narrowed by the other filters: pick a region, see only its customers."""
    out: dict[str, list[tuple[Any, str]]] = {}
    for name, table in (("customer_id", "fc_customers"), ("region_id", "fc_regions"), ("platform", None)):
        visible = grid_query(repo, campaign, {**filters, name: ""}).subquery()
        found: list[Any] = list(repo.conn.execute(sa.select(visible.c[name]).distinct()).scalars())
        values = [v for v in found if v is not None]
        if table:
            out[name] = sorted(repo.labels(table, values).items(), key=lambda kv: kv[1])
        else:
            out[name] = [(x, x) for x in sorted(values)]
    return out


@router.get("/campaigns/{campaign_id:int}")
def grid(campaign_id: int, web: Web = Depends(signed_in)) -> Response:
    repo = web.repo
    campaign = repo.require("fc_campaigns", campaign_id)
    filters = {k: web.request.query_params.get(k, "") for k in GRID_FILTERS}
    data = grid_data(repo, campaign, filters)
    locked = campaigns.locked_reason(campaign, web.access)
    releases = (
        [r for r in releases_for(repo) if r.id != campaign["release_id"]] if web.access.can("fc_lines", "R") else []
    )
    return web.render(
        "forecast/grid.html",
        campaign=campaign,
        filters=filters,
        facets=facets(repo, campaign, filters),
        trail=trail.view(web, "fc_campaigns", "Grid", f"/forecast/campaigns/{campaign_id}", campaign),
        locked=locked,
        can_review=web.access.can("fc_programs", "U") and not locked,
        can_edit=bool(data["editable"]) and not locked,
        can_export=web.access.can("fc_volumes", "E"),
        planner=web.access.can_action("fc_campaigns", "close"),
        releases=releases,
        release=repo.labels("fc_releases", [campaign["release_id"]]).get(campaign["release_id"], ""),
        today=date.today(),
        **data,
    )


@router.get("/programs/{program_id:int}/grid")
def program_grid(program_id: int, web: Web = Depends(signed_in)) -> Response:
    program = web.repo.require("fc_programs", program_id)
    return web.redirect(f"/forecast/campaigns/{program['campaign_id']}?q={program['code']}")


@router.post("/volumes/{volume_id:int}")
def set_volume(volume_id: int, web: Web = Depends(signed_in), form: FormData = Depends(form_of)) -> Response:
    repo = web.repo
    old = repo.require("fc_volumes", volume_id, "U")
    try:
        with web.conn.begin_nested():
            repo.update("fc_volumes", volume_id, {"volume": form.get("volume")})
    except Invalid as exc:
        return JSONResponse({"error": next(iter(exc.errors.values()))}, status_code=422)
    new = repo.require("fc_volumes", volume_id)
    if new["volume"] != old["volume"]:
        program = repo.require("fc_programs", old["program_id"])
        log(
            web.conn,
            web.registry,
            web.user.id,
            [
                {
                    "campaign_id": program["campaign_id"],
                    "program_id": program["id"],
                    "year": old["year"],
                    "code": "VOLUME_EDIT",
                    "old_value": old["volume"],
                    "new_value": new["volume"],
                }
            ],
        )
    return JSONResponse({"id": volume_id, "volume": new["volume"], "base": new["base_volume"]})


@router.get("/volumes/{volume_id:int}/comments")
def comments(volume_id: int, web: Web = Depends(signed_in)) -> Response:
    repo = web.repo
    repo.require("fc_volumes", volume_id)
    c = web.registry.table("fc_comments")
    rows = repo.conn.execute(repo.select("fc_comments").where(c.c.volume_id == volume_id).order_by(c.c.id)).all()
    users = repo.labels("iam_users", [r.author_id for r in rows])
    return JSONResponse(
        {
            "can_add": web.access.can("fc_comments", "C"),
            "items": [
                {"author": users.get(r.author_id, ""), "body": r.body, "at": f"{r.created_at:%d %b %Y %H:%M}"}
                for r in rows
            ],
        }
    )


@router.post("/volumes/{volume_id:int}/comments")
def comment(volume_id: int, web: Web = Depends(signed_in), form: FormData = Depends(form_of)) -> Response:
    repo = web.repo
    volume = repo.require("fc_volumes", volume_id)
    try:
        with web.conn.begin_nested():
            repo.create("fc_comments", {"volume_id": volume_id, "body": form.get("body")})
    except Invalid as exc:
        return JSONResponse({"error": next(iter(exc.errors.values()))}, status_code=422)
    program = repo.require("fc_programs", volume["program_id"])
    log(
        web.conn,
        web.registry,
        web.user.id,
        [
            {
                "campaign_id": program["campaign_id"],
                "program_id": program["id"],
                "year": volume["year"],
                "code": "VOLUME_COMMENT",
            }
        ],
    )
    return comments(volume_id, web)


def selected(form: FormData) -> list[int]:
    return [int(str(x)) for x in form.getlist("program") if str(x).isdigit()]


@router.post("/campaigns/{campaign_id:int}/bulk")
def bulk(campaign_id: int, web: Web = Depends(signed_in), form: FormData = Depends(form_of)) -> Response:
    repo = web.repo
    campaign = repo.require("fc_campaigns", campaign_id)
    back = f"/forecast/campaigns/{campaign_id}?" + "&".join(
        f"{k}={form.get('f_' + k)}" for k in GRID_FILTERS if form.get("f_" + k)
    )
    if reason := campaigns.locked_reason(campaign, web.access):
        raise Forbidden(reason)
    programs, op = selected(form), str(form.get("op", ""))
    if not programs:
        return web.redirect(back, "Select at least one program first.")
    t = web.registry.tables
    p, v = t["fc_programs"], t["fc_volumes"]
    if op in ("review", "unreview"):
        web.need("fc_programs", "U")
        ids: list[int] = list(
            repo.conn.execute(
                repo.select("fc_programs", "U")
                .with_only_columns(p.c.id)
                .where(p.c.id.in_(programs), p.c.campaign_id == campaign_id)
            ).scalars()
        )
        mark = op == "review"
        if ids:
            repo.conn.execute(
                p.update()
                .where(p.c.id.in_(ids))
                .values(
                    reviewed=mark,
                    reviewed_by=web.user.id if mark else None,
                    reviewed_on=date.today() if mark else None,
                    updated_at=now(),
                    updated_by=web.user.id,
                    version=p.c.version + 1,
                )
            )
        log(
            web.conn,
            web.registry,
            web.user.id,
            [{"campaign_id": campaign_id, "program_id": i, "code": f"PROGRAM_{op.upper()}"} for i in ids],
        )
        return web.redirect(
            back,
            f"{len(ids)} program{'s' if len(ids) != 1 else ''} {'marked as reviewed' if mark else 'back to review'}.",
        )
    web.need("fc_volumes", "U")
    year = web.registry.spec("fc_volumes").field("year")
    try:
        first = coerce(year, form.get("from")) or campaign["first_year"]
        last = coerce(year, form.get("to")) or campaign["last_year"]
    except ValueError:
        return web.redirect(back, "Choose the years again.")
    cells = repo.conn.execute(
        repo.select("fc_volumes", "U").where(v.c.program_id.in_(programs), v.c.year.between(first, last))
    ).all()
    new: dict[int, int | None] = {}
    if op == "percent":
        try:
            factor = 1 + float(str(form.get("percent", "")).replace(",", ".")) / 100
        except ValueError:
            return web.redirect(back, "Write the percentage as a number, such as 5 or -2.5.")
        new = {c.id: max(0, round(c.volume * factor)) for c in cells if c.volume is not None}
    elif op == "restore":
        new = {c.id: c.base_volume for c in cells}
    elif op == "copy":
        source = int(str(form.get("release_id", "0")) or 0)
        web.need("fc_lines", "R")
        ln, lv = t["fc_lines"], t["fc_line_volumes"]
        codes: dict[int, str] = dict(repo.conn.execute(sa.select(p.c.id, p.c.code).where(p.c.id.in_(programs))).all())
        found = {
            (r.code, r.year): r.volume
            for r in repo.conn.execute(
                sa.select(ln.c.code, lv.c.year, lv.c.volume)
                .join(lv, lv.c.line_id == ln.c.id)
                .where(ln.c.release_id == source, ln.c.code.in_(set(codes.values())), lv.c.year.between(first, last))
            )
        }
        new = {c.id: found[(codes[c.program_id], c.year)] for c in cells if (codes[c.program_id], c.year) in found}
    else:
        return web.redirect(back, "Unknown operation.")
    changed = [c for c in cells if c.id in new and new[c.id] != c.volume]
    if changed:
        repo.conn.execute(
            v.update()
            .where(v.c.id == sa.bindparam("cell"))
            .values(volume=sa.bindparam("value"), updated_at=now(), updated_by=web.user.id, version=v.c.version + 1),
            [{"cell": c.id, "value": new[c.id]} for c in changed],
        )
        code = {"percent": "VOLUME_PERCENT", "restore": "VOLUME_RESTORE", "copy": "VOLUME_COPY"}[op]
        log(
            web.conn,
            web.registry,
            web.user.id,
            [
                {
                    "campaign_id": campaign_id,
                    "program_id": c.program_id,
                    "year": c.year,
                    "code": code,
                    "old_value": c.volume,
                    "new_value": new[c.id],
                }
                for c in changed
            ],
        )
        repo.audit(code.lower(), "fc_campaigns", campaign_id, {"cells": [None, len(changed)]})
    return web.redirect(back, f"{len(changed)} volume{'s' if len(changed) != 1 else ''} changed.")


@router.get("/campaigns/{campaign_id:int}/export.xlsx")
def export(campaign_id: int, web: Web = Depends(signed_in)) -> Response:
    web.need("fc_volumes", "E")
    repo = web.repo
    campaign = repo.require("fc_campaigns", campaign_id)
    data = grid_data(repo, campaign, {k: web.request.query_params.get(k, "") for k in GRID_FILTERS})
    names = data["labels"]
    header = [
        "Code",
        "Customer",
        "Region",
        "Country",
        "Plant",
        "Brand",
        "Nameplate",
        "Platform",
        "SOP",
        "EOP",
        "Reviewed",
        *(str(y) for y in data["years"]),
        "Total",
        "Baseline total",
        "Change",
    ]
    body = []
    for pr in data["programs"]:
        cells = data["cells"][pr["id"]]
        current = [cells.get(y, {}).get("volume") for y in data["years"]]
        base = sum(cells.get(y, {}).get("base") or 0 for y in data["years"])
        total = sum(x or 0 for x in current)
        body.append(
            [
                pr["code"],
                names["customer_id"].get(pr["customer_id"]),
                names["region_id"].get(pr["region_id"]),
                pr["country"],
                pr["plant"],
                pr["brand"],
                pr["nameplate"],
                pr["platform"],
                pr["sop"],
                pr["eop"],
                "Yes" if pr["reviewed"] else "No",
                *current,
                total,
                base,
                total - base,
            ]
        )
    repo.audit("export", "fc_campaigns", campaign_id, {"rows": [None, len(body)]})
    filename = campaign["name"].replace(" ", "_")
    return Response(
        to_xlsx(campaign["name"], header, body),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}.xlsx"'},
    )


@router.get("/campaigns/{campaign_id:int}/metrics")
def metrics(campaign_id: int, web: Web = Depends(signed_in)) -> Response:
    repo = web.repo
    campaign = repo.require("fc_campaigns", campaign_id)
    t = web.registry.tables
    p, v, e = t["fc_programs"], t["fc_volumes"], t["fc_events"]
    programs = repo.select("fc_programs").where(p.c.campaign_id == campaign_id).subquery()
    volumes = repo.select("fc_volumes").where(v.c.program_id.in_(sa.select(programs.c.id))).subquery()
    by_year = repo.conn.execute(
        sa.select(
            volumes.c.year,
            sa.func.sum(volumes.c.volume).label("current"),
            sa.func.sum(volumes.c.base_volume).label("base"),
        )
        .group_by(volumes.c.year)
        .order_by(volumes.c.year)
    ).all()
    per_program = (
        sa.select(
            volumes.c.program_id,
            sa.func.sum(volumes.c.volume).label("current"),
            sa.func.sum(volumes.c.base_volume).label("base"),
        )
        .group_by(volumes.c.program_id)
        .subquery()
    )
    by_customer = repo.conn.execute(
        sa.select(
            programs.c.customer_id,
            sa.func.count().label("programs"),
            sa.func.sum(sa.case((programs.c.reviewed == sa.true(), 1), else_=0)).label("reviewed"),
            sa.func.sum(per_program.c.current).label("current"),
            sa.func.sum(per_program.c.base).label("base"),
        )
        .join(per_program, per_program.c.program_id == programs.c.id, isouter=True)
        .group_by(programs.c.customer_id)
    ).all()
    events = repo.select("fc_events").where(e.c.campaign_id == campaign_id).subquery()
    people = repo.conn.execute(
        sa.select(events.c.created_by, sa.func.count().label("changes"), sa.func.max(events.c.created_at).label("last"))
        .where(events.c.code.like("VOLUME%"))
        .group_by(events.c.created_by)
        .order_by(sa.func.count().desc())
    ).all()
    recent = repo.conn.execute(sa.select(events).order_by(events.c.id.desc()).limit(14)).all()
    customers = repo.labels("fc_customers", [r.customer_id for r in by_customer])
    users = repo.labels("iam_users", [r.created_by for r in people] + [r.created_by for r in recent])
    program_names = repo.labels("fc_programs", [r.program_id for r in recent], depth=0)
    total = sum(r.programs for r in by_customer)
    reviewed = sum(int(r.reviewed or 0) for r in by_customer)
    current = sum(int(r.current or 0) for r in by_year)
    base = sum(int(r.base or 0) for r in by_year)
    peak = max([int(r.current or 0) for r in by_year] + [int(r.base or 0) for r in by_year] + [1])
    return web.render(
        "forecast/metrics.html",
        trail=trail.view(web, "fc_campaigns", "Metrics", f"/forecast/campaigns/{campaign['id']}/metrics", campaign),
        campaign=campaign,
        by_year=by_year,
        by_customer=sorted(by_customer, key=lambda r: -(r.current or 0)),
        people=people,
        recent=recent,
        customers=customers,
        users=users,
        program_names=program_names,
        total=total,
        reviewed=reviewed,
        current=current,
        base=base,
        peak=peak,
        days_left=(campaign["deadline"] - date.today()).days if campaign["deadline"] else None,
    )


@router.get("/releases/sample.csv")
def sample(web: Web = Depends(signed_in)) -> Response:
    web.need("fc_releases")
    body = to_csv(lines(count=24, seed=11), range(2026, 2036))
    return Response(
        body, media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="release_sample.csv"'}
    )
