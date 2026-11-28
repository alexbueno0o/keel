"""Forecast: demand forecast campaigns, the reference app built on Keel."""

from pathlib import Path

from forecast.demo import load as demo
from forecast.pages import router
from forecast.tables import tables
from keel import App, Menu, Role, Scope

HERE = Path(__file__).parent
NAMES = [t.name for t in tables]
BASELINE = ("fc_releases", "fc_lines", "fc_line_volumes")
LINE_FIELDS = "code,customer_id,region_id,country,plant,brand,nameplate,platform"

app = App(
    "forecast",
    "Forecast",
    tables,
    description="Campaigns where the sales team reviews a market forecast line by line, before a deadline",
    roles=(
        Role(
            "Planner",
            {**{n: "CRUDEA" for n in NAMES}, "fc_events": "RE", "fc_comments": "CRDE"},
            "Imports releases and runs the campaigns",
        ),
        Role(
            "Sales manager",
            {
                "fc_customers": "R",
                "fc_regions": "R",
                "fc_campaigns": "RE",
                "fc_programs": "RUE",
                "fc_volumes": "RUE",
                "fc_comments": "CRE",
                "fc_events": "RE",
            },
            "Reviews the volumes of their customers or regions while a campaign is open",
            scopes=(Scope("Open campaigns", (("fc_campaigns.status", "=", "open"),)),),
            readonly={"fc_programs": LINE_FIELDS},
        ),
        Role("Viewer", {n: "RE" for n in NAMES if n not in BASELINE}, "Reads every campaign and changes nothing"),
    ),
    menus=(
        Menu("Campaigns", (("Overview", "/forecast"), "fc_campaigns", "fc_programs", "fc_comments", "fc_events")),
        Menu("Baseline", ("fc_releases", "fc_lines", "fc_customers", "fc_regions")),
    ),
    router=router,
    templates=str(HERE / "templates"),
    static=str(HERE / "static"),
    demo=demo,
    stylesheet="forecast.css",
    home="/forecast",
    accounts=(
        ("admin@keel.dev", "Ada Admin", "Superuser: sees and does everything"),
        ("planner@keel.dev", "Paul Planner", "Runs the campaigns for every customer"),
        ("nora@keel.dev", "Nora North", "Sales manager: Northwind and Halvard only"),
        ("sam@keel.dev", "Sam South", "Sales manager: South America only"),
        ("vera@keel.dev", "Vera Viewer", "Reads everything, changes nothing"),
    ),
    screens={
        "/forecast": ("Campaigns overview", "fc_campaigns"),
        "/forecast/campaigns/new": ("New campaign", "fc_campaigns:C"),
    },
)
