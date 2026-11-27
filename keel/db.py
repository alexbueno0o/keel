"""The connection to the database. SQLAlchemy speaks each engine's dialect; this adds the few house rules."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import CursorResult, Engine

ENGINES = {
    "sqlite": "SQLite",
    "postgresql": "PostgreSQL",
    "mssql": "SQL Server",
    "mysql": "MySQL / MariaDB",
    "mariadb": "MySQL / MariaDB",
    "oracle": "Oracle",
}


def now() -> datetime:
    """UTC without time zone: every engine stores it the same way."""
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


def connect(url: str, **options: Any) -> Engine:
    if url.startswith("sqlite"):
        options.setdefault("connect_args", {"check_same_thread": False})
    else:
        options.setdefault("pool_pre_ping", True)
    engine = sa.create_engine(url, **options)
    if engine.dialect.name == "sqlite":

        @sa.event.listens_for(engine, "connect")
        def _sqlite_rules(dbapi_connection: Any, _record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys = ON")
            cursor.execute("PRAGMA journal_mode = WAL")
            cursor.close()

    return engine


def new_id(result: CursorResult[Any]) -> int:
    """The id the database gave to the row just inserted."""
    key = result.inserted_primary_key
    if key is None:
        raise RuntimeError("The insert did not return an id")
    return int(key[0])


def engine_name(engine: Engine) -> str:
    return ENGINES.get(engine.dialect.name, engine.dialect.name)


def server_version(engine: Engine) -> str:
    with engine.connect() as conn:
        info = conn.dialect.server_version_info or ()
    return ".".join(str(part) for part in info)
