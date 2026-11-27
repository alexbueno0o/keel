"""The keel command: install, check, export SQL, run the server or a demo."""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

from keel.db import connect, engine_name
from keel.installer import DIALECTS, Installer, ddl
from keel.registry import Registry
from keel.settings import Settings
from keel.web.app import load_apps


def _setup(settings: Settings) -> tuple[Registry, Installer]:
    registry = Registry(load_apps(settings))
    return registry, Installer(connect(settings.database_url), registry)


def _print_steps(steps: list) -> None:
    for step in steps:
        print(f"  {step.kind:<8} {step.detail}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="keel", description="Business apps on any SQL engine.")
    sub = parser.add_subparsers(dest="command", required=True)
    install = sub.add_parser("install", help="Create or repair the schema, the catalog, the roles and the menus")
    install.add_argument("--admin", metavar="EMAIL", help="Create this superuser if there is none")
    install.add_argument("--demo", action="store_true", help="Load the demo data of every app")
    install.add_argument("--yes", action="store_true", help="Do not ask before applying")
    sub.add_parser("check", help="Compare the database with the apps without changing anything")
    sql = sub.add_parser("sql", help="Print the schema as SQL for one engine")
    sql.add_argument("dialect", choices=sorted(DIALECTS))
    uninstall = sub.add_parser("uninstall", help="Drop the tables of an app and remove it from the catalog")
    uninstall.add_argument("app")
    uninstall.add_argument("--yes", action="store_true")
    serve = sub.add_parser("serve", help="Run the web server")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--reload", action="store_true")
    demo = sub.add_parser("demo", help="Install the demo on a local SQLite file and run it")
    demo.add_argument("--port", type=int, default=8000)
    demo.add_argument("--fresh", action="store_true", help="Start again from an empty database")
    outbox = sub.add_parser("outbox", help="Send the pending emails through SMTP")
    outbox.add_argument("smtp_url", help="smtp://user:password@host:587")
    outbox.add_argument("--sender", default="no-reply@localhost")
    args = parser.parse_args(argv)
    settings = Settings.from_env()

    if args.command == "sql":
        print(ddl(Registry(load_apps(settings)), args.dialect))
        return 0

    if args.command == "demo":
        path = Path("keel-demo.db")
        if args.fresh and path.exists():
            path.unlink()
        os.environ.update(
            KEEL_DATABASE_URL=f"sqlite:///{path}", KEEL_DEMO="1", KEEL_BASE_URL=f"http://127.0.0.1:{args.port}"
        )
        settings = Settings.from_env()
        _, installer = _setup(settings)
        report = installer.apply(demo=True)
        for note in report.notes:
            print(f"  {note}")
        print(f"\n  Open http://127.0.0.1:{args.port} and sign in with a demo account (password keel-demo-2026).\n")
        return _serve("127.0.0.1", args.port, False)

    if args.command == "serve":
        return _serve(args.host, args.port, args.reload)

    registry, installer = _setup(settings)
    print(f"{engine_name(installer.engine)} · {settings.database_url.split('@')[-1]}")
    if args.command == "check":
        steps = installer.check()
        _print_steps(steps)
        print("  Everything matches." if not steps else f"  {len(steps)} item(s) to look at.")
        return 1 if any(s.kind in ("create", "add", "catalog") for s in steps) else 0
    if args.command == "install":
        steps = installer.plan()
        _print_steps(steps)
        if steps and not args.yes and input("Apply these changes? [y/N] ").strip().lower() != "y":
            return 1
        password = os.environ.get("KEEL_ADMIN_PASSWORD")
        if args.admin and password is None and sys.stdin.isatty():
            password = getpass.getpass(f"Password for {args.admin} (empty to generate one): ") or None
        report = installer.apply(args.admin, password, args.demo)
        for note in report.notes:
            print(f"  {note}")
        if report.password:
            print(f"  Temporary password: {report.password}  (it must be changed at the first sign-in)")
        print("  Installed.")
        return 0
    if args.command == "uninstall":
        if (
            not args.yes
            and input(f"Drop every table of {args.app}? This cannot be undone. [y/N] ").strip().lower() != "y"
        ):
            return 1
        for note in installer.uninstall(args.app):
            print(f"  {note}")
        return 0
    if args.command == "outbox":
        from keel.mail import deliver

        with installer.engine.begin() as conn:
            print(f"  {deliver(conn, registry, args.smtp_url, args.sender)} message(s) sent.")
        return 0
    return 2


def _serve(host: str, port: int, reload: bool) -> int:
    import uvicorn

    uvicorn.run("keel.web.app:create_app", factory=True, host=host, port=port, reload=reload, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
