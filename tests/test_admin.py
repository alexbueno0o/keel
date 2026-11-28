import sqlalchemy as sa

from keel import App, Table, integer, text
from keel.core import app as core
from keel.db import connect
from keel.installer import Installer
from keel.registry import Registry
from tests.conftest import post


def scalar(kit, sql: str, **params: object) -> object:
    with kit.engine.connect() as conn:
        return conn.execute(sa.text(sql), params).scalar()


def test_matrix_toggles_letters(kit) -> None:
    client = kit.client("admin@keel.dev")
    role = scalar(kit, "select id from iam_roles where name = 'Viewer'")
    table = scalar(kit, "select id from sys_tables where name = 'fc_releases'")
    assert "Permission matrix" in client.get("/admin/matrix?app=forecast").text
    cell = post(
        client, "/admin/matrix", {"role_id": role, "table_id": table, "op": "R"}, headers={"HX-Request": "true"}
    )
    assert cell.status_code == 200 and 'class="op on"' in cell.text
    assert (
        scalar(kit, "select operations from iam_permissions where role_id = :r and table_id = :t", r=role, t=table)
        == "R"
    )
    post(client, "/admin/matrix", {"role_id": role, "table_id": table, "op": "R"})
    assert scalar(
        kit, "select archived from iam_permissions where role_id = :r and table_id = :t", r=role, t=table
    ) in (True, 1)
    post(client, "/admin/matrix", {"role_id": role, "table_id": table, "op": "E"})
    assert (
        scalar(
            kit,
            "select operations from iam_permissions where role_id = :r and table_id = :t and archived = :a",
            r=role,
            t=table,
            a=False,
        )
        == "E"
    )


def test_permission_rows_are_validated(kit) -> None:
    client = kit.client("admin@keel.dev")
    role = scalar(kit, "select id from iam_roles where name = 'Team member'")
    table = scalar(kit, "select id from sys_tables where name = 'fc_customers'")
    bad = post(
        client,
        "/t/iam_permissions/new",
        {"role_id": role, "table_id": table, "operations": "RX", "hidden_fields": "nope"},
    )
    assert bad.status_code == 422 and "Use only the letters" in bad.text


def test_conditions_are_validated(kit) -> None:
    client = kit.client("admin@keel.dev")
    scope = scalar(kit, "select id from iam_scopes where name = 'South America'")
    field = scalar(
        kit,
        "select f.id from sys_fields f join sys_tables t on t.id = f.table_id "
        "where t.name = 'fc_programs' and f.name = 'customer_id'",
    )
    bad = post(client, "/t/iam_conditions/new", {"scope_id": scope, "field_id": field, "operator": "=", "value": "abc"})
    assert bad.status_code == 422 and "Not a valid value" in bad.text


def test_explain_access(kit) -> None:
    nora = scalar(kit, "select id from iam_users where email = 'nora@keel.dev'")
    page = kit.client("admin@keel.dev").get(f"/admin/explain?user={nora}&table=fc_programs").text
    assert (
        "Northwind Motors, Halvard Automotive" in page
        and "rows visible" in page
        and "fc_programs.customer_id IN" in page
    )
    assert kit.client("vera@keel.dev").get(f"/admin/explain?user={nora}").status_code == 403


def test_hidden_fields_disappear_everywhere(kit) -> None:
    client = kit.client("admin@keel.dev")
    with kit.engine.begin() as conn:
        p, r, t = (kit.registry.table(n) for n in ("iam_permissions", "iam_roles", "sys_tables"))
        role = conn.execute(sa.select(r.c.id).where(r.c.name == "Viewer")).scalar()
        table = conn.execute(sa.select(t.c.id).where(t.c.name == "fc_customers")).scalar()
        conn.execute(p.update().where(p.c.role_id == role, p.c.table_id == table).values(hidden_fields="group_name"))
    vera = kit.client("vera@keel.dev")
    assert 'data-sort="group_name"' not in vera.get("/t/fc_customers").text
    assert "Group" not in vera.get("/t/fc_customers/export.csv").content.decode("utf-8-sig").splitlines()[0].split(",")
    assert 'data-sort="group_name"' in client.get("/t/fc_customers").text


def test_health_page_and_repair(kit) -> None:
    client = kit.client("admin@keel.dev")
    page = client.get("/admin/system").text
    assert "Nothing to repair" in page and "Slowest pages" in page
    assert post(client, "/admin/system/repair").headers["location"] == "/admin/system"
    assert post(kit.client("vera@keel.dev"), "/admin/system/repair").status_code == 403


def test_user_actions(kit) -> None:
    client = kit.client("admin@keel.dev")
    sam = scalar(kit, "select id from iam_users where email = 'sam@keel.dev'")
    assert post(client, f"/t/iam_users/{sam}/actions/invite").status_code == 303
    assert scalar(kit, "select count(*) from sys_outbox where recipient = 'sam@keel.dev'") >= 1
    assert post(client, f"/t/iam_users/{sam}/actions/unlock").status_code == 303
    assert post(client, f"/t/iam_users/{sam}/actions/sign_out").status_code == 303
    assert "password_hash" not in client.get(f"/t/iam_users/{sam}").text


def test_menus_come_from_the_database(kit) -> None:
    with kit.engine.begin() as conn:
        conn.execute(sa.text("update sys_menu_items set name = 'Everything planned' where target = '/forecast'"))
    assert "Everything planned" in kit.client("planner@keel.dev").get("/forecast").text


def test_installing_twice_changes_nothing(kit) -> None:
    assert [s for s in kit.installer.plan() if s.kind != "warning"] == []
    report = kit.installer.apply()
    assert report.steps == [] and report.notes == []


def test_repair_adds_missing_columns_and_uninstall_drops_an_app(tmp_path) -> None:
    url = f"sqlite:///{tmp_path / 'repair.db'}"
    old = App("crm", "CRM", [Table("crm_leads", "Leads", [text("name", required=True)])])
    engine = connect(url)
    Installer(engine, Registry([core, old])).apply(
        admin_email="root@example.com", admin_password="a long admin password"
    )
    new = App(
        "crm", "CRM", [Table("crm_leads", "Leads", [text("name", required=True), integer("score", required=True)])]
    )
    installer = Installer(engine, Registry([core, new]))
    steps = installer.plan()
    assert [(s.kind, s.detail) for s in steps] == [("add", "Add column crm_leads.score")]
    installer.apply()
    assert "score" in {c["name"] for c in sa.inspect(engine).get_columns("crm_leads")}
    assert installer.check() == []
    notes = installer.uninstall("crm")
    assert "Dropped crm_leads" in notes and "crm_leads" not in sa.inspect(engine).get_table_names()


def test_superuser_is_created_once(tmp_path) -> None:
    engine = connect(f"sqlite:///{tmp_path / 'admin.db'}")
    installer = Installer(engine, Registry([core]))
    report = installer.apply(admin_email="root@example.com")
    assert report.password and len(report.password) >= 12
    assert installer.apply(admin_email="other@example.com").password is None
