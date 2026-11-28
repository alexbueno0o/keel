# Changelog

## 1.1.0

- Apps declare their demo accounts; the sign-in page lists the ones of the installed apps.
- The sign-in pitch lives in `auth/pitch.html`, so an app built on Keel can replace it.
- People who can open a single app land on it instead of the launcher.
- The menu marks one current item, the most specific; an app overview is not current on the pages below it.
- Each request commits before its response is sent, so a redirect never arrives ahead of the data it points to (needs FastAPI 0.121.1).

## 1.0.0

First public version, rewritten from scratch.

- Declarative apps: fields, tables, actions, roles, scopes and menus in Python.
- Schema, catalog and repairs on SQLite, PostgreSQL, MySQL and SQL Server; DDL export for Oracle too.
- Universal list, record, action and export screens with a command palette and keyboard shortcuts.
- Roles per table with hidden and read-only fields, scopes with row conditions, inheritance through relations, write-side scope checks.
- Permission matrix and access explainer.
- Argon2id passwords, lockout, reset links, registration with approval, revocable sessions, CSRF and a strict CSP.
- Field-level audit trail, optimistic concurrency, page timings and a health page.
- Forecast app: campaigns from market releases, keyboard grid, comments, bulk actions, metrics, CSV import and Excel export.
- Delivery app: sprints, backlog and a board.
