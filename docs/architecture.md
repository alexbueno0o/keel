# Architecture

How Keel is put together, for anyone who wants to understand it, maintain it or build on it.

## The idea

An app is a list of declarations. The kernel reads them once at start-up and uses the same objects for everything else:

```
          ┌──────────────────────────┐
          │ App: tables, roles, menus │   keel/spec.py
          └─────────────┬────────────┘
                        ▼
          ┌──────────────────────────┐
          │ Registry                  │   one SQLAlchemy MetaData, validated
          └──┬─────────┬─────────┬───┘
             ▼         ▼         ▼
       Installer     Repo      Web pages
       DDL, catalog  reads and list, record, actions,
       roles, menus  writes    exports, admin screens
```

Nothing is generated as code. Adding a field to a declaration adds the column on the next `keel install`, the input on the form, its validation, its row in the catalog and its place in the audit trail.

## Declarations (`keel/spec.py`)

| Object | Holds |
| --- | --- |
| `Field` | Name, type (`text`, `longtext`, `int`, `decimal`, `bool`, `date`, `datetime`, `choice`, `ref`, `email`), required, unique, default, help, read-only rules, automatic fill (`user`, `now`), range, form group |
| `Table` | Fields, record name, list columns, search fields, order, unique combinations, inheritance rules, actions, hooks |
| `Action` | A job (`run`) or a screen (`view`) on a table or a record, with confirmation, inputs, file upload and checks that can disable it with a reason |
| `Role`, `Scope` | What an app ships with: operations per table, read-only and hidden fields, default scopes and their conditions |
| `Menu` | Sidebar sections: table names or `(title, path)` pairs |
| `App` | All of the above plus an optional router, templates, static files, demo data and screens with the permission they need |

Every table receives the same house columns after its own: `id`, `created_at`, `created_by`, `updated_at`, `updated_by`, `version` and `archived`.

## House rules

These are the conventions every app follows. The registry enforces the ones a machine can check.

- **Names.** Tables and fields are lowercase `snake_case`, at most 48 characters. Tables start with a prefix per app: `sys_` catalog, `iam_` identity and access, `aud_` audit, `fc_` Forecast, `dv_` Delivery. References end in `_id` and point to `id`.
- **Unique means required.** Engines disagree about several `NULL` values in a unique column, so a unique field must be required.
- **Nothing is deleted from a screen.** Deleting archives (`archived = true`). Lists hide archived rows; the record keeps its history and can be restored. Purges are explicit actions with their own checks.
- **Every write has a version.** Updates carry the version the person loaded; if somebody saved in between, the write is refused and the message says who and when.
- **Portable SQL only.** Queries are SQLAlchemy Core expressions. No vendor functions, no string concatenation, `ORDER BY` whenever there is paging, `LIKE` with an explicit escape, booleans compared with `true()`.
- **Roles and menus belong to the administrators.** The installer creates what an app ships with once and never overwrites it.
- **Repairs are additive.** The installer creates missing tables and columns and reports columns it does not know. It never drops or alters what is there.
- **Times are UTC** without time zone, rounded to the second, so every engine stores them the same way.

## Access (`keel/access.py`)

```
iam_users ─< iam_assignments >─ iam_scopes >─ iam_roles ─< iam_permissions >─ sys_tables
             (valid_from/to)        │                         (operations, actions,
                                    └─< iam_conditions         hidden, read-only fields)
                                         (field, operator, value)
```

When a page opens, `load_principal` reads the person's active assignments in three queries and builds a `Principal`: one `Grant` per scope, each with the permissions of its role and its conditions.

- **Operations** are the union over scopes: `C` create, `R` read, `U` update, `D` delete (archive), `E` export, `A` actions (optionally limited to a list of codes).
- **Hidden and read-only fields** apply only when every scope that grants the operation agrees, so a second role can open what the first one closed.
- **Rows** come from `Rows.filter(table, op)`: the OR over the scopes that grant `op`, where each scope contributes the AND of its own conditions on that table plus what the table inherits:
  - `Through("program_id")`: rows whose parent is visible to the same scope.
  - `Has("fc_programs", "campaign_id")`: rows with at least one visible child.
  - Cycles stop: a table already on the path is not visited again.
- **Superusers** skip all of it.

Evaluating each scope on its own matters. Someone who is a sales manager for Northwind and a viewer of closed campaigns sees Northwind's open programs and every closed campaign, never every open program because two filters were mixed.

`describe` and the **Explain access** screen show this per person and table, with the number of rows visible and the compiled SQL for the current engine.

## Reads and writes (`keel/crud.py`)

`Repo` binds a connection, the registry and a principal. Every method goes through the same steps.

**Reading:** check the operation, add the row filter, hide archived rows, then search, filter, sort and page. Names of related records are resolved in one query per referenced table.

**Writing:**

1. Check the operation (`C`, `U` or `D`) and, for updates, that the row is visible for `U`.
2. Keep only writable fields: not read-only for the table or the role, not hidden, and not one of the person's own condition fields on update.
3. Coerce each value from the form and validate type, length, range, choices, required, unique values and combinations, and that references point to records the person can see.
4. Run `before_save`, which can change values or reject with a message per field.
5. Write with `version = version + 1` and `WHERE version = :loaded`; no row means a conflict.
6. Check that the row is still inside the person's scope (the write-side `WITH CHECK`); if not, the transaction is rolled back.
7. Record the field-level diff in `aud_events` and run `after_save`, in the same transaction.

Web pages wrap each write in a savepoint, so a rejected save rolls back cleanly and the form comes back with its messages while the rest of the request still commits.

## The web layer (`keel/web/`)

- **One transaction per request.** The `open_web` dependency opens it, loads the session and the principal, and commits only if the page succeeds, before the response leaves. Pages take it through `anyone` or `signed_in`.
- **Universal pages** in `pages_tables.py` serve any table: `/t/{table}` (list), `/t/{table}/new`, `/t/{table}/{id}`, archive and restore, `/t/{table}/actions/{code}`, `/t/{table}/{id}/actions/{code}`, `/t/{table}/options` (searchable dropdowns) and `/t/{table}/export.{csv,xlsx}`.
- **One layout for every screen.** A top bar with the path, the time the page took and the palette; a head that says what the page is (table, record, new record, view, action), its name and a line about it, with the buttons always on the right; then the data, which gets the rest of the height. Lists scroll inside their frame, so the header row, the filters and the pager stay in sight. The sidebar hides with `[` and remembers it; menu groups fold and a filter finds an item among many.
- **The path follows the tree** (`trail.py`). A record hangs from its parent reference (declared with `parent`, or the first required one), so a scope shows *Home › Administration › Roles › Sales manager › Scopes › Northwind*, however the person got there. A list filtered by its parent shows that parent in the path and pins the filter; going up removes it. Lists pass `back` to the records they open, so saving returns to the same page, sort and filters.
- **Filters in the column headers** (`filters.py`): text contains, numbers with `>`, `<`, `=` and `a..b`, dates by year, month or day with the same operators, choices and yes/no as lists, references by name or `#id`. They are plain query parameters (`c.name`), so a filtered list is a link.
- **Apps add routers** for their own screens and reuse the same context, head, trail, templates and macros. An app's `logo`, `stylesheet` and `favicon.svg` dress its pages; when it is the only app installed they dress the sign-in page too.
- **Templates** are Jinja with a shared `macros.html` for widgets, cells and icons. Apps can override any template by shipping one with the same name.
- **JavaScript** is small and progressive: HTMX for lists, `keel.js` for the palette, dropdowns, dialogs, shortcuts and toasts, and one script per app screen that needs more.
- **Security.** Double-submit CSRF token on every form and HTMX call, sessions as random tokens stored as SHA-256, Argon2id passwords, lockout after repeated failures, strict CSP with no inline scripts or styles, `SameSite=Lax` cookies, local redirects only.
- **Measurements.** A middleware times each page, counts its queries and stores them in `aud_timings` off the request thread. Every page shows its own time and query count in the top bar; the Health page lists the slowest ones.

## Installer (`keel/installer.py`)

| Step | What happens |
| --- | --- |
| `plan` | Inspects the database and lists tables to create, columns to add and columns nobody declares |
| `apply` | Runs the plan, upserts the catalog (`sys_apps`, `sys_tables`, `sys_fields`, `sys_actions`), creates the roles, scopes and menus each app ships with if they are missing, creates the first superuser and loads demo data on request |
| `check` | The plan plus catalog and superuser checks, without changing anything. `keel check` exits with 1 when there is work to do, so CI or a deployment can stop early |
| `ddl` | The whole schema for an engine without connecting to it |
| `uninstall` | Removes an app's catalog rows, roles, menus and permissions, then drops its tables in dependency order |

Added columns are nullable unless they have a server default, so a repair never fails on a table that already has rows.

## Tests

| Folder | Covers |
| --- | --- |
| `test_spec.py` | Declarations are validated; the DDL compiles for every engine |
| `test_access.py` | Operations, hidden and read-only fields, every operator, scopes evaluated one by one, inheritance |
| `test_crud.py` | Validation, unique rules, conflicts, scope checks before and after writing, audit |
| `test_security.py` | Hashing, password policy, lockout, sessions, one-time links |
| `test_web_*.py`, `test_admin.py` | Sign-in, registration, reset, CSRF, headers, lists, forms, exports, actions, matrix, explainer, repair |
| `test_forecast.py`, `test_delivery.py` | Both apps end to end through HTTP |
| `test_cli.py` | Commands, settings, outbox delivery |
| `e2e/` | Chromium: palette, searchable dropdowns, keyboard grid, comments, bulk bar, board, dark theme, phone layout, no console errors |

The suite runs against any engine with `KEEL_TEST_DATABASE_URL`; CI does it for SQLite, PostgreSQL, MySQL and SQL Server.
