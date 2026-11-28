# Changelog

## 1.1.0

A layout for people who spend the day in it: the data gets the screen.

- Lists filter in each column header (text, numbers and dates with operators, choices, references by name or id), sort by clicking a header with the direction always visible, and keep the count, the pages and the page size at the top. The header row and the filters stay in sight while the rows scroll.
- Every page has the same head: what it is (table, record, new record, view, action), its name, one line about it and its buttons on the right.
- The path follows the tree of parents (`Table.parent`) and returns to the exact list a record was opened from; saving goes back there too.
- The sidebar hides and remembers it, menu groups fold and remember it, and a filter finds an item among many.
- Records show the tables linked to them and through which field, and can be duplicated.
- Every page shows the time it took and its query count.
- The Forecast grid fills the screen, with its filters in the header, options that narrow with the other filters, and the bulk actions in its bar. The Delivery board has four equal lanes that scroll on their own.
- Apps can bring a `logo`, a `stylesheet` and a favicon; a single installed app also dresses the sign-in page.
- The command palette waits for its list before acting on Enter.
- Browser tests check every main screen at five sizes for overflow, overlaps and off-centre text.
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
