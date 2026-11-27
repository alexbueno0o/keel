import pytest

from keel import App, Table, Through, ref, text
from keel.core import app as core
from keel.installer import DIALECTS, ddl
from keel.registry import Registry
from keel.spec import STANDARD_FIELDS, humanize


def registry(*tables: Table) -> Registry:
    return Registry([core, App("demo", "Demo", list(tables))])


def test_every_table_gets_the_standard_columns_in_order() -> None:
    t = Table("x_things", "Things", [text("name", required=True)])
    names = [f.name for f in t.fields]
    assert names[0] == "id"
    assert names[1] == "name"
    assert names[2:] == [f.name for f in STANDARD_FIELDS[1:]]


@pytest.mark.parametrize(
    ("table", "message"),
    [
        (Table("Bad", "Bad", [text("name")]), "snake_case"),
        (Table("x_a", "A", [ref("other_id", "x_missing")], record_name=("other_id",)), "unknown table"),
        (Table("x_a", "A", [text("name", unique=True)]), "must be required"),
        (Table("x_a", "A", [text("name")], list_columns=("nope",)), "unknown field"),
        (Table("x_a", "A", [text("name")], inherit=(Through("name"),)), "not a reference"),
    ],
)
def test_declarations_are_checked(table: Table, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        registry(table)


def test_a_table_cannot_be_declared_twice() -> None:
    with pytest.raises(ValueError, match="twice"):
        registry(Table("x_a", "A", [text("name")]), Table("x_a", "A", [text("name")]))


def test_children_are_indexed_for_related_lists() -> None:
    reg = registry(
        Table("x_parent", "Parents", [text("name")]),
        Table("x_child", "Children", [text("name"), ref("parent_id", "x_parent")]),
    )
    assert ("x_child", "parent_id") in reg.children["x_parent"]


@pytest.mark.parametrize("dialect", sorted(DIALECTS))
def test_the_schema_compiles_for_every_engine(dialect: str) -> None:
    sql = ddl(Registry([core]), dialect)
    assert sql.count("CREATE TABLE") == len(core.tables)
    assert "iam_users" in sql and "fk_iam_permissions_role_id" in sql


def test_unicode_columns_on_sql_server() -> None:
    assert "NVARCHAR(255)" in ddl(Registry([core]), "mssql")


def test_labels_are_humanized() -> None:
    assert humanize("customer_id") == "Customer"
    assert humanize("first_year") == "First year"
