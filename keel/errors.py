"""Errors that reach the person using the app. Each one carries a message written for them."""

from __future__ import annotations

from datetime import datetime


class KeelError(Exception):
    status = 400

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class NotFound(KeelError):
    status = 404


class Forbidden(KeelError):
    status = 403


class OutOfScope(Forbidden):
    """The write would leave the record outside what the person is allowed to see."""

    def __init__(self) -> None:
        super().__init__("This change would move the record outside your access, so it was not saved.")


class Conflict(KeelError):
    status = 409

    def __init__(self, who: str | None, when: datetime | None) -> None:
        by = f" by {who}" if who else ""
        at = f" at {when:%H:%M}" if when else ""
        super().__init__(f"Someone else saved this record{by}{at} while you were editing. Reload to see their changes.")


class Invalid(KeelError):
    status = 422

    def __init__(self, errors: dict[str, str]) -> None:
        super().__init__("Some fields need attention.")
        self.errors = errors
