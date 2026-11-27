"""Everything an installation can change, read from KEEL_* environment variables (or a .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass, fields
from pathlib import Path


def _load_dotenv(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    pairs = (line.split("=", 1) for line in path.read_text().splitlines() if "=" in line and not line.startswith("#"))
    return {k.strip(): v.strip().strip("'\"") for k, v in pairs}


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite:///keel.db"
    apps: str = "forecast,delivery"
    base_url: str = "http://127.0.0.1:8000"
    company: str = "Keel"
    registration: bool = True
    demo: bool = False
    session_hours: int = 12
    lockout_attempts: int = 5
    lockout_minutes: int = 15
    password_min_length: int = 12
    reset_token_minutes: int = 60
    timing: bool = True
    page_size: int = 50
    secure_cookies: bool = False

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None, **overrides: object) -> Settings:
        source = {**_load_dotenv(Path(".env")), **(env if env is not None else os.environ)}
        values: dict[str, object] = {}
        for f in fields(cls):
            raw = source.get(f"KEEL_{f.name.upper()}")
            if raw is None:
                continue
            if f.type in ("bool", bool):
                values[f.name] = raw.lower() in ("1", "true", "yes", "on")
            elif f.type in ("int", int):
                values[f.name] = int(raw)
            else:
                values[f.name] = raw
        return cls(**{**values, **overrides})  # type: ignore[arg-type]

    @property
    def app_codes(self) -> list[str]:
        return [code.strip() for code in self.apps.split(",") if code.strip()]
