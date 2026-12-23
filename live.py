"""
Live aircraft around the airport, from free community ADS-B feeds.

The feeds say where each aircraft is but not which flight it is, and most airlines
at Manchester transmit a callsign unlike the flight number (Jet2's LS 896 might be
EXS79MW). So each callsign's route is looked up in the open VRS route data, then
matched to the timetable by airline, other airport and time.

    adsb.fi          positions - personal, non-commercial use, 1 request a second
    adsb.lol         positions if adsb.fi is down, and the route files
"""
from __future__ import annotations

import re
import urllib.error
from datetime import datetime, timedelta
from pathlib import Path

from timetable import read_json, write_json

RADIUS_NM = 60
FEEDS = [
    ("adsb.fi", "https://opendata.adsb.fi/api/v3/lat/{lat}/lon/{lon}/dist/{nm}"),
    ("adsb.lol", "https://api.adsb.lol/v2/point/{lat}/{lon}/{nm}"),
]
ROUTE_URL = "https://vrs-standing-data.adsb.lol/routes/{two}/{callsign}.json"
ROUTE_DAYS = 14          # look a callsign up again after this long
LOOKUPS_PER_POLL = 10
MAX_ALTITUDE = 25000     # higher than this within 60 nm is just passing over
APPROACH_NM = 40
AIRFIELD_NM = 2.5
LANDING_NM = 8           # this close and low, it is landing here whatever its usual route
LANDING_ALTITUDE = 3000
LIVE_MINUTES = 10        # how long a sighting still counts as live

# Airlines whose flights are flown under a sister company's callsign
FAMILIES = [
    {"EZY", "EJU", "EZS"},                # easyJet
    {"RYR", "RUK", "RYS", "LDA"},         # Ryanair
    {"BAW", "SHT", "CFE", "EFW"},         # British Airways
    {"EIN", "EAI", "EAG", "EUK"},         # Aer Lingus and its regional flights
    {"DLH", "CLH"}, {"SAS", "SZS"},       # Lufthansa, SAS
]


def same_airline(a: str, b: str) -> bool:
    return bool(a and b) and (a == b or any(a in f and b in f for f in FAMILIES))


def fetch_aircraft(fetch_json, lat: float, lon: float) -> tuple[str, list]:
    errors = []
    for name, url in FEEDS:
        try:
            data = fetch_json(url.format(lat=lat, lon=lon, nm=RADIUS_NM))
            return name, data.get("ac") or data.get("aircraft") or []
        except Exception as e:
            errors.append(f"{name}: {e}")
    raise RuntimeError("; ".join(errors))


class Routes:
    """callsign -> list of ICAO airports in order ([] when nobody knows)."""

    def __init__(self, path: Path):
        self.path = path
        self.cache = read_json(path, {})

    def lookup(self, callsigns: list, fetch_json, now: datetime) -> None:
        cutoff = (now - timedelta(days=ROUTE_DAYS)).isoformat()
        wanted = [c for c in callsigns if self.cache.get(c, {}).get("at", "") < cutoff][:LOOKUPS_PER_POLL]
        for cs in wanted:
            try:
                codes = fetch_json(ROUTE_URL.format(two=cs[:2], callsign=cs)).get("airport_codes") or ""
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    break       # trouble at their end - try again next time
                codes = ""
            except Exception:
                break
            self.cache[cs] = {"at": now.isoformat(), "route": codes.split("-") if "-" in codes else []}
        if wanted:
            self.cache = {c: r for c, r in self.cache.items() if r["at"] >= cutoff}
            write_json(self.path, self.cache)

    def get(self, callsign: str) -> list:
        return self.cache.get(callsign, {}).get("route", [])


def simplify(ac: dict) -> dict | None:
    """The parts of a feed record we use, or None if it can't be a flight of ours."""
    callsign = (ac.get("flight") or "").strip().upper()
    alt, dist = ac.get("alt_baro"), ac.get("dst")
    if not re.fullmatch(r"[A-Z]{3}\d[A-Z0-9]*", callsign) or alt is None or dist is None:
        return None
    if (ac.get("seen_pos") or 0) > 60:
        return None
    ground = alt == "ground"
    if not ground and alt > MAX_ALTITUDE:
        return None
    if ground and dist > AIRFIELD_NM:
        return None     # on the ground at another airport
    return {"callsign": callsign, "hex": (ac.get("hex") or "").lower(), "ground": ground,
            "alt": 0 if ground else alt, "dist": dist, "speed": ac.get("gs") or 0,
            "climb": ac.get("baro_rate") or 0, "type": (ac.get("t") or "").upper()}


def is_done(fl: dict) -> bool:
    return (fl.get("live") or {}).get("phase") in ("landed", "departed")


def _expected(fl: dict) -> datetime:
    return fl["revised"] or fl["sched"]


def _in_time(fl: dict, now: datetime) -> bool:
    """Up to 45 minutes early, or 4 hours late."""
    return timedelta(minutes=-45) <= now - _expected(fl) <= timedelta(hours=4)


def _possible(ac: dict, kind: str) -> bool:
    """Is it moving the right way to be arriving / departing?"""
    if ac["ground"] or ac["alt"] > 10000:
        return True
    return ac["climb"] < 500 if kind == "arr" else ac["climb"] > -500


def match(ac: dict, arr: list, dep: list, route: list, airport: str, now: datetime):
    """Which flight is this aircraft? Returns (kind, flight) or None."""
    open_flights = [(k, f) for k, flights in (("arr", arr), ("dep", dep)) for f in flights
                    if _in_time(f, now) and not f["status"].lower().startswith("cancel")
                    and _possible(ac, k)]
    # already following it
    for k, f in open_flights:
        lv = f.get("live")
        if lv and lv["hex"] == ac["hex"] and lv["callsign"] == ac["callsign"]:
            return k, f
    open_flights = [(k, f) for k, f in open_flights if not f.get("live")
                    or (not is_done(f) and now - f["live"]["seen"] > timedelta(minutes=LIVE_MINUTES))]

    def closest(options):
        options = sorted(options, key=lambda o: abs(now - _expected(o[1])))
        if len(options) > 1 and (abs(_expected(options[0][1]) - _expected(options[1][1]))
                                 < timedelta(minutes=20)):
            return None     # two nearly identical flights: don't guess
        return options[0] if options else None

    # the timetable names this callsign, or the callsign is just the flight number
    exact = [(k, f) for k, f in open_flights if ac["callsign"] in
             (f["callsign"], f["airline_icao"] + re.sub(r"^\S+\s+0*", "", f["flight"]))]
    if exact:
        return closest(exact)

    if route:
        if airport not in route:
            # usually just passing, but it could be diverted, or the route out of date
            landing = ac["dist"] <= LANDING_NM and ac["alt"] <= LANDING_ALTITUDE
            return closest([(k, f) for k, f in open_flights
                            if k == "arr" and ac["hex"] and f["hex"] == ac["hex"]]) if landing else None
        i = route.index(airport)
        before, after = set(route[:i]), set(route[i + 1:])
        return closest([(k, f) for k, f in open_flights
                        if same_airline(f["airline_icao"], ac["callsign"][:3])
                        and f["place_icao"] in (before if k == "arr" else after)])

    # no known route: the timetable sometimes names the actual aircraft
    if ac["hex"]:
        return closest([(k, f) for k, f in open_flights if f["hex"] == ac["hex"]])
    return None


def observe(kind: str, fl: dict, ac: dict, now: datetime) -> bool:
    """Update a flight from a sighting. True if its phase changed."""
    old = fl.get("live") or {}
    if is_done(fl):
        return False
    recent = bool(old) and now - old["seen"] <= timedelta(minutes=20)
    at = None
    if kind == "arr":
        if ac["ground"]:
            # Only a landing if we saw it flying, or it's still rolling fast: a parked
            # aircraft can go on sending the callsign of its last flight.
            flew = recent and old["phase"] in ("inbound", "approaching")
            if not flew and ac["speed"] < 30:
                return False
            phase, at = "landed", now
        else:
            phase = "approaching" if ac["dist"] <= APPROACH_NM else "inbound"
    elif ac["ground"]:
        phase = "taxiing" if ac["speed"] >= 8 else "at gate"
    else:
        # first seen airborne: work back from how far it has got
        phase, at = "departed", now - timedelta(minutes=min(20, ac["dist"] / 5))
    fl["live"] = {"phase": phase, "seen": now, "at": at, "hex": ac["hex"], "callsign": ac["callsign"],
                  "type": ac["type"], "low": not ac["ground"] and ac["alt"] < 1500 and ac["dist"] < 5}
    return phase != old.get("phase")


def finish_lost(arr: list, now: datetime) -> bool:
    """Reception can drop just before touchdown: last seen low and close means it landed."""
    changed = False
    for fl in arr:
        lv = fl.get("live")
        if (lv and lv["phase"] == "approaching" and lv.get("low")
                and timedelta(minutes=3) < now - lv["seen"] < timedelta(minutes=30)):
            fl["live"] = {**lv, "phase": "landed", "at": lv["seen"] + timedelta(minutes=1)}
            changed = True
    return changed


def candidates(aircraft: list, arr: list, dep: list) -> list:
    """Simplified aircraft from airlines in the timetable, nearest first."""
    airlines = {f["airline_icao"] for f in arr + dep if f["airline_icao"]}
    out = [a for a in map(simplify, aircraft) if a
           and any(same_airline(a["callsign"][:3], x) for x in airlines)]
    return sorted(out, key=lambda a: a["dist"])


def apply(aircraft: list, arr: list, dep: list, routes: Routes, airport: str, now: datetime) -> bool:
    """Update every flight we can see. True if anything worth saving changed."""
    changed = False
    for ac in aircraft:
        found = match(ac, arr, dep, routes.get(ac["callsign"]), airport, now)
        if found:
            changed |= observe(*found, ac, now)
    return finish_lost(arr, now) or changed
