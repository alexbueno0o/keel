import io
from datetime import date, timedelta

import pytest
import sqlalchemy as sa
from openpyxl import load_workbook

from forecast import campaigns
from forecast.market import curve, lines
from forecast.releases import parse, to_csv
from keel.errors import Invalid
from tests.conftest import post


def one(kit, sql: str, **params: object) -> object:
    with kit.engine.connect() as conn:
        return conn.execute(sa.text(sql), params).scalar()


def campaign_id(kit, name: str = "Budget 2027") -> int:
    return one(kit, "select id from fc_campaigns where name = :n", n=name)


def nora_cell(kit) -> int:
    return one(
        kit,
        "select v.id from fc_volumes v join fc_programs p on p.id = v.program_id "
        "join fc_customers c on c.id = p.customer_id "
        "where p.campaign_id = :c and c.name = 'Northwind Motors' and v.volume > 0 order by v.id",
        c=campaign_id(kit),
    )


def test_the_market_is_deterministic_and_shaped() -> None:
    assert [ln.code for ln in lines(count=5)] == [ln.code for ln in lines(count=5)]
    sop, eop = date(2027, 1, 1), date(2034, 6, 1)
    volumes = [curve(y, sop, eop, 100_000) for y in range(2025, 2036)]
    assert volumes[0] == 0 and volumes[-1] == 0 and max(volumes) == 100_000


def test_csv_round_trip_and_errors() -> None:
    text = to_csv(lines(count=3), range(2027, 2030))
    parsed, years = parse(text.encode())
    assert years == [2027, 2028, 2029] and len(parsed) == 3
    with pytest.raises(Invalid, match="attention") as caught:
        parse(b"code,customer\nA,B\n")
    assert "Missing columns" in caught.value.errors["file"]
    with pytest.raises(Invalid) as caught:
        parse(b"code,customer,region,nameplate,2027\nA,B,C,D,lots\n")
    assert "Rows that could not be read: 2" in caught.value.errors["file"]


def test_a_new_campaign_copies_its_release(kit, repo_of) -> None:
    repo = repo_of("planner@keel.dev")
    release = one(kit, "select id from fc_releases where name = 'Market outlook 2026 Q3'")
    new = campaigns.create(
        repo,
        {"name": "Budget 2028", "release_id": release, "first_year": 2028, "last_year": 2030, "deadline": date.today()},
    )
    programs = repo.page("fc_programs", filters={"campaign_id": str(new)}, size=500)
    assert programs.total == 140
    volumes = repo.page("fc_volumes", filters={"program_id": str(programs.rows[0]["id"])}).rows
    assert sorted(v["year"] for v in volumes) == [2028, 2029, 2030]
    assert all(v["volume"] == v["base_volume"] for v in volumes)


def test_the_grid_only_shows_the_scope(kit) -> None:
    page = kit.client("sam@keel.dev").get(f"/forecast/campaigns/{campaign_id(kit)}").text
    assert "South America" in page and "Greater China" not in page.split("<tbody>")[1]
    assert kit.client("nora@keel.dev").get(f"/forecast/campaigns/{campaign_id(kit, 'Budget 2026')}").status_code == 404


def test_editing_a_cell_logs_and_audits(kit) -> None:
    client = kit.client("nora@keel.dev")
    cell = nora_cell(kit)
    response = post(client, f"/forecast/volumes/{cell}", {"volume": "123456"})
    assert response.status_code == 200 and response.json()["volume"] == 123456
    assert one(kit, "select new_value from fc_events where code = 'VOLUME_EDIT' order by id desc") == 123456
    assert one(kit, "select count(*) from aud_events where table_name = 'fc_volumes' and record_id = :c", c=cell) >= 1
    bad = post(client, f"/forecast/volumes/{cell}", {"volume": "-5"})
    assert bad.status_code == 422 and "At least 0" in bad.json()["error"]


def test_sales_cannot_touch_other_customers(kit) -> None:
    foreign = one(
        kit,
        "select v.id from fc_volumes v join fc_programs p on p.id = v.program_id "
        "join fc_customers c on c.id = p.customer_id "
        "where p.campaign_id = :c and c.name = 'Kestrel Cars'",
        c=campaign_id(kit),
    )
    assert post(kit.client("nora@keel.dev"), f"/forecast/volumes/{foreign}", {"volume": "1"}).status_code == 404


def test_the_deadline_stops_sales_but_not_planners(kit) -> None:
    c = campaign_id(kit)
    table = kit.registry.table("fc_campaigns")
    with kit.engine.begin() as conn:
        conn.execute(table.update().where(table.c.id == c).values(deadline=date.today() - timedelta(days=1)))
    cell = nora_cell(kit)
    blocked = post(kit.client("nora@keel.dev"), f"/forecast/volumes/{cell}", {"volume": "1000"})
    assert blocked.status_code == 422 and "deadline" in blocked.json()["error"]
    assert post(kit.client("planner@keel.dev"), f"/forecast/volumes/{cell}", {"volume": "1000"}).status_code == 200
    with kit.engine.begin() as conn:
        conn.execute(table.update().where(table.c.id == c).values(deadline=date.today() + timedelta(days=12)))


def test_bulk_operations(kit) -> None:
    client = kit.client("nora@keel.dev")
    c = campaign_id(kit)
    program = one(kit, "select program_id from fc_volumes where id = :v", v=nora_cell(kit))
    before = one(kit, "select sum(volume) from fc_volumes where program_id = :p", p=program)
    response = post(
        client, f"/forecast/campaigns/{c}/bulk", {"op": "percent", "percent": "10", "program": str(program)}
    )
    assert response.status_code == 303
    after = one(kit, "select sum(volume) from fc_volumes where program_id = :p", p=program)
    assert int(after) == pytest.approx(int(before) * 1.1, rel=0.01)
    post(client, f"/forecast/campaigns/{c}/bulk", {"op": "restore", "program": str(program)})
    assert one(kit, "select count(*) from fc_volumes where program_id = :p and volume <> base_volume", p=program) == 0
    post(client, f"/forecast/campaigns/{c}/bulk", {"op": "review", "program": str(program)})
    assert one(kit, "select reviewed from fc_programs where id = :p", p=program) in (True, 1)
    assert (
        post(
            client, f"/forecast/campaigns/{c}/bulk", {"op": "percent", "percent": "abc", "program": str(program)}
        ).status_code
        == 303
    )


def test_copy_from_another_release(kit) -> None:
    client = kit.client("planner@keel.dev")
    c = campaign_id(kit)
    q2 = one(kit, "select id from fc_releases where name = 'Market outlook 2026 Q2'")
    program, code = (
        one(kit, f"select {col} from fc_programs where campaign_id = :c order by id", c=c) for col in ("id", "code")
    )
    post(
        client,
        f"/forecast/campaigns/{c}/bulk",
        {"op": "copy", "release_id": str(q2), "program": str(program), "from": "2030", "to": "2030"},
    )
    expected = one(
        kit,
        "select lv.volume from fc_line_volumes lv join fc_lines l on l.id = lv.line_id "
        "where l.release_id = :r and l.code = :code and lv.year = 2030",
        r=q2,
        code=code,
    )
    assert one(kit, "select volume from fc_volumes where program_id = :p and year = 2030", p=program) == expected


def test_comments(kit) -> None:
    client = kit.client("nora@keel.dev")
    cell = nora_cell(kit)
    data = post(client, f"/forecast/volumes/{cell}/comments", {"body": "Second shift confirmed."}).json()
    assert data["items"][-1]["body"] == "Second shift confirmed." and data["items"][-1]["author"] == "Nora North"
    assert post(client, f"/forecast/volumes/{cell}/comments", {"body": ""}).status_code == 422


def test_closing_freezes_the_campaign(kit) -> None:
    planner = kit.client("planner@keel.dev")
    c = campaign_id(kit)
    assert post(planner, f"/t/fc_campaigns/{c}/actions/close").status_code == 303
    assert kit.client("nora@keel.dev").get(f"/forecast/campaigns/{c}").status_code == 404, (
        "her scope covers open campaigns only"
    )
    blocked = post(planner, f"/forecast/volumes/{nora_cell(kit)}", {"volume": "5"})
    assert blocked.status_code == 422 and "closed" in blocked.json()["error"]
    assert post(planner, f"/t/fc_campaigns/{c}/actions/reopen").status_code == 303


def test_purge_only_while_untouched(kit) -> None:
    planner = kit.client("planner@keel.dev")
    assert "already worked" in planner.get(f"/t/fc_campaigns/{campaign_id(kit)}/actions/purge").text
    release = one(kit, "select id from fc_releases where name = 'Market outlook 2026 Q2'")
    response = post(
        planner,
        "/forecast/campaigns/new",
        {
            "name": "Mistake",
            "release_id": str(release),
            "first_year": "2027",
            "last_year": "2028",
            "deadline": "2099-01-01",
        },
    )
    new = int(response.headers["location"].rsplit("/", 1)[1])
    assert post(planner, f"/t/fc_campaigns/{new}/actions/purge").headers["location"] == "/t/fc_campaigns"
    assert one(kit, "select count(*) from fc_programs where campaign_id = :c", c=new) == 0


def test_new_campaign_form_validates(kit) -> None:
    response = post(
        kit.client("planner@keel.dev"),
        "/forecast/campaigns/new",
        {"name": "", "first_year": "2030", "last_year": "2027", "deadline": ""},
    )
    assert response.status_code == 422 and "Required." in response.text


def test_csv_import_action(kit) -> None:
    client = kit.client("planner@keel.dev")
    release = one(kit, "select id from fc_releases where name = 'Market outlook 2026 Q2'")
    batch = lines(count=4, seed=99)
    batch[0].customer = "Brand New Motors"
    content = to_csv(batch, range(2027, 2031))
    response = client.post(
        f"/t/fc_releases/{release}/actions/import",
        data={"csrf": client.cookies["keel_csrf"]},
        files={"file": ("release.csv", content.encode(), "text/csv")},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert one(kit, "select count(*) from fc_customers where name = 'Brand New Motors'") == 1
    assert one(kit, "select count(*) from fc_lines where release_id = :r", r=release) == 144
    empty = client.post(f"/t/fc_releases/{release}/actions/import", data={"csrf": client.cookies["keel_csrf"]})
    assert "Choose a file." in empty.text


def test_metrics_overview_and_exports(kit) -> None:
    client = kit.client("vera@keel.dev")
    c = campaign_id(kit)
    metrics = client.get(f"/forecast/campaigns/{c}/metrics").text
    assert "By customer" in metrics and "Who is working" in metrics and "Nora North" in metrics
    assert "Budget 2027" in client.get("/forecast").text
    xlsx = load_workbook(io.BytesIO(client.get(f"/forecast/campaigns/{c}/export.xlsx").content)).active
    assert xlsx.max_row == 141 and xlsx.cell(1, 1).value == "Code"
    assert client.get("/forecast/releases/sample.csv").status_code == 403, "viewers do not read releases"
    assert "code,customer,region" in kit.client("planner@keel.dev").get("/forecast/releases/sample.csv").text


def test_program_links_open_the_grid(kit) -> None:
    program = one(kit, "select id from fc_programs where campaign_id = :c order by id", c=campaign_id(kit))
    response = kit.client("planner@keel.dev").get(f"/forecast/programs/{program}/grid", follow_redirects=False)
    assert response.headers["location"].startswith(f"/forecast/campaigns/{campaign_id(kit)}?q=")
