from datetime import date

import pytest
import sqlalchemy as sa

from keel.access import Condition, Grant, Permission, Principal, Rows, condition_clause, parse_value
from keel.spec import Field


def grant(table: str, ops: str, *conditions: Condition, hidden: str = "", readonly: str = "") -> Grant:
    perm = Permission(
        frozenset(ops),
        hidden=frozenset(filter(None, hidden.split(","))),
        readonly=frozenset(filter(None, readonly.split(","))),
    )
    return Grant(1, "scope", "role", {table: perm}, conditions)


def test_operations_are_the_union_of_scopes() -> None:
    p = Principal(1, grants=(grant("t", "R"), grant("t", "UE")))
    assert p.operations("t") == {"R", "U", "E"}
    assert p.can("t", "U") and not p.can("t", "D") and not p.can("other", "R")


def test_superusers_can_do_everything() -> None:
    p = Principal(1, superuser=True)
    assert p.can("anything", "D") and p.can_action("anything", "close")
    assert p.hidden("t") == set()


def test_a_field_is_hidden_only_when_every_scope_hides_it() -> None:
    p = Principal(1, grants=(grant("t", "R", hidden="salary,phone"), grant("t", "R", hidden="salary")))
    assert p.hidden("t") == {"salary"}


def test_readonly_fields_follow_the_same_rule() -> None:
    p = Principal(1, grants=(grant("t", "RU", readonly="code"),))
    assert p.readonly("t") == {"code"}


def test_action_lists_restrict_actions() -> None:
    perm = Permission(frozenset("RA"), actions=frozenset({"close"}))
    p = Principal(1, grants=(Grant(1, "s", "r", {"t": perm}),))
    assert p.can_action("t", "close") and not p.can_action("t", "purge")


@pytest.mark.parametrize(
    ("kind", "raw", "expected"),
    [
        ("int", "42", 42),
        ("ref", "{me}", 7),
        ("bool", "yes", True),
        ("date", "2027-03-01", date(2027, 3, 1)),
        ("text", " a ", "a"),
    ],
)
def test_condition_values_are_typed(kind: str, raw: str, expected: object) -> None:
    assert parse_value(Field("x", kind), raw, Principal(7)) == expected  # type: ignore[arg-type]


@pytest.fixture(scope="module")
def numbers() -> tuple[sa.Engine, sa.Table]:
    engine = sa.create_engine("sqlite://")
    meta = sa.MetaData()
    table = sa.Table(
        "n",
        meta,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", sa.String(20)),
        sa.Column("owner", sa.Integer),
    )
    meta.create_all(engine)
    with engine.begin() as conn:
        conn.execute(
            table.insert(),
            [
                {"id": 1, "name": "Alpha", "owner": 7},
                {"id": 2, "name": "beta", "owner": 8},
                {"id": 3, "name": None, "owner": None},
            ],
        )
    return engine, table


@pytest.mark.parametrize(
    ("column", "op", "value", "ids"),
    [
        ("owner", "=", "{me}", [1]),
        ("owner", "!=", "7", [2, 3]),
        ("owner", "in", "7,8", [1, 2]),
        ("owner", "not in", "7", [2, 3]),
        ("owner", ">", "7", [2]),
        ("owner", "<=", "7", [1]),
        ("name", "contains", "ET", [2]),
        ("name", "starts with", "al", [1]),
        ("name", "is empty", None, [3]),
        ("name", "is not empty", None, [1, 2]),
    ],
)
def test_every_operator(
    numbers: tuple[sa.Engine, sa.Table], column: str, op: str, value: str | None, ids: list[int]
) -> None:
    engine, table = numbers
    kind = "int" if column == "owner" else "text"
    clause = condition_clause(table.c[column], Field(column, kind), op, value, Principal(7))  # type: ignore[arg-type]
    with engine.connect() as conn:
        assert sorted(conn.execute(sa.select(table.c.id).where(clause)).scalars()) == ids


def test_scopes_are_evaluated_one_by_one(kit, conn) -> None:
    """Two narrow scopes never add up to a wider one: each keeps its own conditions."""
    registry = kit.registry
    narrow_a = Condition("fc_programs", "customer_id", "=", "1")
    narrow_b = Condition("fc_campaigns", "status", "=", "closed")
    perms = {"fc_programs": Permission(frozenset("R"))}
    p = Principal(99, grants=(Grant(1, "a", "r", perms, (narrow_a,)), Grant(2, "b", "r", perms, (narrow_b,))))
    clause = Rows(registry, p).filter("fc_programs")
    programs, campaigns = registry.table("fc_programs"), registry.table("fc_campaigns")
    seen = set(conn.execute(sa.select(programs.c.id).where(clause)).scalars())
    customer_one = set(conn.execute(sa.select(programs.c.id).where(programs.c.customer_id == 1)).scalars())
    closed = set(conn.execute(sa.select(programs.c.id).join(campaigns).where(campaigns.c.status == "closed")).scalars())
    assert seen == customer_one | closed


def test_no_scope_means_no_rows(kit) -> None:
    clause = Rows(kit.registry, Principal(99)).filter("fc_programs")
    assert str(clause.compile(compile_kwargs={"literal_binds": True})) in ("false", "0 = 1")


def test_inheritance_runs_both_ways_and_stops_at_cycles(kit, repo_of) -> None:
    nora = repo_of("nora@keel.dev")
    campaigns = {r["name"] for r in nora.page("fc_campaigns").rows}
    assert campaigns == {"Budget 2027"}, "closed campaigns are out of her scope"
    programs = nora.page("fc_programs", size=500).rows
    names = nora.labels("fc_customers", [r["customer_id"] for r in programs])
    assert set(names.values()) == {"Northwind Motors", "Halvard Automotive"}
    volumes = nora.page("fc_volumes", size=5000).rows
    assert {v["program_id"] for v in volumes} == {p["id"] for p in programs}


def test_viewers_see_everything_and_change_nothing(repo_of) -> None:
    vera = repo_of("vera@keel.dev")
    assert {r["name"] for r in vera.page("fc_campaigns").rows} == {"Budget 2026", "Budget 2027"}
    assert not vera.principal.can("fc_volumes", "U")
