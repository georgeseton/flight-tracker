"""
Stored timetable, so the board stays inside AeroDataBox's free plan.

One AeroDataBox call covers 12 hours of flights and costs 2 units; the free plan
gives 400 units a month. So the board makes a few calls a day at fixed times,
keeps the flights in flights.json, and gets landings and departures from the free
aircraft feed (see live.py) in between.

The same file records every call, so restarts don't cost anything and the
allowance can't be overspent.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

UNITS_PER_CALL = 2
ALLOWANCE_DAYS = 31      # rolling, so it holds whatever day the plan renews
SPARE_UNITS = 10         # never spend the last few
EXTRA_CALLS = 8          # early calls allowed per 31 days, on top of the fixed times
EXTRA_GAP = 45           # minutes between an early call and the calls either side
WINDOW_BACK = 60         # minutes before now that each call covers
WINDOW_LENGTH = 720      # minutes in total (the API's maximum)
KEEP_HOURS = 6           # how long old flights stay in the file
RETRY_MINUTES = (15, 30, 60)  # after a failed call; then wait for the next fetch time
TIME_FIELDS = ("sched", "revised", "fetched", "checked")


def write_json(path: Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(path)


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):  # missing, or damaged by a power cut
        return default


def _pack(fl: dict) -> dict:
    out = {**fl, **{k: fl[k].isoformat() if fl.get(k) else None for k in TIME_FIELDS}}
    if fl.get("live"):
        out["live"] = {k: v.isoformat() if isinstance(v, datetime) else v for k, v in fl["live"].items()}
    return out


def _unpack(fl: dict) -> dict:
    out = {**fl, **{k: datetime.fromisoformat(fl[k]) if fl.get(k) else None for k in TIME_FIELDS}}
    if fl.get("live"):
        out["live"] = {k: datetime.fromisoformat(v) if v and k in ("seen", "at") else v
                       for k, v in fl["live"].items()}
    return out


def merge(old: list, new: list, now: datetime) -> list:
    """Replace the stretch of timetable the call covered, keeping what we've seen live."""
    start = now - timedelta(minutes=WINDOW_BACK)
    end = start + timedelta(minutes=WINDOW_LENGTH)
    fresh = []
    for fl in new:
        if not fl["sched"]:
            continue
        # a flight can be retimed, so match on number and roughly the same time
        before = [f for f in old if f["flight"] == fl["flight"]
                  and abs(f["sched"] - fl["sched"]) < timedelta(hours=3)]
        kept = {k: next((f[k] for f in before if f.get(k)), None) for k in ("live", "gate", "belt")}
        fresh.append({**fl, "fetched": now, "checked": None, **kept})
    have = {(f["flight"], f["sched"]) for f in fresh}
    kept = [f for f in old if (f["flight"], f["sched"]) not in have
            and now - timedelta(hours=KEEP_HOURS) < f["sched"]
            and not start < f["sched"] < end]
    return sorted(kept + fresh, key=lambda f: f["sched"])


class Timetable:
    def __init__(self, path: Path, fetch_times: list, monthly_units: int):
        self.path = path
        self.fetch_times = sorted(fetch_times)
        self.monthly_units = monthly_units
        saved = read_json(path, {})
        self.arr = [_unpack(f) for f in saved.get("arr", [])]
        self.dep = [_unpack(f) for f in saved.get("dep", [])]
        self.calls = [datetime.fromisoformat(t) for t in saved.get("calls", [])]
        self.extras = [datetime.fromisoformat(t) for t in saved.get("extras", [])]
        self.last_ok = datetime.fromisoformat(saved["last_ok"]) if saved.get("last_ok") else None
        self.failures = 0
        self.last_failure = None

    def save(self) -> None:
        write_json(self.path, {
            "arr": [_pack(f) for f in self.arr], "dep": [_pack(f) for f in self.dep],
            "calls": [t.isoformat() for t in self.calls],
            "extras": [t.isoformat() for t in self.extras],
            "last_ok": self.last_ok.isoformat() if self.last_ok else None})

    # ---- allowance

    def units_used(self, now: datetime) -> int:
        cutoff = now - timedelta(days=ALLOWANCE_DAYS)
        self.calls = [t for t in self.calls if t > cutoff]
        return len(self.calls) * UNITS_PER_CALL

    def can_afford(self, now: datetime) -> bool:
        return self.units_used(now) + UNITS_PER_CALL <= self.monthly_units - SPARE_UNITS

    # ---- when to call

    def last_slot(self, now: datetime) -> datetime:
        """The most recent fetch time that has passed."""
        slots = []
        for day in (now - timedelta(days=1), now):
            for hhmm in self.fetch_times:
                h, m = map(int, hhmm.split(":"))
                slots.append(day.replace(hour=h, minute=m, second=0, microsecond=0))
        return max(s for s in slots if s <= now)

    def due(self, now: datetime) -> bool:
        slot = self.last_slot(now)
        if self.last_ok and self.last_ok >= slot:
            return False
        if self.last_failure and self.last_failure >= slot:
            if self.failures > len(RETRY_MINUTES):
                return False
            return now >= self.last_failure + timedelta(minutes=RETRY_MINUTES[self.failures - 1])
        self.failures = 0
        return True

    def can_call_early(self, now: datetime) -> bool:
        """Is there room for a call before the next fetch time?"""
        self.extras = [t for t in self.extras if t > now - timedelta(days=ALLOWANCE_DAYS)]
        gap = timedelta(minutes=EXTRA_GAP)
        return (len(self.extras) < EXTRA_CALLS and self.can_afford(now)
                and bool(self.last_ok) and self.last_ok >= self.last_slot(now)
                and now - self.last_ok >= gap
                and all(now - t >= gap for t in self.extras)
                and self.last_slot(now + gap) == self.last_slot(now))

    # ---- recording calls

    def start_call(self, now: datetime, early: bool = False) -> None:
        """Written down before calling, so a crash or power cut can't hide a call."""
        self.calls.append(now)
        if early:
            self.extras.append(now)
        self.save()

    def succeeded(self, arr: list, dep: list, now: datetime) -> None:
        self.arr, self.dep = merge(self.arr, arr, now), merge(self.dep, dep, now)
        self.last_ok, self.failures, self.last_failure = now, 0, None
        self.save()

    def failed(self, now: datetime, refund: bool) -> None:
        if refund and self.calls:
            self.calls.pop()
        self.failures += 1
        self.last_failure = now
        self.save()
