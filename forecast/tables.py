"""The data of a forecast campaign.

A release is a market forecast: production lines with a volume per year. A campaign copies one
release so that the sales team can review it line by line and change the volumes they know better.
"""

from __future__ import annotations

from forecast import campaigns, releases
from keel import Action, Has, Table, Through, boolean, choice, date, integer, longtext, ref, text

PLACE = "Product and place"
LIFE = "Life cycle"


def line_fields() -> list:
    """Fields shared by a release line and a campaign program."""
    return [
        text("code", required=True, length=40, group=PLACE, help="Identifier of the production line in the release"),
        ref("customer_id", "fc_customers", required=True, title="Customer", group=PLACE),
        ref("region_id", "fc_regions", required=True, title="Region", group=PLACE),
        text("country", group=PLACE),
        text("plant", group=PLACE),
        text("brand", group=PLACE),
        text("nameplate", required=True, group=PLACE),
        text("platform", group=PLACE),
        date("sop", title="Start of production", group=LIFE),
        date("eop", title="End of production", group=LIFE),
    ]


tables = [
    Table(
        "fc_customers",
        "Customers",
        [text("name", required=True, unique=True), text("group_name", title="Group")],
        description="Vehicle makers the forecasts are about",
        order_by=("name",),
    ),
    Table(
        "fc_regions",
        "Regions",
        [text("name", required=True, unique=True)],
        description="Where vehicles are produced",
        order_by=("name",),
    ),
    Table(
        "fc_releases",
        "Releases",
        [
            text("name", required=True, unique=True),
            date("published_on"),
            integer("first_year", required=True, minimum=2000, maximum=2100),
            integer("last_year", required=True, minimum=2000, maximum=2100),
            text("source", help="Who publishes this forecast"),
            longtext("notes"),
        ],
        description="Market forecasts a campaign can start from",
        list_columns=("name", "published_on", "first_year", "last_year", "source"),
        order_by=("-published_on",),
        before_save=releases.check_years,
        actions=(
            Action(
                "import",
                "Import lines from CSV",
                run=releases.import_csv,
                upload="CSV file with one line per row and one column per year",
                help="Adds or replaces the lines of this release. New customers and regions are created.",
            ),
            Action("sample", "Sample CSV", on="table", view="/forecast/releases/sample.csv", operation="R"),
        ),
    ),
    Table(
        "fc_lines",
        "Release lines",
        [ref("release_id", "fc_releases", required=True, title="Release", group=PLACE), *line_fields()],
        description="Production lines of a release",
        record_name=("code", "nameplate"),
        list_columns=("release_id", "code", "customer_id", "region_id", "nameplate", "platform", "sop", "eop"),
        search=("code", "nameplate", "brand", "platform", "plant", "country"),
        unique_together=(("release_id", "code"),),
        order_by=("release_id", "code"),
    ),
    Table(
        "fc_line_volumes",
        "Release volumes",
        [ref("line_id", "fc_lines", required=True, title="Line"), integer("year", required=True), integer("volume")],
        record_name=("line_id", "year"),
        unique_together=(("line_id", "year"),),
        order_by=("line_id", "year"),
    ),
    Table(
        "fc_campaigns",
        "Campaigns",
        [
            text("name", required=True, unique=True),
            ref("release_id", "fc_releases", required=True, title="Baseline release", readonly_on_update=True),
            integer("first_year", required=True, readonly_on_update=True, minimum=2000, maximum=2100),
            integer("last_year", required=True, readonly_on_update=True, minimum=2000, maximum=2100),
            date("deadline", required=True, help="Last day the sales team can change volumes"),
            choice("status", ("open", "closed"), required=True, default="open", readonly=True),
            ref("owner_id", "iam_users", title="Owner", fill="user"),
            longtext("notes"),
        ],
        description="A review of one release by the sales team, with a deadline",
        list_columns=("name", "release_id", "first_year", "last_year", "deadline", "status", "owner_id"),
        order_by=("-deadline",),
        parent="",
        inherit=(Has("fc_programs", "campaign_id"),),
        new_view="/forecast/campaigns/new",
        before_save=releases.check_years,
        actions=(
            Action("grid", "Open the grid", view="/forecast/campaigns/{id}", operation="R"),
            Action("metrics", "Metrics", view="/forecast/campaigns/{id}/metrics", operation="R"),
            Action(
                "close",
                "Close",
                run=campaigns.close,
                checks=(campaigns.is_open,),
                confirm="Close this campaign? Nobody can change its volumes until it is reopened.",
                help="Freezes every volume of the campaign",
            ),
            Action(
                "reopen",
                "Reopen",
                run=campaigns.reopen,
                checks=(campaigns.is_closed,),
                help="Lets the sales team edit again",
            ),
            Action(
                "extend",
                "Change the deadline",
                run=campaigns.extend,
                inputs=(date("deadline", required=True, title="New deadline"),),
                help="Today or later. Reopen the campaign too if it is closed.",
            ),
            Action(
                "purge",
                "Delete with all its data",
                run=campaigns.purge,
                checks=(campaigns.untouched,),
                confirm="Delete this campaign with every program, volume and comment? This cannot be undone.",
                help="Undoes a campaign created by mistake, while nobody has worked on it yet",
                danger=True,
                after="list",
            ),
        ),
    ),
    Table(
        "fc_programs",
        "Programs",
        [
            ref("campaign_id", "fc_campaigns", required=True, title="Campaign", readonly_on_update=True, group=PLACE),
            ref("line_id", "fc_lines", title="Release line", readonly=True, group=PLACE),
            *line_fields(),
            boolean("reviewed", readonly=True, group="Review"),
            ref("reviewed_by", "iam_users", readonly=True, group="Review"),
            date("reviewed_on", readonly=True, group="Review"),
        ],
        description="The lines of a campaign, each with its volumes",
        record_name=("code", "nameplate"),
        list_columns=("campaign_id", "code", "customer_id", "region_id", "nameplate", "sop", "eop", "reviewed"),
        search=("code", "nameplate", "brand", "platform", "plant", "country"),
        unique_together=(("campaign_id", "code"),),
        order_by=("campaign_id", "code"),
        inherit=(Through("campaign_id"),),
        before_save=campaigns.check_program,
        after_save=campaigns.after_program,
        actions=(Action("grid", "Open in the grid", view="/forecast/programs/{id}/grid", operation="R"),),
    ),
    Table(
        "fc_volumes",
        "Volumes",
        [
            ref("program_id", "fc_programs", required=True, title="Program", readonly=True),
            integer("year", required=True, readonly=True),
            integer("volume", minimum=0, maximum=10_000_000),
            integer("base_volume", title="Baseline", readonly=True),
        ],
        description="One program in one year",
        record_name=("program_id", "year"),
        unique_together=(("program_id", "year"),),
        order_by=("program_id", "year"),
        inherit=(Through("program_id"),),
        creatable=False,
        before_save=campaigns.check_volume,
    ),
    Table(
        "fc_comments",
        "Comments",
        [
            ref("volume_id", "fc_volumes", required=True, title="Volume"),
            longtext("body", required=True, title="Comment"),
            ref("author_id", "iam_users", title="Author", fill="user"),
        ],
        description="Why a volume is what it is",
        record_name=("volume_id",),
        list_columns=("volume_id", "body", "author_id", "created_at"),
        inherit=(Through("volume_id"),),
        editable=False,
    ),
    Table(
        "fc_events",
        "Campaign log",
        [
            ref("campaign_id", "fc_campaigns", required=True, title="Campaign"),
            ref("program_id", "fc_programs", title="Program"),
            integer("year"),
            text("code", required=True, length=30),
            integer("old_value"),
            integer("new_value"),
        ],
        description="Every change of every campaign, cell by cell",
        record_name=("code", "year"),
        list_columns=(
            "created_at",
            "created_by",
            "campaign_id",
            "program_id",
            "year",
            "code",
            "old_value",
            "new_value",
        ),
        search=("code",),
        inherit=(Through("program_id"), Through("campaign_id")),
        creatable=False,
        editable=False,
    ),
]
