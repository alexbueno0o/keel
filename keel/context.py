"""What hooks and actions receive: the record, the person and a repository bound to both."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from keel.errors import Invalid

if TYPE_CHECKING:
    from sqlalchemy.engine import Connection

    from keel.access import Principal
    from keel.crud import Repo
    from keel.settings import Settings
    from keel.spec import Action, Table


@dataclass
class SaveContext:
    repo: Repo
    table: Table
    values: dict[str, Any]
    old: dict[str, Any] | None

    @property
    def creating(self) -> bool:
        return self.old is None

    def value(self, name: str) -> Any:
        """The value after the save: the new one if it changes, the stored one otherwise."""
        if name in self.values:
            return self.values[name]
        return (self.old or {}).get(name)

    def fail(self, name: str, message: str) -> None:
        raise Invalid({name: message})


@dataclass
class ActionContext:
    repo: Repo
    table: Table
    action: Action
    record: dict[str, Any] | None
    inputs: dict[str, Any] = field(default_factory=dict)
    upload: bytes | None = None
    settings: Settings | None = None

    @property
    def conn(self) -> Connection:
        return self.repo.conn

    @property
    def principal(self) -> Principal:
        return self.repo.principal

    @property
    def id(self) -> int:
        return int((self.record or {})["id"])

    def audit(self, event: str, changes: dict[str, Any] | None = None, record_id: int | None = None) -> None:
        self.repo.audit(event, self.table.name, record_id or (self.record or {}).get("id"), changes)
