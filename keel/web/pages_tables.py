"""The universal screens: list, record, related records, history, actions and exports of any table."""

from __future__ import annotations

from contextlib import suppress
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse, Response
from starlette.datastructures import FormData, UploadFile

from keel.context import ActionContext
from keel.crud import EMPTY, Repo, coerce, display
from keel.errors import Forbidden, Invalid, NotFound
from keel.exports import matrix, to_csv, to_xlsx
from keel.spec import Action, Table
from keel.web import trail
from keel.web.forms import groups, submitted
from keel.web.kernel import Web, form_of, signed_in

router = APIRouter(prefix="/t")
PAGE_SIZES = (25, 50, 100, 200)


def spec_of(web: Web, table: str, op: str = "R") -> Table:
    if table not in web.registry.specs:
        raise NotFound("This table does not exist.")
    web.need(table, op)
    return web.registry.spec(table)


def filters_of(web: Web) -> dict[str, str]:
    """Exact filters, f.name=value: the parent a list belongs to, or a link such as ?f.status=pending."""
    return {k[2:]: v for k, v in web.request.query_params.items() if k.startswith("f.") and v not in EMPTY}


def columns_of(web: Web) -> dict[str, str]:
    """Filters typed in the column headers, c.name=text."""
    return {k[2:]: v.strip() for k, v in web.request.query_params.items() if k.startswith("c.") and v.strip()}


def chips(repo: Repo, spec: Table, filters: dict[str, str], pinned: str | None) -> list[dict[str, Any]]:
    out = []
    for name, value in filters.items():
        if not spec.has(name):
            continue
        f = spec.field(name)
        text = value
        if f.type == "ref" and f.ref and value.isdigit():
            text = repo.labels(f.ref, [int(value)]).get(int(value), f"#{value}")
        rest = {f"f.{k}": v for k, v in filters.items() if k != name}
        url = f"/t/{f.ref}/{value}" if f.ref else ""
        out.append(
            {"label": f.label, "value": text, "clear": f"?{urlencode(rest)}", "pinned": name == pinned, "url": url}
        )
    return out


def allowed(web: Web, spec: Table, action: Action) -> bool:
    p = web.principal
    if p is None:
        return False
    return p.can_action(spec.name, action.code) if action.operation == "A" else p.can(spec.name, action.operation)


def blocked(ctx: ActionContext) -> str | None:
    return next((reason for check in ctx.action.checks if (reason := check(ctx))), None)


def action_links(web: Web, spec: Table, record: dict[str, Any] | None) -> list[dict[str, Any]]:
    out = []
    for action in spec.actions:
        if action.on != ("record" if record else "table") or not allowed(web, spec, action):
            continue
        reason = blocked(ActionContext(web.repo, spec, action, record, settings=web.settings)) if record else None
        if action.view:
            url = action.view.format(id=(record or {}).get("id", ""))
        else:
            url = (
                f"/t/{spec.name}/{record['id']}/actions/{action.code}"
                if record
                else f"/t/{spec.name}/actions/{action.code}"
            )
        direct = action.run is not None and not action.inputs and not action.upload
        out.append({"action": action, "url": url, "blocked": reason, "direct": direct})
    return out


@router.get("/{table}")
def table_list(
    table: str,
    web: Web = Depends(signed_in),
    q: str = "",
    sort: str = "",
    page: int = 1,
    size: int = 0,
    archived: int = 0,
    saved: int = 0,
) -> Response:
    spec = spec_of(web, table)
    repo = web.repo
    filters, columns = filters_of(web), columns_of(web)
    size = size if size in PAGE_SIZES else web.settings.page_size
    result = repo.page(
        table, search=q, filters=filters, columns=columns, sort=sort, number=page, size=size, archived=bool(archived)
    )
    hidden = web.access.hidden(table)
    path, pinned = trail.for_list(web, spec, filters)
    query = web.request.url.query
    here = web.request.url.path + (f"?{query}" if query else "")
    fixed = {k: v for k, v in web.request.query_params.items() if k.startswith("f.") or k in ("q", "sort", "archived")}
    context: dict[str, Any] = {
        "spec": spec,
        "trail": path,
        "result": result,
        "columns": [f for f in spec.columns if f.name not in hidden and f.name != pinned],
        "refs": repo.references(table, result.rows),
        "q": q,
        "sort": sort,
        "archived": archived,
        "saved": saved,
        "filters": filters,
        "column_filters": columns,
        "fixed": fixed,
        "chips": chips(repo, spec, filters, pinned),
        "here": here,
        "ops": web.access.operations(table),
        "actions": action_links(web, spec, None),
        "new_url": spec.new_view
        or f"/t/{table}/new?" + urlencode({**{f"f.{k}": v for k, v in filters.items()}, "back": here}),
    }
    if web.request.headers.get("HX-Request"):
        return web.render("tables/_listing.html", **context)
    return web.render("tables/list.html", **context)


@router.get("/{table}/options")
def table_options(table: str, web: Web = Depends(signed_in), q: str = "") -> Response:
    return JSONResponse([{"id": i, "label": label} for i, label in web.repo.options(table, q)])


@router.get("/{table}/export.{fmt}")
def table_export(table: str, fmt: str, web: Web = Depends(signed_in), q: str = "", sort: str = "") -> Response:
    spec = spec_of(web, table, "E")
    repo = web.repo
    rows = repo.all(table, search=q, filters=filters_of(web), columns=columns_of(web), sort=sort)
    header, body = matrix(repo, table, rows)
    repo.audit("export", table, None, {"rows": [None, len(rows)], "format": [None, fmt]})
    name = spec.title.replace(" ", "_")
    if fmt == "csv":
        return Response(
            to_csv(header, body),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{name}.csv"'},
        )
    if fmt == "xlsx":
        return Response(
            to_xlsx(spec.title, header, body),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'},
        )
    raise NotFound("Unknown format.")


def back_to(form: Any) -> str:
    target = str(form.get("back", ""))
    return target if target.startswith("/") and not target.startswith("//") else ""


def with_saved(url: str, record_id: int) -> str:
    """Back to a list, with the saved row highlighted."""
    if "/t/" not in url or url.rstrip("/").split("?")[0].count("/") != 2:
        return url
    return f"{url}{'&' if '?' in url else '?'}saved={record_id}"


def linked(web: Web, spec: Table, row: dict[str, Any]) -> list[dict[str, Any]]:
    """Rows of other tables that point to this record, and through which field."""
    out = []
    for child, column in web.registry.children.get(spec.name, []):
        if child in spec.hidden_children or child.startswith(("aud_", "sys_outbox")) or not web.access.can(child, "R"):
            continue
        if column in ("created_by", "updated_by"):
            continue
        child_spec = web.registry.spec(child)
        out.append(
            {
                "title": child_spec.title,
                "table": child,
                "field": child_spec.field(column).label,
                "count": web.repo.count(child, {column: row["id"]}),
                "url": f"/t/{child}?f.{column}={row['id']}",
                "add": f"/t/{child}/new?f.{column}={row['id']}"
                if web.access.can(child, "C") and child_spec.creatable
                else "",
            }
        )
    return out


def path_to(web: Web, spec: Table, row: dict[str, Any], back: str, creating: bool) -> list[trail.Crumb]:
    """The trail of a record; the table step returns to the exact list the person came from."""
    path = trail.above(web, spec, row) if creating else trail.for_record(web, spec, row)
    if creating:
        path.append(trail.Crumb("New", f"/t/{spec.name}/new", "new"))
    if back.startswith(f"/t/{spec.name}?") or back == f"/t/{spec.name}":
        index = -2
        path[index] = trail.Crumb(path[index].title, back, "table")
    return path


def record_page(
    web: Web, spec: Table, row: dict[str, Any], errors: dict[str, str] | None = None, status: int = 200
) -> Response:
    repo = web.repo
    creating = "id" not in row
    can_write = web.access.can(spec.name, "C" if creating else "U")
    if not creating and row.get("archived"):
        can_write = False
    back = back_to(web.request.query_params)
    return web.render(
        "tables/record.html",
        status=status,
        spec=spec,
        row=row,
        creating=creating,
        trail=path_to(web, spec, row, back, creating),
        title=spec.title if creating else repo.label(spec.name, row),
        groups=groups(repo, spec, row, errors, creating, can_write),
        can_write=can_write,
        can_archive=not creating and web.access.can(spec.name, "D"),
        can_copy=not creating and web.access.can(spec.name, "C") and spec.creatable and not spec.new_view,
        actions=[] if creating else action_links(web, spec, row),
        related=[] if creating else linked(web, spec, row),
        history=[] if creating else repo.history(spec.name, row["id"]),
        users=repo.references(spec.name, [row]) if not creating else {},
        errors=errors or {},
        back=back,
        display=display,
    )


@router.get("/{table}/new")
def record_new(table: str, web: Web = Depends(signed_in)) -> Response:
    spec = spec_of(web, table, "C")
    if spec.new_view:
        return web.redirect(spec.new_view)
    if not spec.creatable:
        raise Forbidden("Records of this table are created by the system.")
    row: dict[str, Any] = {f.name: f.default for f in spec.own_fields if f.default is not None}
    source = web.request.query_params.get("copy", "")
    if source.isdigit():
        original = web.repo.require(table, int(source))
        row.update({f.name: original[f.name] for f in web.repo.writable(table, True) if f.name in original})
    for name, value in filters_of(web).items():
        if spec.has(name):
            with suppress(ValueError):
                row[name] = coerce(spec.field(name), value)
    return record_page(web, spec, row)


@router.post("/{table}/new")
def record_create(table: str, web: Web = Depends(signed_in), form: FormData = Depends(form_of)) -> Response:
    spec = spec_of(web, table, "C")
    repo = web.repo
    data = submitted(form, repo.writable(table, True))
    try:
        with web.conn.begin_nested():
            record_id = repo.create(table, data)
    except Invalid as exc:
        return record_page(web, spec, {**data}, exc.errors, 422)
    back = back_to(form)
    if str(form.get("after", "")) == "new":
        query = web.request.url.query
        return web.redirect(web.request.url.path + (f"?{query}" if query else ""), "Saved. Here is another one.")
    return web.redirect(with_saved(back or f"/t/{table}", record_id), "Saved.")


@router.get("/{table}/{record_id:int}")
def record_view(table: str, record_id: int, web: Web = Depends(signed_in)) -> Response:
    spec = spec_of(web, table)
    return record_page(web, spec, web.repo.require(table, record_id))


@router.post("/{table}/{record_id:int}")
def record_save(
    table: str, record_id: int, web: Web = Depends(signed_in), form: FormData = Depends(form_of)
) -> Response:
    spec = spec_of(web, table, "U")
    repo = web.repo
    data = submitted(form, repo.writable(table, False))
    version = int(str(form.get("version", "0")) or 0) or None
    try:
        with web.conn.begin_nested():
            repo.update(table, record_id, data, version)
    except Invalid as exc:
        return record_page(web, spec, {**repo.require(table, record_id), **data}, exc.errors, 422)
    return web.redirect(with_saved(back_to(form) or f"/t/{table}", record_id), "Saved.")


@router.post("/{table}/{record_id:int}/archive")
def record_archive(
    table: str, record_id: int, web: Web = Depends(signed_in), form: FormData = Depends(form_of)
) -> Response:
    spec_of(web, table, "D")
    restore = form.get("restore") == "1"
    web.repo.archive(table, record_id, int(str(form.get("version", "0")) or 0) or None, restore=restore)
    if restore:
        return web.redirect(f"/t/{table}/{record_id}", "Restored.")
    return web.redirect(f"/t/{table}", "Archived. You can find it under Archived.")


def action_of(web: Web, table: str, code: str) -> tuple[Table, Action]:
    spec = spec_of(web, table)
    action = spec.action(code)
    if action is None or action.run is None:
        raise NotFound("This action does not exist.")
    if not allowed(web, spec, action):
        raise Forbidden("You cannot run this action.")
    return spec, action


def action_page(
    web: Web, spec: Table, action: Action, record: dict[str, Any] | None, errors: dict[str, str] | None = None
) -> Response:
    ctx = ActionContext(web.repo, spec, action, record, settings=web.settings)
    path = trail.for_record(web, spec, record) if record else trail.for_list(web, spec, {})[0]
    return web.render(
        "tables/action.html",
        trail=[*path, trail.Crumb(action.title, str(web.request.url.path), "action")],
        spec=spec,
        action=action,
        record=record,
        title=web.repo.label(spec.name, record) if record else spec.title,
        reason=blocked(ctx) if record else None,
        errors=errors or {},
        general=[m for k, m in (errors or {}).items() if k != "file" and k not in {f.name for f in action.inputs}],
        values={f.name: (record or {}).get(f.name, f.default) for f in action.inputs},
    )


def run(web: Web, spec: Table, action: Action, record: dict[str, Any] | None, form: FormData) -> Response:
    inputs, errors = {}, {}
    for f in action.inputs:
        try:
            inputs[f.name] = coerce(f, form.get(f.name))
        except ValueError as exc:
            errors[f.name] = str(exc)
        if f.required and inputs.get(f.name) is None and f.name not in errors:
            errors[f.name] = "Required."
    upload = form.get("file")
    content = None
    if action.upload:
        if not isinstance(upload, UploadFile) or not upload.filename:
            errors["file"] = "Choose a file."
        else:
            content = upload.file.read()
    if errors:
        return action_page(web, spec, action, record, errors)
    ctx = ActionContext(web.repo, spec, action, record, inputs, content, web.settings)
    if reason := blocked(ctx):
        raise Forbidden(reason)
    try:
        with web.conn.begin_nested():
            message = action.run(ctx) if action.run else None
    except Invalid as exc:
        return action_page(web, spec, action, record, exc.errors)
    if record and action.after == "record":
        return web.redirect(f"/t/{spec.name}/{record['id']}", message or "Done.")
    return web.redirect(f"/t/{spec.name}", message or "Done.")


@router.get("/{table}/actions/{code}")
def table_action_page(table: str, code: str, web: Web = Depends(signed_in)) -> Response:
    spec, action = action_of(web, table, code)
    return action_page(web, spec, action, None)


@router.post("/{table}/actions/{code}")
def table_action(table: str, code: str, web: Web = Depends(signed_in), form: FormData = Depends(form_of)) -> Response:
    spec, action = action_of(web, table, code)
    return run(web, spec, action, None, form)


@router.get("/{table}/{record_id:int}/actions/{code}")
def record_action_page(table: str, record_id: int, code: str, web: Web = Depends(signed_in)) -> Response:
    spec, action = action_of(web, table, code)
    return action_page(web, spec, action, web.repo.require(table, record_id))


@router.post("/{table}/{record_id:int}/actions/{code}")
def record_action(
    table: str, record_id: int, code: str, web: Web = Depends(signed_in), form: FormData = Depends(form_of)
) -> Response:
    spec, action = action_of(web, table, code)
    return run(web, spec, action, web.repo.require(table, record_id), form)
