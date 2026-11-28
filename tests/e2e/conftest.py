"""Starts the demo on a free port and gives each test a fresh browser page."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator

import pytest
import uvicorn
from playwright.sync_api import Browser, Page, sync_playwright

from keel.installer import Installer
from keel.registry import Registry
from keel.settings import Settings
from keel.web.app import create_app, load_apps
from tests.conftest import PASSWORD, fresh


@pytest.fixture(scope="session")
def base_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    url = f"sqlite:///{tmp_path_factory.mktemp('e2e') / 'demo.db'}"
    settings = Settings(database_url=url, demo=True, base_url=f"http://127.0.0.1:{port}")
    registry = Registry(load_apps(settings))
    Installer(fresh(url, registry), registry).apply(demo=True)
    server = uvicorn.Server(uvicorn.Config(create_app(settings), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    yield settings.base_url
    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture(scope="session")
def browser() -> Iterator[Browser]:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser
        browser.close()


class Session:
    def __init__(self, page: Page, base_url: str) -> None:
        self.page = page
        self.base_url = base_url
        self.errors: list[str] = []
        page.on("console", lambda m: self.errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: self.errors.append(str(e)))

    def go(self, path: str) -> Page:
        self.page.goto(self.base_url + path)
        return self.page

    def sign_in(self, email: str) -> Page:
        page = self.go("/login")
        page.fill("#email", email)
        page.fill("#password", PASSWORD)
        page.click("button[type=submit]")
        page.wait_for_url(lambda url: not url.endswith("/login"))
        return page


@pytest.fixture
def ui(browser: Browser, base_url: str) -> Iterator[Session]:
    context = browser.new_context(viewport={"width": 1440, "height": 900})
    session = Session(context.new_page(), base_url)
    yield session
    context.close()
    assert session.errors == [], "the browser reported errors"
