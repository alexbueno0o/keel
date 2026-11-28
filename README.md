<p align="center">
  <img src="docs/img/cover.jpg" alt="Keel: the forecast grid, the access explainer and the sprint board" width="100%">
</p>

<h1 align="center">Keel</h1>

<p align="center">
  A metadata-driven kernel for business apps, on any SQL engine.<br>
  <a href="#run-it"><b>Run the demo</b></a> · <a href="docs/architecture.md">Architecture</a> · <a href="docs/writing-an-app.md">Write an app</a>
</p>

<p align="center">
  <a href="https://github.com/alexbueno0o/keel/actions/workflows/ci.yml"><img src="https://github.com/alexbueno0o/keel/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-3.12+-16324f" alt="Python 3.12+">
  <img src="https://img.shields.io/badge/engines-SQLite_·_PostgreSQL_·_MySQL_·_SQL_Server-e2561d" alt="Engines">
  <img src="https://img.shields.io/badge/coverage-93%25-1f7a4d" alt="Coverage">
</p>

---

Most internal apps are the same app: tables, forms, a list with filters, a few people who can change some rows and only read others, and someone asking "who changed this?". Keel is the part that does not change. You describe your tables once and get the screens, the permissions down to the row, the audit trail and the installer, on whatever database the company already runs.

It started as the framework behind an internal tool for a sales planning team. This is a ground-up rewrite that keeps the ideas that worked and generalizes them, with two apps on top to prove it: **Forecast**, where a sales team reviews a market forecast before a deadline, and **Delivery**, a sprint board.

<p align="center">
  <img src="docs/img/demo.gif" alt="A sales manager edits volumes with the keyboard, comments a cell and marks programs as reviewed" width="100%">
</p>

## Declare a table, get an app

```python
from keel import Action, App, Has, Table, choice, date, integer, ref, text

campaigns = Table(
    "fc_campaigns",
    "Campaigns",
    [
        text("name", required=True, unique=True),
        ref("release_id", "fc_releases", title="Baseline release", readonly_on_update=True),
        date("deadline", required=True, help="Last day the sales team can change volumes"),
        choice("status", ("open", "closed"), default="open", readonly=True),
    ],
    inherit=(Has("fc_programs", "campaign_id"),),
    actions=(Action("close", "Close", run=close, checks=(is_open,), confirm="Nobody can edit it afterwards."),),
)
```

From that, Keel builds:

- **The schema on any engine.** Tables, foreign keys, unique constraints and indexes for SQLite, PostgreSQL, MySQL, SQL Server and Oracle, with the house columns every table gets: `id`, `created_at/by`, `updated_at/by`, `version` and `archived`.
- **The screens.** A dense list built for people who spend the day in it: a filter in every column header, sorting by clicking a header, the count and the pages always in sight at the top, Excel or CSV export of what is on screen. A record page with grouped fields, searchable dropdowns, the records linked to it, its history, its actions and *Duplicate*. A path that follows the tree of parents, a sidebar that hides to give the data the whole width, menus that fold, a command palette on <kbd>Ctrl K</kbd> and the server time of every page in the corner.
- **The rules.** Required fields, types, ranges, choices, unique values and combinations, references the person can actually see, and your own hooks before and after saving.
- **The trail.** Every write is versioned against lost updates and recorded field by field: who, when, what it was and what it became.

## Access as data, down to the row

```mermaid
flowchart LR
  P[Person] -->|assignment, with dates| S[Scope]
  S -->|belongs to| R[Role]
  R -->|C R U D E A per table| T[Permissions]
  S -->|field · operator · value| C[Row conditions]
  C -.->|inherited through and up the relations| T
```

A **role** says what a job can do in each table: create, read, update, delete, export and run actions, plus fields it never sees and fields it cannot change. A **scope** applies a role to a slice of the data with conditions such as *customer in Northwind, Halvard* or *owner is me*. Tables without conditions inherit them from their relatives, so restricting programs to two customers also restricts their volumes, comments and logs, and the campaigns that contain them.

Every scope is evaluated on its own and the results are combined, so two narrow scopes never add up to a wider one. Writes are checked before and after, so nobody can move a record out of their own reach. And when someone asks why they cannot see something, **Explain access** answers with their scopes, the rows they see and the exact SQL filter.

<table>
  <tr>
    <td><img src="docs/img/explain.png" alt="Explain access: scopes, visible rows and the SQL filter"></td>
    <td><img src="docs/img/matrix.png" alt="Permission matrix: roles by tables with C R U D E A letters"></td>
  </tr>
</table>

## Everything a company needs to control

| Area | What is there |
| --- | --- |
| People | Sign-in with Argon2id passwords, temporary lock after failed attempts, password policy, one-time reset links, registration with approval, sessions stored as hashes that people and admins can revoke |
| Roles | Roles per app, permissions per table, scopes with conditions on any field, assignments with start and end dates, a permission matrix and an access explainer |
| Catalog | Apps, tables, fields and actions registered by the installer, menus stored as data and editable from the app |
| Audit | Field-level history on every record, sign-ins and failures, exports, approvals, and page timings with query counts |
| Operations | Health page, one-click repair, `keel check` for CI, SQL export per engine for DBAs, outbox for every email sent |
| Security | CSRF on every form and HTMX call, strict Content Security Policy with no inline code, same-site cookies, open-redirect checks |

## The apps on top

**Forecast** copies a market release into a campaign so the sales team can review it program by program. The grid works like a spreadsheet: arrows to move, type to edit, <kbd>F2</kbd> to comment, totals that follow every change. Bulk actions apply a percentage, copy from another release, restore the baseline or mark programs as reviewed. Sales managers only see their customers or regions and only while the campaign is open; planners can still edit after the deadline. Metrics show progress, change against the baseline and who is working.

**Delivery** is a sprint board with a backlog. Cards move with drag and drop or with the arrow keys, and each move goes through the same permissions and audit as any other write.

<table>
  <tr>
    <td><img src="docs/img/grid.png" alt="The campaign grid"></td>
    <td><img src="docs/img/metrics.png" alt="Campaign metrics"></td>
  </tr>
  <tr>
    <td><img src="docs/img/record.png" alt="A record page with actions, related records and history"></td>
    <td><img src="docs/img/board.png" alt="The sprint board"></td>
  </tr>
</table>

## Run it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e .
keel demo
```

Open http://127.0.0.1:8000 and pick one of the demo accounts on the sign-in page. Each one sees a different slice: a superuser, a planner, two sales managers with different scopes and a read-only viewer. Everything runs locally on SQLite and nothing leaves your computer.

To use another engine, install its driver and point Keel at it:

```bash
pip install -e ".[postgres]"          # or mysql, mssql
export KEEL_DATABASE_URL="postgresql+psycopg://user:password@localhost/keel"
keel install --admin you@example.com
keel serve
```

| Command | What it does |
| --- | --- |
| `keel demo` | Installs the demo on a local SQLite file and starts the server |
| `keel install --admin EMAIL` | Creates or repairs tables, catalog, roles and menus; creates the first superuser |
| `keel check` | Compares the database with the apps and exits with 1 if something is missing |
| `keel sql postgresql` | Prints the whole schema for one engine, for a DBA to review |
| `keel uninstall APP` | Drops the tables of one app and removes it from the catalog |
| `keel outbox smtp://…` | Sends the queued emails |

Settings are `KEEL_*` environment variables or a `.env` file; see [`.env.example`](.env.example). Docker users can run `docker compose up` for the same demo on PostgreSQL.

## How it is built

```
keel/
  spec.py        the vocabulary: fields, tables, actions, roles, menus
  registry.py    apps to one SQLAlchemy schema, checked when the app starts
  access.py      grants, scopes and row filters
  crud.py        universal reads and writes: validation, scope checks, versions, audit
  filters.py     the filters typed in column headers, read the way people write them
  installer.py   plan, apply, check and uninstall on any engine
  core.py        the platform described with its own vocabulary
  web/           FastAPI pages, the path through the tree, Jinja templates, HTMX and a little JavaScript
forecast/        the reference app: campaigns, grid, metrics, CSV import
delivery/        a small second app: sprints and a board
tests/           pytest for every layer, Playwright for the browser
```

- **One source of truth.** The same declaration drives the DDL, the catalog, the forms, the validation and the permissions. Adding a field is one line.
- **SQL stays portable.** Queries are built with SQLAlchemy Core, never as strings, so the same code runs on every engine. CI runs the whole suite against SQLite, PostgreSQL, MySQL and SQL Server.
- **The platform eats its own cooking.** Users, roles, scopes, menus and the audit trail are ordinary tables declared with the same vocabulary, managed with the same screens.
- **Server-rendered.** No build step and no frontend framework: pages are HTML from Jinja, HTMX updates lists in place, and two small scripts give the grid and the board their feel.

More detail in [docs/architecture.md](docs/architecture.md). To build your own app on Keel, follow [docs/writing-an-app.md](docs/writing-an-app.md).

## Tests

```bash
pip install -e ".[dev]" && playwright install chromium
pytest                 # 134 tests: access, writes, installer, web flows, both apps
pytest -m e2e          # the app in Chromium: keyboard grid, palette, board, filters, and every screen at five sizes
KEEL_TEST_DATABASE_URL=postgresql+psycopg://… pytest   # the same suite on another engine
```

## License

© 2026 Alejandro Bueno. All rights reserved: you can read the code and run the demo to evaluate it, but not copy or redistribute it without permission. The company, customers and figures in the demo are invented.
