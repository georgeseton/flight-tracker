#!/usr/bin/env python3
"""
Manchester Airport desk board.

Fetches the timetable from AeroDataBox a few times a day (timetable.py), live
aircraft from adsb.fi every minute (live.py) and weather (METAR) from
aviationweather.gov, then serves a full-screen airport-style board.

    python3 board.py          # then open http://localhost:8080

With no API key in config.json it runs on demo flights, so you can try it
anywhere. Standard library only - nothing to install.
"""
from __future__ import annotations

import json
import math
import os
import sys
import random
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

import assistant
import live
import myairports
import planes
import timetable

HERE = Path(__file__).resolve().parent
WEB_DIR = HERE / "web"
LONDON = ZoneInfo("Europe/London")

DEFAULT_CONFIG = {
    "aerodatabox_key": "",           # RapidAPI key - leave blank for demo mode
    "myairports_key": "",            # optional, free: fresher delays, gates and belts
    "airport_icao": "EGCC",
    "airport_iata": "MAN",
    "airport_lat": 53.3537,
    "airport_lon": -2.2750,
    "monthly_units": 400,            # AeroDataBox allowance; the board stops short of it
    "flight_fetch_times": ["05:00", "08:00", "11:00", "14:00", "17:30", "21:00"],  # UK time, 2 units each
    "live_aircraft": True,           # landings and departures from adsb.fi
    "live_refresh_seconds": 60,
    "weather_refresh_seconds": 600,
    "rows": 8,
    "pages": 2,                      # pages of arrivals, then the same of departures
    "page_seconds": 15,
    "display_app": "web",            # what the Pi's screen shows: "web" (browser) or "qt" (Qt app)              # how long arrivals/departures each show before flipping
    "rare_types": ["A380", "747", "A340", "An-124", "An-225", "C-17", "A400M", "Concorde"],
    "port": 8080,
    # --- voice questions ---
    "anthropic_key": "",             # from console.anthropic.com - leave blank to hide the Ask button
    "claude_model": "claude-haiku-5-5",
    "claude_prices": {               # USD - check claude.com/pricing if you change model
        "input_per_mtok": 0.10, "output_per_mtok": 0.50,
        "cache_read_per_mtok": 0.01, "per_web_search": 0.01},
    "web_search": True,              # lets it answer general questions with up-to-date facts
    "whisper_model": "base.en",      # "tiny.en" is faster, "small.en" more accurate
    "speak_answers": True,
    "low_credit_usd": 1.0,
}


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    path = HERE / "config.json"
    if path.exists():
        cfg.update(json.loads(path.read_text()))
    return cfg


CFG = load_config()
DEMO = not str(CFG["aerodatabox_key"]).strip()
ASK_ENABLED = bool(str(CFG["anthropic_key"]).strip())
CHECK_NOW = threading.Event()    # the same for MyAirports
REFRESH_NOW = threading.Event()  # set by the settings page to fetch flights straight away


def fetch_json(url: str, headers: dict | None = None):
    req = urllib.request.Request(url, headers={"User-Agent": "man-desk-board/1.0", **(headers or {})})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp)


# --------------------------------------------------------------------------- flights

def parse_time(value) -> datetime | None:
    """AeroDataBox times look like '2026-11-18 19:05+00:00' or '2026-11-18 19:05Z'."""
    if isinstance(value, dict):
        value = value.get("local") or value.get("utc")
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=LONDON)
    return dt.astimezone(LONDON)


def normalise(f: dict, kind: str) -> dict:
    """Turn one AeroDataBox flight into the simple shape the board uses.

    Handles both response styles: 'movement' (withLeg=false) and
    'departure'/'arrival' (withLeg=true).
    """
    here = f.get("movement") or f.get("arrival" if kind == "arr" else "departure") or {}
    there = f.get("movement") or f.get("departure" if kind == "arr" else "arrival") or {}
    airport = there.get("airport") or {}
    return {
        "flight": (f.get("number") or "").strip(),
        "airline": (f.get("airline") or {}).get("name") or "",
        "place": airport.get("municipalityName") or airport.get("shortName")
                 or airport.get("name") or airport.get("iata") or "-",
        "sched": parse_time(here.get("scheduledTime") or here.get("scheduledTimeLocal")),
        "revised": parse_time(here.get("revisedTime") or here.get("revisedTimeLocal")
                              or here.get("runwayTime")),
        "status": f.get("status") or "Unknown",
        "aircraft": (f.get("aircraft") or {}).get("model") or "",
        # for recognising the aircraft in the live feed
        "airline_icao": (f.get("airline") or {}).get("icao") or "",
        "place_icao": airport.get("icao") or "",
        "callsign": (f.get("callSign") or "").replace(" ", "").upper(),
        "hex": ((f.get("aircraft") or {}).get("modeS") or "").lower(),
    }


def fetch_live_flights() -> tuple[list, list]:
    icao = CFG["airport_icao"]
    url = (f"https://aerodatabox.p.rapidapi.com/flights/airports/icao/{icao}"
           f"?offsetMinutes=-{timetable.WINDOW_BACK}&durationMinutes={timetable.WINDOW_LENGTH}"
           "&withLeg=false&direction=Both"
           "&withCancelled=true&withCodeshared=false&withCargo=true"
           "&withPrivate=false&withLocation=false")
    data = fetch_json(url, {"X-RapidAPI-Key": CFG["aerodatabox_key"],
                            "X-RapidAPI-Host": "aerodatabox.p.rapidapi.com"})
    return ([normalise(f, "arr") for f in data.get("arrivals", [])],
            [normalise(f, "dep") for f in data.get("departures", [])])


def status_text(fl: dict, kind: str, now: datetime | None = None) -> tuple[str, str]:
    """Board wording + colour class for a flight."""
    now = now or datetime.now(LONDON)
    seen = fl.get("live") or {}
    if live.is_done(fl):
        return f"{seen['phase'].upper()} {seen['at'].astimezone(LONDON):%H:%M}", "done"
    s = fl["status"].lower()
    sched, rev = fl["sched"], fl["revised"]
    hhmm = rev.strftime("%H:%M") if rev else ""
    late = bool(rev and sched and rev - sched >= timedelta(minutes=5))
    if s.startswith("cancel"):
        return "CANCELLED", "bad"
    if s == "diverted":
        return "DIVERTED", "bad"
    if kind == "arr" and s == "arrived":
        return f"LANDED {hhmm}".strip(), "done"
    if kind == "dep" and s == "departed":
        return f"DEPARTED {hhmm}".strip(), "done"

    fetched = fl.get("fetched")  # not set on demo flights
    overdue = bool(fetched and sched and now > (rev or sched) + timedelta(minutes=10))
    if seen and now - seen["seen"] <= timedelta(minutes=live.LIVE_MINUTES):
        if seen["phase"] in ("inbound", "approaching", "taxiing"):
            return seen["phase"].upper(), "live"
        if overdue:  # still at the gate
            return "DELAYED", "warn"
    if not fetched or now - fetched <= timedelta(minutes=20):  # these go out of date quickly
        if kind == "arr" and s == "approaching":
            return "APPROACHING", "live"
        if kind == "dep" and s == "boarding":
            return "BOARDING", "live"
        if kind == "dep" and s == "gateclosed":
            return "GATE CLOSED", "live"
        if kind == "dep" and s == "checkin":
            return "CHECK-IN", ""
    if overdue:
        return f"DUE {(rev or sched):%H:%M}", ""  # should have happened by now, but nobody has told us
    if late:
        return f"EXP {hhmm}", "warn"
    if s == "delayed":
        return "DELAYED", "warn"
    return "ON TIME", ""


def is_rare(model: str) -> bool:
    m = model.lower()
    return bool(m) and any(t.lower() in m for t in CFG["rare_types"])


def where(fl: dict, cls: str) -> str:
    if fl.get("belt"):
        return f"Belt {fl['belt']}"
    return f"Gate {fl['gate']}" if fl.get("gate") and cls != "done" else ""


def build_board(arrivals: list, departures: list) -> dict:
    now = datetime.now(LONDON)
    out = {"rare": []}
    for kind, flights, keep_mins in (("arr", arrivals, 20), ("dep", departures, 10)):
        rows = []
        for fl in flights:
            if not fl["sched"]:
                continue
            text, cls = status_text(fl, kind, now)
            effective = fl["revised"] or fl["sched"]
            if live.is_done(fl):
                effective = fl["live"]["at"]
            if cls == "done" and effective < now - timedelta(minutes=keep_mins):
                continue  # landed/departed a while ago - drop it
            if text.startswith("DUE") and effective < now - timedelta(minutes=30):
                continue  # never got updated - most likely long gone
            if cls not in ("done", "live") and effective < now - timedelta(hours=4):
                continue
            model = planes.model(fl)
            rare = is_rare(model)
            rows.append({
                "time": fl["sched"].strftime("%H:%M"),
                "flight": fl["flight"],
                "place": fl["place"],
                "airline": fl["airline"],
                "aircraft": model,
                "plane": planes.short(model),
                "where": where(fl, cls),
                "status": text,
                "cls": cls,
                "rare": rare,
                "_t": fl["sched"],
            })
            if rare and cls != "done":
                out["rare"].append({"kind": kind, "flight": fl["flight"], "airline": fl["airline"],
                                    "aircraft": model, "place": fl["place"],
                                    "time": effective.strftime("%H:%M"), "_t": effective})
        rows.sort(key=lambda r: r["_t"])
        for r in rows:
            del r["_t"]
        out["arrivals" if kind == "arr" else "departures"] = rows[: CFG["rows"] * CFG["pages"]]
    out["rare"].sort(key=lambda r: r["_t"])
    for r in out["rare"]:
        del r["_t"]
    return out


# ---- demo data: a realistic-looking day that moves along with the clock

DEMO_ROUTES = [
    ("U2", "easyJet", ["Amsterdam", "Geneva", "Palma", "Belfast", "Alicante", "Malaga"], "Airbus A320"),
    ("FR", "Ryanair", ["Dublin", "Tenerife", "Faro", "Krakow", "Lanzarote", "Rome"], "Boeing 737-800"),
    ("LS", "Jet2", ["Paphos", "Antalya", "Barcelona", "Reykjavik", "Funchal"], "Boeing 737-800"),
    ("BY", "TUI", ["Cancun", "Orlando", "Dalaman", "Sharm el-Sheikh"], "Boeing 787-9"),
    ("BA", "British Airways", ["London"], "Airbus A320"),
    ("KL", "KLM", ["Amsterdam"], "Embraer 175"),
    ("EI", "Aer Lingus", ["Dublin", "New York", "Orlando"], "Airbus A321neo"),
    ("QR", "Qatar Airways", ["Doha"], "Boeing 777-300ER"),
    ("SQ", "Singapore Airlines", ["Singapore"], "Airbus A350-900"),
    ("LH", "Lufthansa", ["Frankfurt", "Munich"], "Airbus A320neo"),
    ("AA", "American Airlines", ["Philadelphia", "Chicago"], "Boeing 787-8"),
    ("VS", "Virgin Atlantic", ["Atlanta", "Barbados"], "Airbus A330-900"),
]


def demo_flights(kind: str) -> list:
    now = datetime.now(LONDON)
    rng = random.Random(now.strftime("%Y%m%d") + kind)
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    flights = []
    for i in range(70):
        sched = day + timedelta(hours=5, minutes=i * 16 + rng.randint(0, 9))
        if sched.date() != day.date():
            break
        code, airline, places, model = rng.choice(DEMO_ROUTES)
        flights.append(_demo_flight(rng, kind, now, sched, f"{code} {rng.randint(100, 2999)}",
                                    airline, rng.choice(places), model))
    # Emirates A380, always due in the next couple of hours so demo mode shows off the rare alert
    soon = now.replace(second=0, microsecond=0) + timedelta(minutes=50 if kind == "arr" else 110)
    a380_time = soon - timedelta(minutes=soon.minute % 5)
    flights.append(_demo_flight(rng, kind, now, a380_time, "EK 17" if kind == "arr" else "EK 18",
                                "Emirates", "Dubai", "Airbus A380-800", delay=0))
    return flights


def _demo_flight(rng, kind, now, sched, number, airline, place, model, delay=None):
    if delay is None:
        delay = rng.choice([10, 25, 40]) if rng.random() < 0.15 else 0
    cancelled = rng.random() < 0.02
    eff = sched + timedelta(minutes=delay)
    mins = (eff - now).total_seconds() / 60
    if cancelled:
        status = "Canceled"
    elif kind == "arr":
        status = "Arrived" if mins <= 0 else "Approaching" if mins <= 20 else "Delayed" if delay else "Expected"
    else:
        status = ("Departed" if mins <= 0 else "Boarding" if mins <= 35
                  else "CheckIn" if mins <= 120 else "Delayed" if delay else "Expected")
    return {"flight": number, "airline": airline, "place": place, "sched": sched,
            "revised": eff, "status": status, "aircraft": model}


# --------------------------------------------------------------------------- weather

def infer_runway(wdir, wspd) -> str:
    """Planes land into the wind. Manchester's runways point 234 deg (23L/R)
    and 054 deg (05L/R). 23 is preferred, so it's kept with up to ~5 kt tailwind."""
    if not isinstance(wdir, (int, float)) or not wspd:
        return "23"
    headwind_on_23 = wspd * math.cos(math.radians(wdir - 234))
    return "23" if headwind_on_23 >= -5 else "05"


def fetch_weather() -> dict:
    data = fetch_json(f"https://aviationweather.gov/api/data/metar?ids={CFG['airport_icao']}&format=json")
    if not data:
        raise ValueError("no METAR returned")
    m = data[0]
    return {
        "temp": m.get("temp"), "dewpoint": m.get("dewp"),
        "wind_dir": m.get("wdir"), "wind_kt": m.get("wspd"), "gust_kt": m.get("wgst"),
        "visibility": m.get("visib"), "qnh": m.get("altim"), "clouds": m.get("clouds") or [],
        "raw": m.get("rawOb", ""), "runway": infer_runway(m.get("wdir"), m.get("wspd")),
    }


DEMO_WEATHER = {"temp": 8, "dewpoint": 5, "wind_dir": 240, "wind_kt": 14, "gust_kt": 24,
                "visibility": "6+", "qnh": 1009, "clouds": [], "runway": "23",
                "raw": "EGCC 181850Z 24014G24KT 9999 FEW018 BKN032 08/05 Q1009"}


# --------------------------------------------------------------------------- voice question tools

def current_flights(kind: str) -> list:
    with LOCK:
        flights = STATE["arr" if kind == "arr" else "dep"]
    return demo_flights(kind) if DEMO else flights


def run_tool(name: str, args: dict) -> dict:
    """Called by the assistant when Claude wants board data."""
    if name == "get_weather":
        with LOCK:
            wx = STATE["weather"]
        return wx or (DEMO_WEATHER if DEMO else {"error": "weather not available right now"})
    if name == "get_flights":
        direction = args.get("direction", "both")
        want = (args.get("aircraft_contains") or "").lower()
        out = {}
        for kind, label in (("arr", "arrivals"), ("dep", "departures")):
            if direction not in (label, "both"):
                continue
            rows = []
            for fl in sorted((f for f in current_flights(kind) if f["sched"]), key=lambda f: f["sched"]):
                if want and want not in planes.model(fl).lower():
                    continue
                text, cls = status_text(fl, kind)
                rows.append({"scheduled": fl["sched"].strftime("%a %H:%M"), "flight": fl["flight"],
                             "airline": fl["airline"], ("from" if kind == "arr" else "to"): fl["place"],
                             "aircraft": planes.model(fl) or "unknown", "status": text,
                             "gate_or_belt": where(fl, cls) or "unknown"})
            out[label] = rows[:60]
        with LOCK:
            updated = STATE["flights_at"]
        out["note"] = ("DEMO DATA." if DEMO else
                       f"Timetable, delays and cancellations as of {updated}, covering up to 11 hours after that. "
                       "Landings and departures are live. DUE means the flight should have happened "
                       "by now but hasn't been seen.")
        return out
    return {"error": f"unknown tool {name}"}


def handle_ask(content_type: str, body: bytes) -> dict:
    if not ASK_ENABLED:
        raise RuntimeError("Add your anthropic_key to config.json to turn on questions.")
    if content_type.startswith("application/json"):
        question = (json.loads(body or b"{}").get("text") or "").strip()
    else:
        question = assistant.transcribe(body, CFG["whisper_model"])
    if not question:
        return {"question": "", "answer": "Sorry, I didn't catch that. Try again?", "cost_usd": 0,
                "credit": assistant.read_credit()}
    return {"question": question, **assistant.ask(question, CFG, run_tool)}


# --------------------------------------------------------------------------- settings page

WHISPER_MODELS = ["tiny.en", "base.en", "small.en"]


def mask(key: str) -> str:
    key = str(key or "").strip()
    return "" if not key else "••••••" + key[-4:]


def settings_payload() -> dict:
    credit = assistant.read_credit()
    with LOCK:
        flights_error, weather_error = STATE["flights_error"], STATE["weather_error"]
        updated, live_at = STATE["flights_at"], STATE["live_at"]
        live_error, live_source = STATE["live_error"], STATE["live_source"]
        used = TABLE.units_used(datetime.now(LONDON))
    return {
        "settings": {
            "rows": CFG["rows"], "pages": CFG["pages"], "page_seconds": CFG["page_seconds"], "display_app": CFG["display_app"],
            "rare_types": CFG["rare_types"], "speak_answers": CFG["speak_answers"],
            "whisper_model": CFG["whisper_model"], "web_search": CFG["web_search"],
            "low_credit_usd": CFG["low_credit_usd"],
            "live_aircraft": CFG["live_aircraft"],
            "aerodatabox_key": mask(CFG["aerodatabox_key"]),
            "myairports_key": mask(CFG["myairports_key"]),
            "anthropic_key": mask(CFG["anthropic_key"]),
        },
        "whisper_models": WHISPER_MODELS,
        "status": {
            "flights": "Demo data (no flight key)" if DEMO else
                       (f"Live - problem: {flights_error[:120]}" if flights_error else f"Timetable from {updated or 'soon'}"),
            "aircraft": "Off" if DEMO or not CFG["live_aircraft"] else
                        ("Problem: can't reach the aircraft feeds" if live_error else
                         f"Live from {live_source} - {live_at}" if live_at else "Starting"),
            "allowance": f"{used} of {CFG['monthly_units']} units used in the last {timetable.ALLOWANCE_DAYS} days",
            "updates": "Not used (no MyAirports key)" if DEMO or not CFG["myairports_key"] else
                       (f"Problem: {STATE['check_error'][:120]}" if STATE["check_error"] else
                        f"Live - checked {STATE['checked_at'] or 'soon'}"),
            "weather": "Problem: can't reach aviationweather.gov" if weather_error else "Live",
            "voice": "On" if ASK_ENABLED else "Off (no Claude key)",
            "credit_usd": credit["balance_usd"], "spent_usd": credit["spent_usd"],
            "questions": credit["questions"],
        },
    }


def _num(value, lo, hi, name, cast=float):
    try:
        v = cast(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number")
    if not lo <= v <= hi:
        raise ValueError(f"{name} must be between {lo} and {hi}")
    return v


def apply_settings(body: dict) -> dict:
    """Validate, apply straight away, and save to config.json."""
    global DEMO, ASK_ENABLED
    new = {}
    if "rows" in body:
        new["rows"] = _num(body["rows"], 3, 15, "Rows", int)
    if "pages" in body:
        new["pages"] = _num(body["pages"], 1, 4, "Pages", int)
    if "page_seconds" in body:
        new["page_seconds"] = _num(body["page_seconds"], 5, 120, "Seconds per page", int)
    if "low_credit_usd" in body:
        new["low_credit_usd"] = _num(body["low_credit_usd"], 0, 100, "Low credit warning")
    if "rare_types" in body:
        items = body["rare_types"]
        if isinstance(items, str):
            items = items.replace(",", "\n").splitlines()
        new["rare_types"] = [t.strip() for t in items if t.strip()][:40]
    for flag in ("speak_answers", "web_search", "live_aircraft"):
        if flag in body:
            new[flag] = bool(body[flag])
    if "display_app" in body:
        if body["display_app"] not in ("web", "qt"):
            raise ValueError("Screen app must be web or qt")
        new["display_app"] = body["display_app"]
    if "whisper_model" in body:
        if body["whisper_model"] not in WHISPER_MODELS:
            raise ValueError("Unknown speech model")
        new["whisper_model"] = body["whisper_model"]
    for key in ("aerodatabox_key", "myairports_key", "anthropic_key"):
        # keys are only sent when he types a new one; "-" clears it
        val = str(body.get(key) or "").strip()
        if val:
            new[key] = "" if val == "-" else val

    if new.get("whisper_model") and new["whisper_model"] != CFG["whisper_model"]:
        assistant._whisper = None  # load the new model on the next question
    CFG.update(new)
    DEMO = not str(CFG["aerodatabox_key"]).strip()
    ASK_ENABLED = bool(str(CFG["anthropic_key"]).strip())
    if "aerodatabox_key" in new:
        REFRESH_NOW.set()
    if "myairports_key" in new:
        CHECK_NOW.set()

    path = HERE / "config.json"
    saved = json.loads(path.read_text()) if path.exists() else {}
    saved.update(new)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(saved, indent=2))
    tmp.replace(path)
    return settings_payload()


def restart_soon():
    """Restart the whole program a moment after replying (picks up any code changes too)."""
    def go():
        time.sleep(1)
        os.execv(sys.executable, [sys.executable, str(HERE / "board.py")])
    threading.Thread(target=go, daemon=True).start()


# --------------------------------------------------------------------------- server

STATE = {"arr": [], "dep": [], "weather": None, "flights_error": None, "weather_error": None,
         "flights_at": None, "live_at": None, "live_error": None, "live_source": None,
         "checked_at": None, "check_error": None}
LOCK = threading.Lock()
STUCK_FLIGHTS = 3  # this many unaccounted for is worth an early timetable call
TABLE = timetable.Timetable(HERE / "flights.json", CFG["flight_fetch_times"], CFG["monthly_units"])


def show_timetable():
    """Put the stored flights on the board. Call with LOCK held."""
    at = TABLE.last_ok
    STATE.update(arr=TABLE.arr, dep=TABLE.dep,
                 flights_at=at.astimezone(LONDON).strftime("%H:%M") if at else None)


def stuck_flights(now: datetime) -> int:
    """Flights that should have happened, which a new timetable might tell us about."""
    count = 0
    for kind, flights in (("arr", TABLE.arr), ("dep", TABLE.dep)):
        for fl in flights:
            due = fl["revised"] or fl["sched"]
            if (now - timedelta(hours=1) < due and max(fl["fetched"], fl.get("checked") or fl["fetched"]) < due + timedelta(minutes=10)
                    and status_text(fl, kind, now)[0].startswith("DUE")):
                count += 1
    return count


def update_timetable(now: datetime, early: bool = False):
    """One AeroDataBox call, if the allowance has room for it."""
    with LOCK:
        if not TABLE.can_afford(now):
            STATE["flights_error"] = "This month's free flight allowance is used up"
            return
        TABLE.start_call(now, early)
    try:
        arr, dep = fetch_live_flights()
    except Exception as e:  # keep showing the stored flights
        # calls that never arrived, or were turned away, aren't charged
        refund = e.code < 500 if isinstance(e, urllib.error.HTTPError) else isinstance(e, urllib.error.URLError)
        with LOCK:
            TABLE.failed(now, refund)
            STATE["flights_error"] = str(e)
        print("flights:", e)
        return
    with LOCK:
        TABLE.succeeded(arr, dep, now)
        STATE["flights_error"] = None
        show_timetable()


def check_myairports(checker: myairports.Checker):
    def get(path):
        checker.note_call(datetime.now(LONDON))
        return fetch_json(myairports.URL.format(iata=CFG["airport_iata"], path=path),
                          {"x-api-key": CFG["myairports_key"], "Accept": "application/json"})

    for kind in ("arr", "dep"):
        flights, at = myairports.fetch(kind, get, parse_time, LONDON)
        with LOCK:
            myairports.apply(kind, flights, at, TABLE.arr if kind == "arr" else TABLE.dep, parse_time)
            TABLE.save()
    STATE.update(checked_at=at.strftime("%H:%M"), check_error=None)


def myairports_updater():
    checker = myairports.Checker(HERE / "myairports.json")
    while True:
        forced = CHECK_NOW.is_set()
        CHECK_NOW.clear()
        if not DEMO and CFG["myairports_key"] and TABLE.last_ok and (forced or checker.due(datetime.now(LONDON))):
            try:
                check_myairports(checker)
            except Exception as e:  # the board carries on without it
                STATE["check_error"] = str(e)
                print("myairports:", e)
        time.sleep(5)


def update_live(routes: live.Routes):
    source, aircraft = live.fetch_aircraft(fetch_json, CFG["airport_lat"], CFG["airport_lon"])
    now = datetime.now(LONDON)
    with LOCK:
        aircraft = live.candidates(aircraft, TABLE.arr, TABLE.dep)
    routes.lookup([a["callsign"] for a in aircraft], fetch_json, now)
    with LOCK:
        if live.apply(aircraft, TABLE.arr, TABLE.dep, routes, CFG["airport_icao"], now):
            TABLE.save()
        STATE.update(live_at=now.strftime("%H:%M"), live_error=None, live_source=source)


def live_updater():
    routes = live.Routes(HERE / "routes.json")
    failures = 0
    while True:
        if not DEMO and CFG["live_aircraft"]:
            try:
                update_live(routes)
                failures = 0
            except Exception as e:
                failures += 1
                STATE["live_error"] = str(e)
                print("aircraft:", e)
        # ease off when the feeds are struggling
        time.sleep(max(15, CFG["live_refresh_seconds"]) * min(5, 1 + failures))


def updater():
    next_weather = 0.0
    while True:
        now = time.time()
        forced = REFRESH_NOW.is_set()
        if forced:
            REFRESH_NOW.clear()
            next_weather = 0.0
        if not DEMO:
            local = datetime.now(LONDON)
            with LOCK:
                early = TABLE.can_call_early(local) and stuck_flights(local) >= STUCK_FLIGHTS
            if forced or TABLE.due(local):
                update_timetable(local)
            elif early:
                update_timetable(local, early=True)
        if now >= next_weather:
            try:
                wx = fetch_weather()
                with LOCK:
                    STATE.update(weather=wx, weather_error=None)
            except Exception as e:
                STATE["weather_error"] = str(e)
                print("weather:", e)
            next_weather = now + CFG["weather_refresh_seconds"]
        time.sleep(5)


def board_payload() -> dict:
    with LOCK:
        arr, dep, wx = STATE["arr"], STATE["dep"], STATE["weather"]
    if DEMO:
        arr, dep = demo_flights("arr"), demo_flights("dep")
        wx = wx or DEMO_WEATHER
    return {
        "airport": "MANCHESTER", "icao": CFG["airport_icao"], "demo": DEMO, "rows": CFG["rows"], "pages": CFG["pages"],
        "weather": wx, **build_board(arr, dep),
        "updated": datetime.now(LONDON).strftime("%H:%M") if DEMO else STATE["flights_at"],
        "live_updated": None if DEMO or STATE["live_error"] or not CFG["live_aircraft"] else STATE["live_at"],
        "error": STATE["flights_error"],
        "page_seconds": CFG["page_seconds"], "ask_enabled": ASK_ENABLED, "speak_answers": CFG["speak_answers"],
        "credit_usd": assistant.read_credit()["balance_usd"] if ASK_ENABLED else None,
        "low_credit_usd": CFG["low_credit_usd"],
    }


class Handler(SimpleHTTPRequestHandler):
    is_page = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)

    def do_GET(self):
        if self.path.rstrip("/") == "/settings":
            self.path = "/settings.html"
        if self.path.startswith("/api/settings"):
            return self._json(settings_payload())
        if self.path.startswith("/api/board"):
            body = json.dumps(board_payload()).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.is_page = True
        super().do_GET()

    def end_headers(self):
        if self.is_page:  # or browsers keep showing the old page after an update
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def _json(self, result: dict, code: int = 200):
        data = json.dumps(result).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        if self.path.startswith("/api/settings"):
            try:
                return self._json(apply_settings(json.loads(body or b"{}")))
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
        if self.path.startswith("/api/credit"):
            try:
                amount = _num(json.loads(body or b"{}").get("balance_usd"), 0, 10000, "Credit")
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
            assistant.set_credit(amount)
            return self._json(settings_payload())
        if self.path.startswith("/api/restart"):
            restart_soon()
            return self._json({"ok": True})
        if not self.path.startswith("/api/ask"):
            self.send_error(404)
            return
        try:
            result, code = handle_ask(self.headers.get("Content-Type", ""), body), 200
        except Exception as e:
            print("ask:", e)
            result, code = {"error": str(e)}, 500
        data = json.dumps(result).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--set-credit":
        c = assistant.set_credit(float(sys.argv[2]))
        print(f"Credit set to ${c['balance_usd']:.2f}")
        return
    with LOCK:
        show_timetable()
    threading.Thread(target=updater, daemon=True).start()
    threading.Thread(target=live_updater, daemon=True).start()
    threading.Thread(target=myairports_updater, daemon=True).start()
    port = CFG["port"]
    print(f"Board running on http://localhost:{port}  ({'DEMO data' if DEMO else 'live data'})")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
