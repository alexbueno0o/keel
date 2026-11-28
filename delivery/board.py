"""The sprint board."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse, Response
from starlette.datastructures import FormData

from delivery.tables import STATUSES
from keel.errors import Invalid
from keel.web import trail
from keel.web.kernel import Web, form_of, signed_in

router = APIRouter(prefix="/delivery")
COLUMNS = STATUSES[1:]


@router.get("")
def board(web: Web = Depends(signed_in), sprint: int = 0) -> Response:
    web.need("dv_items")
    repo = web.repo
    s, i = web.registry.table("dv_sprints"), web.registry.table("dv_items")
    sprints = [dict(r._mapping) for r in repo.conn.execute(repo.select("dv_sprints").order_by(s.c.starts_on.desc()))]
    chosen = next((x for x in sprints if x["id"] == sprint), None)
    chosen = chosen or next((x for x in sprints if x["status"] == "active"), None) or (sprints[0] if sprints else None)
    items = []
    if chosen:
        query = repo.select("dv_items").where(i.c.sprint_id == chosen["id"], i.c.status != "backlog")
        items = [dict(r._mapping) for r in repo.conn.execute(query.order_by(i.c.id))]
    backlog = repo.count("dv_items", {"status": "backlog"})
    people = repo.labels("iam_users", [x["assignee_id"] for x in items])
    apps = repo.labels("sys_apps", [x["app_id"] for x in items])
    points = sum(x["points"] or 0 for x in items)
    done = sum(x["points"] or 0 for x in items if x["status"] == "done")
    path = trail.view(web, "dv_sprints", "Board", "/delivery", chosen) if chosen else trail.app_home(web, "delivery")
    return web.render(
        "delivery/board.html",
        trail=path,
        sprints=sprints,
        sprint=chosen,
        columns={c: [x for x in items if x["status"] == c] for c in COLUMNS},
        people=people,
        apps=apps,
        backlog=backlog,
        points=points,
        done=done,
        can_move=web.access.can("dv_items", "U"),
    )


@router.post("/items/{item_id:int}/move")
def move(item_id: int, web: Web = Depends(signed_in), form: FormData = Depends(form_of)) -> Response:
    status = str(form.get("status", ""))
    if status not in COLUMNS:
        return JSONResponse({"error": "Unknown column."}, status_code=422)
    try:
        with web.conn.begin_nested():
            web.repo.update("dv_items", item_id, {"status": status})
    except Invalid as exc:
        return JSONResponse({"error": next(iter(exc.errors.values()))}, status_code=422)
    return JSONResponse({"id": item_id, "status": status})
