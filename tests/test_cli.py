import pytest
import sqlalchemy as sa

from keel import mail
from keel.cli import main
from keel.db import connect
from keel.registry import Registry
from keel.settings import Settings
from keel.web.app import load_apps


def test_settings_from_the_environment() -> None:
    s = Settings.from_env(
        {"KEEL_DEMO": "yes", "KEEL_PAGE_SIZE": "20", "KEEL_COMPANY": "Acme", "KEEL_APPS": "forecast, delivery"}
    )
    assert s.demo is True and s.page_size == 20 and s.company == "Acme" and s.app_codes == ["forecast", "delivery"]


def test_the_command_line(tmp_path, monkeypatch, capsys) -> None:
    url = f"sqlite:///{tmp_path / 'cli.db'}"
    monkeypatch.setenv("KEEL_DATABASE_URL", url)
    monkeypatch.setenv("KEEL_ADMIN_PASSWORD", "a long admin password")
    monkeypatch.chdir(tmp_path)
    assert main(["sql", "mssql"]) == 0 and "NVARCHAR" in capsys.readouterr().out
    assert main(["check"]) == 1
    assert main(["install", "--yes", "--admin", "root@example.com"]) == 0
    assert "Superuser created" in capsys.readouterr().out
    assert main(["check"]) == 0
    assert main(["uninstall", "delivery", "--yes"]) == 0
    assert "dv_items" not in sa.inspect(connect(url)).get_table_names()
    with pytest.raises(SystemExit):
        main(["nonsense"])


def test_outbox_delivery(tmp_path, monkeypatch) -> None:
    sent = []

    class FakeSMTP:
        def __init__(self, host, port):
            self.host = host

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def has_extn(self, name):
            return False

        def login(self, user, password):
            sent.append(("login", user))

        def send_message(self, message):
            sent.append(("to", message["To"]))

    monkeypatch.setattr(mail.smtplib, "SMTP", FakeSMTP)
    engine = connect(f"sqlite:///{tmp_path / 'mail.db'}")
    registry = Registry(load_apps(Settings(apps="")))
    registry.metadata.create_all(engine)
    with engine.begin() as conn:
        mail.queue(conn, registry, "ada@example.com", "Hello", "Body")
        assert mail.deliver(conn, registry, "smtp://user:secret@mail.example:587", "keel@example.com") == 1
        assert mail.deliver(conn, registry, "smtp://mail.example", "keel@example.com") == 0
    assert sent == [("login", "user"), ("to", "ada@example.com")]
