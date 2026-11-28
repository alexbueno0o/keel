import io

import sqlalchemy as sa
from openpyxl import load_workbook

from tests.conftest import post


def ids(kit, table: str, **where: object) -> list[int]:
    t = kit.registry.table(table)
    with kit.engine.connect() as conn:
        return list(
            conn.execute(sa.select(t.c.id).where(*(t.c[k] == v for k, v in where.items())).order_by(t.c.id)).scalars()
        )


def test_lists_search_filter_sort_and_page(kit) -> None:
    client = kit.client("admin@keel.dev")
    page = client.get("/t/fc_customers?q=north")
    assert "Northwind Motors" in page.text and "Halvard" not in page.text
    rows = client.get("/t/fc_programs?sort=-code&page=2", headers={"HX-Request": "true", "HX-Target": "rows"})
    assert rows.status_code == 200 and "<html" not in rows.text and "page 2 of" in rows.text
    campaign = ids(kit, "fc_campaigns", name="Budget 2027")[0]
    filtered = client.get(f"/t/fc_programs?f.campaign_id={campaign}")
    assert "Campaign: <strong>Budget 2027</strong>" in filtered.text


def test_create_from_the_form_and_validation_messages(kit) -> None:
    client = kit.client("planner@keel.dev")
    bad = post(client, "/t/fc_releases/new", {"name": "", "first_year": "2030", "last_year": "2027"})
    assert bad.status_code == 422 and "Required." in bad.text and "before the first one" not in bad.text
    good = post(
        client, "/t/fc_releases/new", {"name": "Market outlook 2027 Q1", "first_year": "2027", "last_year": "2036"}
    )
    assert good.status_code == 303 and good.headers["location"].startswith("/t/fc_releases?saved=")
    another = post(client, "/t/fc_regions/new", {"name": "Antarctica", "after": "new"})
    assert another.headers["location"] == "/t/fc_regions/new"


def test_new_records_take_defaults_from_the_filters(kit) -> None:
    client = kit.client("admin@keel.dev")
    sprint = ids(kit, "dv_sprints")[0]
    page = client.get(f"/t/dv_items/new?f.sprint_id={sprint}")
    assert f'name="sprint_id" value="{sprint}"' in page.text


def test_edits_with_a_stale_version_are_refused(kit) -> None:
    client = kit.client("admin@keel.dev")
    region = ids(kit, "fc_regions", name="Japan & Korea")[0]
    assert post(client, f"/t/fc_regions/{region}", {"name": "Japan and Korea", "version": "1"}).status_code == 303
    stale = post(client, f"/t/fc_regions/{region}", {"name": "Japan / Korea", "version": "1"})
    assert stale.status_code == 409 and "Someone else saved" in stale.text


def test_saving_returns_to_where_the_person_came_from(kit) -> None:
    client = kit.client("admin@keel.dev")
    region = ids(kit, "fc_regions", name="Europe")[0]
    response = post(client, f"/t/fc_regions/{region}", {"name": "Europe", "back": "/forecast"})
    assert response.headers["location"] == "/forecast"
    response = post(client, f"/t/fc_regions/{region}", {"name": "Europe", "back": "https://evil.example"})
    assert response.headers["location"].startswith("/t/fc_regions")


def test_archive_and_restore(kit) -> None:
    client = kit.client("admin@keel.dev")
    customer = ids(kit, "fc_customers", name="Lumen Electric")[0]
    assert post(client, f"/t/fc_customers/{customer}/archive", {}).headers["location"] == "/t/fc_customers"
    assert "Lumen Electric" not in client.get("/t/fc_customers").text
    assert "Lumen Electric" in client.get("/t/fc_customers?archived=1").text
    post(client, f"/t/fc_customers/{customer}/archive", {"restore": "1"})
    assert "Lumen Electric" in client.get("/t/fc_customers").text


def test_record_page_shows_related_history_and_actions(kit) -> None:
    client = kit.client("planner@keel.dev")
    campaign = ids(kit, "fc_campaigns", name="Budget 2027")[0]
    page = client.get(f"/t/fc_campaigns/{campaign}").text
    assert "Related" in page and "Programs" in page and "History" in page
    assert "Change the deadline" in page and "Open the grid" in page
    assert 'disabled title="The campaign is already open."' in page


def test_people_without_access_get_a_clear_answer(kit) -> None:
    client = kit.client("vera@keel.dev")
    assert client.get("/t/iam_users").status_code == 403
    assert client.get("/t/nonexistent").status_code == 404
    assert client.get("/t/fc_customers/new").status_code == 403
    assert 'data-shortcut="n"' not in client.get("/t/fc_customers").text


def test_exports(kit) -> None:
    client = kit.client("vera@keel.dev")
    csv = client.get("/t/fc_customers/export.csv")
    assert csv.headers["content-type"].startswith("text/csv") and "Northwind Motors" in csv.content.decode("utf-8-sig")
    xlsx = client.get("/t/fc_campaigns/export.xlsx")
    sheet = load_workbook(io.BytesIO(xlsx.content)).active
    header = [c.value for c in sheet[1]]
    assert "Baseline release" in header and sheet.max_row == 3
    assert "Market outlook" in str(sheet.cell(2, header.index("Baseline release") + 1).value)


def test_reference_options_are_json_and_scoped(kit) -> None:
    client = kit.client("nora@keel.dev")
    assert client.get("/t/fc_campaigns/options").json() == [
        {"id": ids(kit, "fc_campaigns", name="Budget 2027")[0], "label": "Budget 2027"}
    ]


def test_record_actions_run_with_inputs(kit) -> None:
    client = kit.client("planner@keel.dev")
    campaign = ids(kit, "fc_campaigns", name="Budget 2026")[0]
    bad = post(client, f"/t/fc_campaigns/{campaign}/actions/extend", {"deadline": "2001-01-01"})
    assert bad.status_code == 200 and "Choose today or a later day." in bad.text
    assert post(client, f"/t/fc_campaigns/{campaign}/actions/extend", {"deadline": "2099-01-01"}).status_code == 303
    assert client.get(f"/t/fc_campaigns/{campaign}").text.count("2099-01-01") >= 1


def test_actions_need_permission(kit) -> None:
    client = kit.client("vera@keel.dev")
    campaign = ids(kit, "fc_campaigns", name="Budget 2027")[0]
    assert post(client, f"/t/fc_campaigns/{campaign}/actions/close").status_code == 403


def test_palette_lists_what_the_person_can_open(kit) -> None:
    titles = {i["title"] for i in kit.client("nora@keel.dev").get("/palette.json").json()}
    assert {"Programs", "Campaigns overview", "My account"} <= titles
    assert "Users" not in titles and "Releases" not in titles and "New campaign" not in titles


def test_home_shows_apps_and_pending_requests(kit) -> None:
    page = kit.client("admin@keel.dev").get("/").text
    assert "Forecast" in page and "Delivery" in page and "waiting for access" in page
    assert "waiting for access" not in kit.client("nora@keel.dev").get("/").text


def test_people_with_a_single_app_go_straight_to_it(kit) -> None:
    response = kit.client("vera@keel.dev").get("/", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/forecast"


def test_one_menu_item_is_current(kit) -> None:
    import re

    client = kit.client("planner@keel.dev")
    current = lambda url: re.findall(r'<li><a href="([^"]+)" aria-current="page">', client.get(url).text)  # noqa: E731
    # the app switcher marks the app; the menu marks at most one item
    assert current("/forecast") == ["/forecast", "/forecast"]
    assert current("/forecast/campaigns/1") == ["/forecast"]
    assert current("/t/fc_campaigns/1") == ["/forecast", "/t/fc_campaigns"]
