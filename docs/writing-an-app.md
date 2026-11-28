# Write an app

A complete example: a small **Fleet** app to track company vehicles and who has them. It takes one Python package and about sixty lines.

## 1. Declare the tables

```python
# fleet/__init__.py
from keel import Action, App, Menu, Role, Scope, Table, Through, boolean, choice, date, integer, ref, text
from keel.context import ActionContext, SaveContext


def check_dates(ctx: SaveContext) -> None:
    if ctx.value("returned_on") and ctx.value("returned_on") < ctx.value("taken_on"):
        ctx.fail("returned_on", "It cannot come back before it left.")


def give_back(ctx: ActionContext) -> str:
    ctx.repo.update("fl_bookings", ctx.id, {"returned_on": ctx.inputs["day"]})
    return "Returned."


tables = [
    Table(
        "fl_vehicles",
        "Vehicles",
        [
            text("plate", required=True, unique=True, length=12),
            text("model", required=True),
            choice("fuel", ("petrol", "diesel", "electric")),
            integer("km", minimum=0),
            ref("site_id", "fl_sites", title="Site", required=True),
            boolean("in_service", default=True),
        ],
        record_name=("plate", "model"),
    ),
    Table("fl_sites", "Sites", [text("name", required=True, unique=True)]),
    Table(
        "fl_bookings",
        "Bookings",
        [
            ref("vehicle_id", "fl_vehicles", required=True),
            ref("driver_id", "iam_users", title="Driver", required=True),
            date("taken_on", required=True),
            date("returned_on"),
        ],
        record_name=("vehicle_id", "taken_on"),
        inherit=(Through("vehicle_id"),),
        before_save=check_dates,
        actions=(Action("return", "Give it back", run=give_back, inputs=(date("day", required=True),)),),
    ),
]

app = App(
    "fleet",
    "Fleet",
    tables,
    description="Company vehicles and who has them",
    roles=(
        Role("Fleet manager", {"fl_vehicles": "CRUDE", "fl_sites": "CRUD", "fl_bookings": "CRUDEA"}),
        Role(
            "Driver",
            {"fl_vehicles": "R", "fl_sites": "R", "fl_bookings": "CRA"},
            scopes=(Scope("My bookings", (("fl_bookings.driver_id", "=", "{me}"),)),),
        ),
    ),
    menus=(Menu("Fleet", ("fl_vehicles", "fl_bookings", "fl_sites")),),
)
```

## 2. Install it

```bash
export KEEL_APPS=forecast,delivery,fleet
keel install
keel serve
```

The installer creates the three tables, registers them in the catalog, creates both roles with their permissions and the *My bookings* scope, and adds the menu. Open **Administration → Assignments** to give people a scope.

## 3. What you get without writing more

- Lists with a filter in every column header (`>100`, `2026-03`, a name or `#12` for references), sorting by clicking a header, paging at the top and exports of what is on screen.
- Record pages with a searchable dropdown for sites and drivers, help texts, grouped fields and *Duplicate*.
- *Linked records* on every vehicle: its bookings, with a button to add one already linked.
- A path that follows the tree: a booking shows *Home › Fleet › Vehicles › the vehicle › Bookings › the booking*, because bookings hang from their vehicle. Declare `parent="vehicle_id"` when the first required reference is not the right one, or `parent=""` for a table that stands on its own.
- The *Give it back* action with a date input, on each booking.
- Drivers only see their own bookings, because of `{me}`, and nobody can book for someone else and then lose sight of the record: the write would land outside their scope and is refused.
- History on every record and an entry in the audit trail for each change.

## 4. When you need a custom screen

Add a FastAPI router and templates to the app. Pages receive the same `Web` context as the universal screens: the transaction, the person, a repository that already applies their scopes, and `render` with the shared layout.

```python
from fastapi import APIRouter, Depends
from keel.web import trail
from keel.web.kernel import Web, signed_in

router = APIRouter(prefix="/fleet")


@router.get("")
def overview(web: Web = Depends(signed_in)):
    web.need("fl_vehicles")
    vehicles = web.repo.page("fl_vehicles", filters={"in_service": "1"}, size=200).rows
    return web.render("fleet/overview.html", trail=trail.app_home(web, "fleet"), vehicles=vehicles)
```

The template uses the same head as every other page, so the buttons sit where people expect them:

```html
{% extends "base.html" %}
{% from "macros.html" import head, icon %}
{% block content %}
{% call head('app', 'Fleet', 'Vehicles in service and who has them today.') %}
  <a class="button primary" href="/t/fl_bookings/new">{{ icon('plus') }}Book</a>
{% endcall %}
...
{% endblock %}
```

Then set `router=router`, `templates=...`, `home="/fleet"` and `screens={"/fleet": ("Overview", "fl_vehicles")}` on the `App`. A screen that belongs to a record, such as a planner for one vehicle, takes `trail.view(web, "fl_vehicles", "Planner", url, vehicle)` and is reached from an `Action` with `view=`, so the list stays the first screen of every table. Give the app a `logo` (SVG paths on a 32 × 32 grid), a `stylesheet` and a `favicon.svg` in its static folder and its pages wear them. Forecast is a larger example, with a keyboard grid, bulk actions and metrics; Ferry, a separate repository, is a whole product built this way.

## Checklist

- Prefix every table with the app's code.
- Give each table a `record_name` that a person would recognise in a dropdown.
- Put rules in `before_save`, not in the screens, so they apply everywhere.
- Declare `inherit` on child tables so scopes flow without repeating conditions.
- Write tests through `Repo` and through HTTP; `tests/conftest.py` shows how to install a demo database and sign in as anyone.
