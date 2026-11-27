"""A made-up vehicle market, deterministic for a given seed: the demo data and the sample CSV."""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date

CUSTOMERS = {
    "Northwind Motors": "Northwind",
    "Halvard Automotive": "Halvard",
    "Aurora Mobility": "Aurora",
    "Kestrel Cars": "Kestrel",
    "Sable & Finch": "Sable",
    "Orion Vehicle Group": "Orion",
    "Tamarind Motors": "Tamarind",
    "Lumen Electric": "Lumen",
}
PLANTS = {
    "Europe": [
        ("Spain", "Valencia"),
        ("Germany", "Leipzig"),
        ("France", "Douai"),
        ("Czechia", "Mladá Boleslav"),
        ("Poland", "Gliwice"),
    ],
    "North America": [
        ("United States", "Spartanburg"),
        ("Mexico", "Puebla"),
        ("Canada", "Oakville"),
        ("United States", "Chattanooga"),
    ],
    "South America": [("Brazil", "São Bernardo"), ("Argentina", "Córdoba"), ("Brazil", "Resende")],
    "Greater China": [("China", "Changchun"), ("China", "Ningbo"), ("China", "Chongqing")],
    "South Asia": [("India", "Pune"), ("India", "Chennai"), ("Thailand", "Rayong")],
    "Japan & Korea": [("Japan", "Toyota City"), ("South Korea", "Ulsan")],
}
PLATFORMS = ["Atlas", "Vela", "Nimbus", "Sierra", "K2", "Meridian", "Arc EV", "Tern"]
SYLLABLES = ["ka", "ro", "vi", "la", "no", "te", "sa", "mi", "do", "ze", "lu", "ra", "pe", "ti", "on", "ar"]


@dataclass
class Line:
    code: str
    customer: str
    region: str
    country: str
    plant: str
    brand: str
    nameplate: str
    platform: str
    sop: date | None
    eop: date | None
    volumes: dict[int, int] = field(default_factory=dict)


def curve(year: int, sop: date, eop: date, peak: int) -> int:
    """Ramp up for two years, plateau, ramp down in the last two."""
    start, end = sop.year + sop.month / 12, eop.year + eop.month / 12
    if year + 1 <= start or year >= end:
        return 0
    share = min(1.0, year + 1 - start) * min(1.0, end - year)
    rise = min(1.0, (year + 1 - start) / 2.2)
    fall = min(1.0, (end - year) / 2.0)
    return round(peak * share * min(rise, fall) / 100) * 100


def lines(first: int = 2026, last: int = 2035, count: int = 140, seed: int = 7, drift: float = 0.0) -> list[Line]:
    rng = random.Random(seed)
    names: set[str] = set()
    out = []
    for n in range(count):
        customer = rng.choice(list(CUSTOMERS))
        region = rng.choices(list(PLANTS), weights=[5, 4, 2, 4, 2, 2])[0]
        country, plant = rng.choice(PLANTS[region])
        while (name := "".join(rng.choice(SYLLABLES) for _ in range(rng.choice((2, 3)))).capitalize()) in names:
            pass
        names.add(name)
        sop = date(rng.randint(first - 5, last - 3), rng.choice((1, 3, 4, 6, 9, 10, 11)), 1)
        eop = date(min(sop.year + rng.randint(5, 9), last + 4), rng.choice((3, 6, 7, 12)), 1)
        peak = rng.choice((18, 30, 45, 60, 80, 110, 150, 220)) * 1000
        peak = int(peak * (1 + drift * rng.uniform(-1, 1)))
        brand = (
            CUSTOMERS[customer]
            if rng.random() < 0.7
            else f"{CUSTOMERS[customer]} {rng.choice(['Sport', 'Pro', 'One'])}"
        )
        line = Line(
            f"{CUSTOMERS[customer][:2].upper()}-{n + 1:03d}-{region[:2].upper()}",
            customer,
            region,
            country,
            plant,
            brand,
            name,
            rng.choice(PLATFORMS),
            sop,
            eop,
        )
        line.volumes = {y: curve(y, sop, eop, peak) for y in range(first, last + 1)}
        out.append(line)
    return out
