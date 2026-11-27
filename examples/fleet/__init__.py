"""The Fleet app from docs/writing-an-app.md, kept here so the tests prove it works."""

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
