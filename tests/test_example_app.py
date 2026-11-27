"""The app in docs/writing-an-app.md installs and behaves as the guide says."""

import sys
from pathlib import Path

import pytest

from keel.access import load_principal
from keel.core import app as core
from keel.crud import Repo
from keel.db import connect
from keel.errors import OutOfScope
from keel.installer import Installer
from keel.registry import Registry
from keel.security import hash_password

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "examples"))
from fleet import app as fleet


def test_the_guide_app(tmp_path) -> None:
    registry = Registry([core, fleet])
    engine = connect(f"sqlite:///{tmp_path / 'fleet.db'}")
    Installer(engine, registry).apply(admin_email="boss@example.com", admin_password="a long admin password")
    t = registry.tables
    with engine.begin() as conn:
        boss = conn.execute(t["iam_users"].select()).one()
        admin = Repo(conn, registry, load_principal(conn, registry, boss))
        site = admin.create("fl_sites", {"name": "Valencia"})
        van = admin.create("fl_vehicles", {"plate": "1234 KLM", "model": "Van", "site_id": site})
        driver_id = admin.create("iam_users", {"email": "dee@example.com", "name": "Dee Driver"})
        conn.execute(
            t["iam_users"]
            .update()
            .values(password_hash=hash_password("x" * 12))
            .where(t["iam_users"].c.id == driver_id)
        )
        scope = conn.execute(t["iam_scopes"].select().where(t["iam_scopes"].c.name == "My bookings")).one()
        admin.create("iam_assignments", {"user_id": driver_id, "scope_id": scope.id})
        driver_row = conn.execute(t["iam_users"].select().where(t["iam_users"].c.id == driver_id)).one()
        driver = Repo(conn, registry, load_principal(conn, registry, driver_row))
        mine = driver.create("fl_bookings", {"vehicle_id": van, "driver_id": driver_id, "taken_on": "2027-01-10"})
        admin.create("fl_bookings", {"vehicle_id": van, "driver_id": boss.id, "taken_on": "2027-01-11"})
        assert [b["id"] for b in driver.page("fl_bookings").rows] == [mine]
        with pytest.raises(OutOfScope):
            driver.create("fl_bookings", {"vehicle_id": van, "driver_id": boss.id, "taken_on": "2027-01-12"})
