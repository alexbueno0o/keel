import json

import pytest
import sqlalchemy as sa

from keel.access import Principal
from keel.crud import Repo, coerce
from keel.errors import Conflict, Forbidden, Invalid, NotFound, OutOfScope
from keel.spec import Field


def first(repo: Repo, table: str, **filters: object) -> dict:
    return repo.page(table, filters={k: str(v) for k, v in filters.items()}, size=1).rows[0]


def test_coerce_reads_form_values() -> None:
    assert coerce(Field("n", "int"), " 42 ") == 42
    assert coerce(Field("n", "int"), "") is None
    assert coerce(Field("b", "bool"), "on") is True
    assert coerce(Field("e", "email"), "Ada@Example.com") == "ada@example.com"
    with pytest.raises(ValueError, match="number"):
        coerce(Field("n", "int"), "twelve")
    with pytest.raises(ValueError):
        coerce(Field("e", "email"), "not an email")


def test_create_update_archive_restore_and_audit(repo_of) -> None:
    repo = repo_of("admin@keel.dev")
    new = repo.create("fc_regions", {"name": "Oceania"})
    assert repo.require("fc_regions", new)["version"] == 1
    version = repo.update("fc_regions", new, {"name": "Oceania & Pacific"})
    assert version == 2
    repo.archive("fc_regions", new)
    assert all(r["id"] != new for r in repo.page("fc_regions", size=100).rows)
    assert any(r["id"] == new for r in repo.page("fc_regions", archived=True, size=100).rows)
    repo.archive("fc_regions", new, restore=True)
    events = [h["event"] for h in repo.history("fc_regions", new)]
    assert events == ["restore", "archive", "update", "create"]
    assert repo.history("fc_regions", new)[2]["changes"] == {"name": ["Oceania", "Oceania & Pacific"]}


def test_validation_collects_every_problem(repo_of) -> None:
    repo = repo_of("admin@keel.dev")
    with pytest.raises(Invalid) as caught:
        repo.create("fc_releases", {"name": "", "first_year": "1800", "last_year": "abc"})
    assert caught.value.errors == {
        "name": "Required.",
        "first_year": "At least 2000.",
        "last_year": "Not a valid number.",
    }


def test_unique_and_unique_together(repo_of) -> None:
    repo = repo_of("admin@keel.dev")
    with pytest.raises(Invalid, match="attention") as caught:
        repo.create("fc_regions", {"name": "Europe"})
    assert caught.value.errors == {"name": "Already in use."}
    program = first(repo, "fc_programs")
    other = repo.page("fc_programs", filters={"campaign_id": str(program["campaign_id"])}, size=2).rows[1]
    with pytest.raises(Invalid) as caught:
        repo.update("fc_programs", other["id"], {"code": program["code"]})
    assert "combination" in caught.value.errors["code"]


def test_choices_and_lengths(repo_of) -> None:
    repo = repo_of("admin@keel.dev")
    with pytest.raises(Invalid) as caught:
        repo.create("dv_items", {"title": "x" * 300, "kind": "epic"})
    assert caught.value.errors == {"title": "At most 255 characters.", "kind": "Choose one of the options."}


def test_hooks_can_reject(repo_of) -> None:
    repo = repo_of("admin@keel.dev")
    with pytest.raises(Invalid) as caught:
        repo.create("fc_releases", {"name": "Backwards", "first_year": "2030", "last_year": "2027"})
    assert "before the first" in caught.value.errors["last_year"]


def test_lost_updates_are_detected(repo_of) -> None:
    repo = repo_of("admin@keel.dev")
    region = first(repo, "fc_regions")
    repo.update("fc_regions", region["id"], {"name": region["name"] + " (1)"}, version=region["version"])
    with pytest.raises(Conflict, match="Ada Admin"):
        repo.update("fc_regions", region["id"], {"name": region["name"] + " (2)"}, version=region["version"])


def test_operations_are_enforced(repo_of) -> None:
    vera = repo_of("vera@keel.dev")
    with pytest.raises(Forbidden):
        vera.create("fc_customers", {"name": "New"})
    with pytest.raises(Forbidden):
        vera.page("iam_users")


def test_records_outside_the_scope_do_not_exist(repo_of) -> None:
    admin, nora = repo_of("admin@keel.dev"), repo_of("nora@keel.dev")
    customers = admin.conn.execute(sa.text("select id from fc_customers where name = 'Kestrel Cars'")).scalar()
    foreign = first(admin, "fc_programs", customer_id=customers)
    with pytest.raises(NotFound):
        nora.require("fc_programs", foreign["id"])
    volume = first(admin, "fc_volumes", program_id=foreign["id"])
    with pytest.raises(NotFound):
        nora.update("fc_volumes", volume["id"], {"volume": "1"})


def test_a_write_cannot_land_outside_the_scope(kit, conn) -> None:
    """Scoped to one source, a person can create releases of that source only, and cannot change the source."""
    from keel.access import Condition, Grant, Permission

    perms = {"fc_releases": Permission(frozenset("CRU"))}
    person = Principal(
        1, grants=(Grant(1, "s", "r", perms, (Condition("fc_releases", "source", "=", "Market intelligence"),)),)
    )
    repo = Repo(conn, kit.registry, person)
    with pytest.raises(OutOfScope):
        repo.create(
            "fc_releases", {"name": "Elsewhere", "first_year": "2027", "last_year": "2030", "source": "Someone else"}
        )
    created = repo.create(
        "fc_releases", {"name": "Ours", "first_year": "2027", "last_year": "2030", "source": "Market intelligence"}
    )
    assert "source" not in {f.name for f in repo.writable("fc_releases", creating=False)}
    repo.update("fc_releases", created, {"source": "Someone else", "notes": "kept"})
    assert repo.require("fc_releases", created)["source"] == "Market intelligence"


def test_condition_fields_are_locked_on_update(repo_of) -> None:
    nora = repo_of("nora@keel.dev")
    names = {f.name for f in nora.writable("fc_programs", creating=False)}
    assert names == {"sop", "eop"}, "line fields are read-only for the role, customer_id is her condition"


def test_references_must_be_visible(repo_of) -> None:
    sam = repo_of("sam@keel.dev")
    with pytest.raises(Invalid) as caught:
        sam.create("fc_comments", {"volume_id": "999999", "body": "Hello"})
    assert "outside your access" in caught.value.errors["volume_id"]


def test_options_only_offer_visible_records(repo_of) -> None:
    nora = repo_of("nora@keel.dev")
    labels = [label for _, label in nora.options("fc_campaigns")]
    assert labels == ["Budget 2027"]


def test_export_needs_e(repo_of) -> None:
    rows = repo_of("vera@keel.dev").all("fc_campaigns")
    assert len(rows) == 2


def test_hidden_fields_never_reach_the_audit_trail(repo_of) -> None:
    repo = repo_of("admin@keel.dev")
    repo.audit("update", "iam_users", 1, {"password_hash": ["a", "b"], "name": ["A", "B"]})
    a = repo.registry.table("aud_events")
    stored = repo.conn.execute(sa.select(a.c.changes).order_by(a.c.id.desc()).limit(1)).scalar()
    assert json.loads(stored) == {"name": ["A", "B"]}


def test_labels_use_record_names(repo_of) -> None:
    repo = repo_of("admin@keel.dev")
    permission = first(repo, "iam_permissions")
    assert " · " in repo.label("iam_permissions", permission)
