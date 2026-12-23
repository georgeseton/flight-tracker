"""
Fresher delays, departures, gates and baggage belts from MyAirports (optional).

AeroDataBox's free plan only allows a few timetables a day, so when there's a
MyAirports key its data is laid over the stored timetable in between.

MyAirports answers from a cache and only then goes to fetch new data, so each
list is asked for twice, a few seconds apart. That makes 4 calls a check, and the
free plan allows 100 a day.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta
from pathlib import Path

from timetable import read_json, write_json

URL = "https://myairports.online/api/airports/{iata}/{path}"
DAILY_CALLS = 96
CALLS_PER_CHECK = 4
CHECK_MINUTES = 50
QUIET_BEFORE = 5        # no checks from midnight until this hour
FRESH_MINUTES = 3
REFRESH_SECONDS = 15    # how long it needs to fetch new data
# It uses some airlines' three-letter codes where the timetable has two
CODES = {"EZY": "U2", "EJU": "U2", "EZS": "U2", "TOM": "BY", "EXS": "LS", "RYR": "FR", "RUK": "RK"}


class Checker:
    """Decides when to check, and remembers calls so restarts can't overspend."""

    def __init__(self, path: Path):
        self.path = path
        self.calls = [datetime.fromisoformat(t) for t in read_json(path, [])]

    def due(self, now: datetime) -> bool:
        self.calls = [t for t in self.calls if t > now - timedelta(days=1)]
        return (now.hour >= QUIET_BEFORE and len(self.calls) + CALLS_PER_CHECK <= DAILY_CALLS
                and (not self.calls or now - self.calls[-1] >= timedelta(minutes=CHECK_MINUTES)))

    def note_call(self, now: datetime) -> None:
        self.calls.append(now)
        write_json(self.path, [t.isoformat() for t in self.calls])


def fetch(kind: str, get, parse_time, tz, sleep=time.sleep) -> tuple[list, datetime]:
    """Newest flights and when they were collected. `get` makes one call and returns its JSON."""
    path = "arrivals" if kind == "arr" else "departures"
    for attempt in range(2):
        data = get(path)
        at = parse_time(data.get("scrapedAt"))
        if at and datetime.now(tz) - at <= timedelta(minutes=FRESH_MINUTES):
            break
        if attempt == 0:
            sleep(REFRESH_SECONDS)
    if not at:
        raise ValueError("MyAirports didn't say how old its data is")
    return data.get("flights") or [], at


def split_number(number: str) -> tuple[str, str]:
    """'EZY2010', 'U2 2010' -> ('U2', '2010')"""
    m = re.fullmatch(r"([A-Z]{3}|[A-Z0-9]{2})\s*0*(\d+)[A-Z]?", (number or "").strip().upper())
    return (CODES.get(m[1], m[1]), m[2]) if m else ("", "")


def apply(kind: str, flights: list, at: datetime, table: list, parse_time) -> int:
    """Bring the stored timetable up to date. Returns how many flights were matched."""
    found = {}
    for f in flights:
        found.setdefault(split_number(f.get("flightNumber")), []).append(f)
    matched = 0
    for fl in table:
        key = split_number(fl["flight"])
        options = [(f, parse_time(f.get("scheduled"))) for f in found.get(key, []) if key[1]]
        f = next((f for f, sched in options if sched and abs(sched - fl["sched"]) <= timedelta(minutes=90)), None)
        if not f:
            continue
        matched += 1
        fl["gate"], fl["belt"] = (None, f.get("baggage")) if kind == "arr" else (f.get("gate"), None)
        if fl["fetched"] and at <= fl["fetched"]:
            continue    # the timetable is newer
        fl["checked"] = at
        status = (f.get("status") or "").lower()
        when = parse_time(f.get("actual")) or parse_time(f.get("estimated"))
        if status in ("arrived", "landed", "departed"):
            fl["status"] = "Arrived" if kind == "arr" else "Departed"
        elif status in ("cancelled", "canceled"):
            fl["status"] = "Canceled"
        elif status == "diverted":
            fl["status"] = "Diverted"
        elif fl["status"] == "Delayed":
            fl["status"] = "Expected"   # the new time says whether it still is
        # its "boarding" covers flights hours away, so that isn't used
        if when:
            fl["revised"] = when
    return matched
