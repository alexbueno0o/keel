"""Shared fixtures. Set KEEL_TEST_DATABASE_URL to run everything against another engine."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.engine import Connection, Engine

from keel.access import load_principal
from keel.crud import Repo
from keel.db import connect
from keel.installer import Installer
from keel.registry import Registry
from keel.settings import Settings
from keel.web.app import create_app, load_apps

PASSWORD = "keel-demo-2026"


def database_url(tmp: Path) -> str:
    return os.environ.get("KEEL_TEST_DATABASE_URL") or f"sqlite:///{tmp / 'keel.db'}"


def fresh(url: str, registry: Registry) -> Engine:
    engine = connect(url)
    registry.metadata.drop_all(engine)
    return engine


class Kit:
    """An installed demo database with helpers to act as any demo person."""

    def __init__(self, url: str) -> None:
        self.settings = Settings(database_url=url, apps="forecast,delivery", demo=True, timing=False, registration=True)
        self.registry = Registry(load_apps(self.settings))
        self.engine = fresh(url, self.registry)
        self.installer = Installer(self.engine, self.registry)
        self.installer.apply(demo=True)
        self.app: FastAPI = create_app(self.settings)

    def user(self, conn: Connection, email: str) -> sa.Row:
        users = self.registry.table("iam_users")
        return conn.execute(sa.select(users).where(users.c.email == email)).one()

    def one(self, sql: str) -> Any:
        with self.engine.connect() as conn:
            return conn.execute(sa.text(sql)).scalar()

    def repo(self, conn: Connection, email: str) -> Repo:
        return Repo(conn, self.registry, load_principal(conn, self.registry, self.user(conn, email)))

    def client(self, email: str | None = None, password: str = PASSWORD) -> TestClient:
        client = TestClient(self.app)
        client.get("/login")
        if email:
            response = client.post(
                "/login",
                data={"email": email, "password": password, "csrf": client.cookies["keel_csrf"]},
                follow_redirects=False,
            )
            assert response.status_code == 303, response.text
        return client


def post(client: TestClient, url: str, data: dict | None = None, **kw: Any) -> Any:
    return client.post(url, data={**(data or {}), "csrf": client.cookies["keel_csrf"]}, follow_redirects=False, **kw)


@pytest.fixture(scope="module")
def kit(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Kit]:
    kit = Kit(database_url(tmp_path_factory.mktemp("db")))
    yield kit
    kit.engine.dispose()
    kit.app.state.kernel.engine.dispose()


@pytest.fixture
def conn(kit: Kit) -> Iterator[Connection]:
    """A connection whose changes are rolled back after the test."""
    with kit.engine.connect() as connection:
        transaction = connection.begin()
        yield connection
        transaction.rollback()


@pytest.fixture
def repo_of(kit: Kit, conn: Connection) -> Callable[[str], Repo]:
    return lambda email: kit.repo(conn, email)
