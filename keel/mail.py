"""Outgoing messages. They are always stored in the outbox; `keel outbox` delivers them through SMTP."""

from __future__ import annotations

import smtplib
from email.message import EmailMessage
from urllib.parse import unquote, urlparse

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from keel.db import now
from keel.registry import Registry


def queue(conn: Connection, registry: Registry, recipient: str, subject: str, body: str, by: int | None = None) -> None:
    conn.execute(
        registry.table("sys_outbox")
        .insert()
        .values(recipient=recipient, subject=subject, body=body, created_at=now(), created_by=by)
    )


def deliver(conn: Connection, registry: Registry, smtp_url: str, sender: str, limit: int = 100) -> int:
    """Sends the pending messages. smtp_url looks like smtp://user:password@host:587 (smtps:// for TLS)."""
    box = registry.table("sys_outbox")
    pending = conn.execute(sa.select(box).where(box.c.sent_at.is_(None)).order_by(box.c.id).limit(limit)).all()
    if not pending:
        return 0
    url = urlparse(smtp_url)
    client = smtplib.SMTP_SSL if url.scheme == "smtps" else smtplib.SMTP
    with client(url.hostname or "localhost", url.port or (465 if url.scheme == "smtps" else 587)) as smtp:
        if url.scheme == "smtp" and smtp.has_extn("starttls"):
            smtp.starttls()
        if url.username:
            smtp.login(unquote(url.username), unquote(url.password or ""))
        for row in pending:
            message = EmailMessage()
            message["From"], message["To"], message["Subject"] = sender, row.recipient, row.subject
            message.set_content(row.body or "")
            smtp.send_message(message)
            conn.execute(box.update().where(box.c.id == row.id).values(sent_at=now()))
    return len(pending)
