"""Demo data: two releases, two campaigns, five people with different access and some work already done."""

from __future__ import annotations

import random
from datetime import date, timedelta

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from keel.access import Principal
from keel.crud import Repo
from keel.db import new_id, now
from keel.registry import Registry
from keel.security import hash_password

PASSWORD = "keel-demo-2026"
PEOPLE = [
    ("admin@keel.dev", "Ada Admin", True),
    ("planner@keel.dev", "Paul Planner", False),
    ("nora@keel.dev", "Nora North", False),
    ("sam@keel.dev", "Sam South", False),
    ("vera@keel.dev", "Vera Viewer", False),
]


def load(conn: Connection, registry: Registry) -> None:
    from forecast import campaigns, releases
    from forecast.market import lines

    t, moment = registry.tables, now()
    secret = hash_password(PASSWORD)
    users = {}
    for address, name, superuser in PEOPLE:
        found = conn.execute(sa.select(t["iam_users"].c.id).where(t["iam_users"].c.email == address)).scalar()
        users[address] = found or new_id(
            conn.execute(
                t["iam_users"]
                .insert()
                .values(
                    email=address,
                    name=name,
                    password_hash=secret,
                    status="active",
                    is_superuser=superuser,
                    created_at=moment,
                )
            )
        )
    admin = users["admin@keel.dev"]
    repo = Repo(conn, registry, Principal(admin, superuser=True))

    q2 = repo.create(
        "fc_releases",
        {
            "name": "Market outlook 2026 Q2",
            "published_on": date(2026, 5, 15),
            "first_year": 2026,
            "last_year": 2035,
            "source": "Market intelligence",
        },
    )
    q3 = repo.create(
        "fc_releases",
        {
            "name": "Market outlook 2026 Q3",
            "published_on": date(2026, 8, 14),
            "first_year": 2026,
            "last_year": 2035,
            "source": "Market intelligence",
        },
    )
    releases.store(conn, registry, q2, lines(seed=7, drift=0.0), admin)
    releases.store(conn, registry, q3, lines(seed=7, drift=0.12), admin)

    today = date.today()
    old = campaigns.create(
        repo,
        {
            "name": "Budget 2026",
            "release_id": q2,
            "first_year": 2026,
            "last_year": 2033,
            "deadline": today - timedelta(days=60),
        },
    )
    new = campaigns.create(
        repo,
        {
            "name": "Budget 2027",
            "release_id": q3,
            "first_year": 2027,
            "last_year": 2034,
            "deadline": today + timedelta(days=12),
            "notes": "Focus on the electric programs and anything starting before 2029.",
        },
    )

    ids = {n: i for i, n in conn.execute(sa.select(t["fc_customers"].c.id, t["fc_customers"].c.name)).all()}
    regions = {n: i for i, n in conn.execute(sa.select(t["fc_regions"].c.id, t["fc_regions"].c.name)).all()}
    roles = {n: i for i, n in conn.execute(sa.select(t["iam_roles"].c.id, t["iam_roles"].c.name)).all()}
    fields = {
        (tb, f): i
        for i, f, tb in conn.execute(
            sa.select(t["sys_fields"].c.id, t["sys_fields"].c.name, t["sys_tables"].c.name).join(t["sys_tables"])
        ).all()
    }

    def scope(role: str, name: str, conditions: list[tuple[str, str, str, str]]) -> int:
        scope_id = repo.create("iam_scopes", {"role_id": roles[role], "name": name})
        for table, field, operator, value in conditions:
            repo.create(
                "iam_conditions",
                {"scope_id": scope_id, "field_id": fields[(table, field)], "operator": operator, "value": value},
            )
        return scope_id

    north = scope(
        "Sales manager",
        "Northwind and Halvard",
        [
            ("fc_programs", "customer_id", "in", f"{ids['Northwind Motors']},{ids['Halvard Automotive']}"),
            ("fc_campaigns", "status", "=", "open"),
        ],
    )
    south = scope(
        "Sales manager",
        "South America",
        [
            ("fc_programs", "region_id", "=", str(regions["South America"])),
            ("fc_campaigns", "status", "=", "open"),
        ],
    )
    for address, scope_id in (
        ("planner@keel.dev", _everything(conn, registry, roles["Planner"])),
        ("nora@keel.dev", north),
        ("sam@keel.dev", south),
        ("vera@keel.dev", _everything(conn, registry, roles["Viewer"])),
    ):
        repo.create("iam_assignments", {"user_id": users[address], "scope_id": scope_id})

    _work(conn, registry, old, users["planner@keel.dev"], closed=True)
    _work(conn, registry, new, users["nora@keel.dev"], customers=[ids["Northwind Motors"], ids["Halvard Automotive"]])
    _work(conn, registry, new, users["sam@keel.dev"], region=regions["South America"])
    repo.audit("demo", None, None, None)

    pending = new_id(
        conn.execute(
            t["iam_users"]
            .insert()
            .values(
                email="riley@keel.dev", name="Riley Rivera", password_hash=secret, status="pending", created_at=moment
            )
        )
    )
    conn.execute(
        t["iam_requests"]
        .insert()
        .values(
            user_id=pending,
            role_id=roles["Sales manager"],
            message="I cover Kestrel Cars in Europe from next month.",
            created_at=moment,
            created_by=pending,
        )
    )


def _everything(conn: Connection, registry: Registry, role_id: int) -> int:
    s = registry.table("iam_scopes")
    return int(conn.execute(sa.select(s.c.id).where(s.c.role_id == role_id, s.c.name == "Everything")).scalar_one())


def _work(
    conn: Connection,
    registry: Registry,
    campaign_id: int,
    user: int,
    customers: list[int] | None = None,
    region: int | None = None,
    closed: bool = False,
) -> None:
    """Simulates a few days of reviewing: edits, comments and reviewed programs."""
    from forecast.campaigns import log

    t, rng = registry.tables, random.Random(campaign_id * 31 + user)
    p, v = t["fc_programs"], t["fc_volumes"]
    query = sa.select(p.c.id).where(p.c.campaign_id == campaign_id)
    if customers:
        query = query.where(p.c.customer_id.in_(customers))
    if region:
        query = query.where(p.c.region_id == region)
    programs: list[int] = list(conn.execute(query.order_by(p.c.id)).scalars())
    events = []
    for program_id in rng.sample(programs, k=max(1, len(programs) * 2 // 3)):
        cells = conn.execute(sa.select(v).where(v.c.program_id == program_id, v.c.volume > 0)).all()
        for cell in rng.sample(cells, k=min(len(cells), rng.randint(1, 3))):
            value = max(0, round(cell.volume * rng.uniform(0.82, 1.18) / 100) * 100)
            conn.execute(
                v.update()
                .where(v.c.id == cell.id)
                .values(volume=value, updated_by=user, updated_at=now(), version=v.c.version + 1)
            )
            events.append(
                {
                    "campaign_id": campaign_id,
                    "program_id": program_id,
                    "year": cell.year,
                    "code": "VOLUME_EDIT",
                    "old_value": cell.volume,
                    "new_value": value,
                }
            )
            if rng.random() < 0.18:
                conn.execute(
                    t["fc_comments"]
                    .insert()
                    .values(
                        volume_id=cell.id,
                        author_id=user,
                        created_by=user,
                        created_at=now(),
                        body=rng.choice(
                            [
                                "The customer confirmed a second shift from this year.",
                                "Launch moved by one quarter, so the ramp-up is slower.",
                                "Lower take rate after the price increase.",
                                "Export volumes to the Middle East are now included.",
                            ]
                        ),
                    )
                )
        if rng.random() < 0.55:
            conn.execute(
                p.update().where(p.c.id == program_id).values(reviewed=True, reviewed_by=user, reviewed_on=date.today())
            )
            events.append({"campaign_id": campaign_id, "program_id": program_id, "code": "PROGRAM_REVIEW"})
    log(conn, registry, user, events)
    e = t["fc_events"]
    for days, ids in enumerate(
        _chunks(
            list(
                conn.execute(sa.select(e.c.id).where(e.c.campaign_id == campaign_id, e.c.created_by == user)).scalars()
            ),
            6,
        )
    ):
        conn.execute(
            e.update().where(e.c.id.in_(ids)).values(created_at=now() - timedelta(days=days, hours=rng.randint(0, 8)))
        )
    if closed:
        c = t["fc_campaigns"]
        conn.execute(c.update().where(c.c.id == campaign_id).values(status="closed"))
        log(conn, registry, user, [{"campaign_id": campaign_id, "code": "CAMPAIGN_CLOSE"}])


def _chunks(items: list[int], parts: int) -> list[list[int]]:
    size = max(1, len(items) // parts + 1)
    return [items[i : i + size] for i in range(0, len(items), size)]
