"""Delivery: sprints and a board for the work on the apps themselves."""

from pathlib import Path

from delivery.board import router
from delivery.demo import load as demo
from delivery.tables import tables
from keel import App, Menu, Role

HERE = Path(__file__).parent
NAMES = [t.name for t in tables]

app = App(
    "delivery",
    "Delivery",
    tables,
    description="Sprints, a backlog and a board for the improvements of every app",
    roles=(
        Role("Product owner", {n: "CRUDEA" for n in NAMES}, "Plans the sprints and orders the backlog"),
        Role("Team member", {"dv_sprints": "RE", "dv_items": "CRUE"}, "Works on the items and moves them on the board"),
    ),
    menus=(Menu("Work", (("Board", "/delivery"), "dv_items", "dv_sprints")),),
    router=router,
    templates=str(HERE / "templates"),
    static=str(HERE / "static"),
    demo=demo,
    stylesheet="board.css",
    home="/delivery",
    screens={"/delivery": ("Board", "dv_items")},
)
