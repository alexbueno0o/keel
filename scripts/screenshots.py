"""Takes the README screenshots and the demo GIF from a fresh demo database.

python scripts/screenshots.py
"""

from __future__ import annotations

import shutil
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import uvicorn
from PIL import Image
from playwright.sync_api import Page, sync_playwright

from keel.installer import Installer
from keel.registry import Registry
from keel.settings import Settings
from keel.web.app import create_app, load_apps

OUT = Path(__file__).resolve().parent.parent / "docs" / "img"
PASSWORD = "keel-demo-2026"


def serve(folder: Path) -> str:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    settings = Settings(database_url=f"sqlite:///{folder / 'demo.db'}", demo=True, base_url=f"http://127.0.0.1:{port}")
    registry = Registry(load_apps(settings))
    from keel.db import connect

    Installer(connect(settings.database_url), registry).apply(demo=True)
    server = uvicorn.Server(uvicorn.Config(create_app(settings), host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    return settings.base_url


def save(page: Page, name: str) -> None:
    path = OUT / f"{name}.png"
    page.wait_for_timeout(400)
    page.screenshot(path=path)
    image = (
        Image.open(path).convert("RGB").quantize(colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    )
    image.save(path, optimize=True)
    print(f"  {path.name}  {path.stat().st_size // 1024} KB")


def sign_in(page: Page, base: str, email: str) -> None:
    page.goto(f"{base}/login")
    page.fill("#email", email)
    page.fill("#password", PASSWORD)
    page.click("button[type=submit]")
    page.wait_for_url(f"{base}/")


def stills(base: str, browser) -> None:
    page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=2)
    page.goto(f"{base}/login")
    save(page, "sign-in")
    sign_in(page, base, "planner@keel.dev")
    page.goto(f"{base}/forecast")
    save(page, "campaigns")
    page.locator(".campaign-card", has_text="Budget 2027").click()
    page.locator("td.cell:not(.ro)").nth(2).click()
    save(page, "grid")
    page.goto(page.url.split("?")[0] + "/metrics")
    save(page, "metrics")
    page.goto(f"{base}/delivery")
    save(page, "board")
    page.context.clear_cookies()
    sign_in(page, base, "admin@keel.dev")
    page.goto(f"{base}/admin/explain?user=3&table=fc_volumes")
    save(page, "explain")
    page.goto(f"{base}/admin/matrix?app=forecast")
    save(page, "matrix")
    page.goto(f"{base}/t/fc_campaigns")
    page.locator("tbody tr", has_text="Budget 2027").click()
    save(page, "record")
    page.close()
    phone = browser.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=2)
    sign_in(phone, base, "nora@keel.dev")
    phone.goto(f"{base}/forecast")
    save(phone, "phone")
    phone.close()


def gif(base: str, browser, folder: Path) -> None:
    context = browser.new_context(
        viewport={"width": 1280, "height": 760},
        record_video_dir=str(folder),
        record_video_size={"width": 1280, "height": 760},
    )
    page = context.new_page()
    page.goto(f"{base}/login")
    page.wait_for_timeout(600)
    page.click("[data-demo='nora@keel.dev']")
    page.wait_for_timeout(500)
    page.click("button[type=submit]")
    page.wait_for_timeout(900)
    page.keyboard.press("Control+k")
    page.wait_for_timeout(400)
    page.keyboard.type("overview", delay=90)
    page.wait_for_timeout(400)
    page.keyboard.press("Enter")
    page.wait_for_timeout(900)
    page.locator(".campaign-card").first.click()
    page.wait_for_timeout(900)
    cell = page.locator("td.cell:not(.ro)").nth(4)
    cell.click()
    page.wait_for_timeout(400)
    page.keyboard.type("142000", delay=110)
    page.keyboard.press("Enter")
    page.wait_for_timeout(500)
    page.keyboard.type("138500", delay=110)
    page.keyboard.press("Tab")
    page.wait_for_timeout(700)
    page.keyboard.press("F2")
    page.wait_for_timeout(500)
    page.locator("[data-comment-form] textarea").type("Second shift confirmed by the plant.", delay=35)
    page.get_by_role("button", name="Add comment").click()
    page.wait_for_timeout(1100)
    page.click("[data-drawer-close]")
    page.locator("tbody input[name=program]").nth(0).check()
    page.wait_for_timeout(250)
    page.locator("tbody input[name=program]").nth(1).check()
    page.wait_for_timeout(250)
    page.locator("tbody input[name=program]").nth(2).check()
    page.wait_for_timeout(500)
    page.get_by_role("button", name="Mark reviewed").click()
    page.wait_for_timeout(1800)
    video = page.video.path()
    context.close()
    target = OUT / "demo.gif"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(video),
            "-vf",
            "fps=10,scale=960:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=128[p];[b][p]paletteuse=dither=none",
            str(target),
        ],
        check=True,
    )
    print(f"  {target.name}  {target.stat().st_size // 1024} KB")


def cover(browser) -> None:
    page = browser.new_page(viewport={"width": 1600, "height": 820}, device_scale_factor=1.5)
    page.goto((Path(__file__).parent / "cover.html").as_uri())
    page.wait_for_load_state("networkidle")
    path = OUT / "cover.jpg"
    page.screenshot(path=path, type="jpeg", quality=88)
    print(f"  {path.name}  {path.stat().st_size // 1024} KB")
    page.close()


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp())
    try:
        base = serve(folder)
        with sync_playwright() as p:
            browser = p.chromium.launch()
            stills(base, browser)
            cover(browser)
            gif(base, browser, folder)
            browser.close()
    finally:
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    main()
