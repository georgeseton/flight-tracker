"""Run with: python3 -m unittest discover tests"""
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import board
import ideas
import live
import planes
import timetable

NOW = datetime(2026, 12, 23, 16, 37, tzinfo=board.LONDON)
SLOTS = board.DEFAULT_CONFIG["flight_fetch_times"]

# Real aircraft seen near Manchester on 23 Dec 2026, from adsb.fi:
# callsign, hex, altitude, speed, climb, distance
SEEN = [
    ("RYR120R ", "4cadff", 1650, 135.7, -768, 4.930),
    ("RAM818I ", "02007a", 3550, 145.1, -384, 10.752),
    ("EXS79MW ", "406c80", 5350, 149.2, -704, 14.432),
    ("EXS63H  ", "406add", 8175, 235.2, -832, 15.743),
    ("EAI66L  ", "4caead", "ground", 37.5, 0, 0.048),
    ("RYR9YQ  ", "4cae62", "ground", 2.8, None, 0.580),
    ("EAG15S  ", "407e31", 13175, 137.6, 1024, 21.751),
    ("RYR3YD  ", "4ca225", 1975, 248.7, 128, 12.482),   # going to Dublin
    ("EZY61WP ", "4010ec", 1075, 120.3, -512, 16.928),  # landing at Liverpool
    ("RYR46ZP ", "4d226a", 33925, 525.6, 1216, 35.315),  # passing over
    (None, "425850", "ground", 0, None, 0.290),         # airport equipment
]
# Their routes in the VRS data
ROUTES = {"RYR120R": "EIKN-EGCC", "RAM818I": "GMMN-EGCC", "EXS79MW": "LPFR-EGCC", "EXS63H": "EPKK-EGCC",
          "EAI66L": "EIDW-EGCC", "RYR9YQ": "EGCC-LIMC", "EAG15S": "EGCC-EGAC", "RYR3YD": "EGNT-EIDW",
          "EZY61WP": "LFPG-EGGP"}


def aircraft(rows=SEEN):
    return [{"flight": c, "hex": h, "alt_baro": a, "gs": s, "baro_rate": v, "dst": d, "seen_pos": 0.4}
            for c, h, a, s, v, d in rows]


def flight(number, icao, place, mins, now=NOW, **extra):
    """A timetable flight due `mins` minutes from now."""
    return {"flight": number, "airline": icao, "airline_icao": icao, "place": place, "place_icao": place,
            "sched": now + timedelta(minutes=mins), "revised": None, "status": "Expected", "aircraft": "",
            "callsign": "", "hex": "", "fetched": now - timedelta(hours=2), "live": None, **extra}


class FakeRoutes:
    def get(self, callsign):
        r = ROUTES.get(callsign)
        return r.split("-") if r else []


def see(rows, arr, dep, now=NOW):
    return live.apply(live.candidates(aircraft(rows), arr, dep), arr, dep, FakeRoutes(), "EGCC", now)


class Matching(unittest.TestCase):
    def setUp(self):
        self.arr = [flight("FR 1234", "RYR", "EIKN", 4), flight("AT 818", "RAM", "GMMN", 10),
                    flight("LS 896", "EXS", "LPFR", 8), flight("LS 904", "EXS", "LPFR", 200),
                    flight("LS 950", "EXS", "EPKK", 12), flight("EI 3326", "EIN", "EIDW", -2),
                    flight("FR 77", "RYR", "EIDW", 5), flight("U2 9", "EZY", "LFPG", 5)]
        self.dep = [flight("FR 9", "RYR", "LIMC", 10), flight("EI 3611", "EIN", "EGAC", -8)]

    def phases(self, flights):
        return {f["flight"]: f["live"]["phase"] for f in flights if f["live"]}

    def test_real_traffic(self):
        see(SEEN, self.arr, self.dep)
        self.assertEqual(self.phases(self.arr), {"FR 1234": "approaching", "AT 818": "approaching",
                                                 "LS 896": "approaching", "LS 950": "approaching",
                                                 "EI 3326": "landed"})   # still rolling out
        self.assertEqual(self.phases(self.dep), {"FR 9": "at gate", "EI 3611": "departed"})

    def test_landing(self):
        see(SEEN, self.arr, self.dep)
        later = NOW + timedelta(minutes=2)
        see([("RYR120R", "4cadff", "ground", 60, 0, .3)], self.arr, self.dep, later)
        self.assertEqual(board.status_text(self.arr[0], "arr", later), ("LANDED 16:39", "done"))
        # still parked an hour on: the time doesn't move
        see([("RYR120R", "4cadff", "ground", 0, 0, .3)], self.arr, self.dep, later + timedelta(hours=1))
        self.assertEqual(self.arr[0]["live"]["at"], later)

    def test_lost_just_before_touchdown(self):
        see([("RYR120R", "4cadff", 600, 130, -700, 1.5)], self.arr, self.dep)
        see([], self.arr, self.dep, NOW + timedelta(minutes=4))
        self.assertEqual(self.phases(self.arr), {"FR 1234": "landed"})

    def test_parked_with_old_callsign_is_not_a_landing(self):
        see([("RYR120R", "4cadff", "ground", 0, 0, .3)], self.arr, self.dep)
        self.assertEqual(self.phases(self.arr), {})

    def test_does_not_guess_between_twins(self):
        arr = [flight("LS 1", "EXS", "LPFR", 5), flight("LS 2", "EXS", "LPFR", 15)]
        see([SEEN[2]], arr, [])
        self.assertEqual(self.phases(arr), {})

    def test_callsign_in_timetable_and_plain_number(self):
        arr = [flight("LS 1", "EXS", "LPFR", 5), flight("LS 2", "EXS", "LPFR", 15, callsign="EXS79MW"),
               flight("EK 17", "UAE", "OMDB", 5)]
        see([SEEN[2], ("UAE17", "896001", 3000, 180, -700, 9)], arr, [])
        self.assertEqual(self.phases(arr), {"LS 2": "approaching", "EK 17": "approaching"})

    def test_diverted_here(self):
        """RYR3YD usually goes to Dublin; the timetable names its aircraft on a flight here."""
        for alt, dist, expected in ((1975, 5, {"FR 457": "approaching"}), (1975, 12.5, {}), (9000, 5, {})):
            arr = [flight("FR 457", "RYR", "", 5, hex="4ca225")]
            see([("RYR3YD", "4ca225", alt, 150, -700, dist)], arr, [])
            self.assertEqual(self.phases(arr), expected)
        arr = [flight("FR 457", "RYR", "", 5, hex="other")]
        see([("RYR3YD", "4ca225", 1975, 150, -700, 5)], arr, [])
        self.assertEqual(self.phases(arr), {})

    def test_cancelled_is_ignored(self):
        arr = [flight("LS 1", "EXS", "LPFR", 5, status="Canceled")]
        see([SEEN[2]], arr, [])
        self.assertEqual(board.status_text(arr[0], "arr", NOW)[0], "CANCELLED")


class Ideas(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name) / "ideas.json"

    def test_add_tick_and_remove(self):
        ideas.change(self.path, {"add": "  A map  "})
        ideas.change(self.path, {"add": "<b>Sounds</b>"})
        ideas.change(self.path, {"id": 1, "done": True})
        self.assertEqual([(i["id"], i["text"], i["done"]) for i in ideas.read(self.path)],
                         [(1, "A map", True), (2, "<b>Sounds</b>", False)])
        self.assertEqual([i["id"] for i in ideas.change(self.path, {"remove": 1})], [2])

    def test_bad_requests_change_nothing(self):
        before = ideas.change(self.path, {"add": "A map"})
        for body in ({"add": " "}, {"add": "x" * 1001}, {"remove": 9}, {"id": 9, "done": True}, {}):
            with self.assertRaises(ValueError):
                ideas.change(self.path, body)
        self.assertEqual(ideas.read(self.path), before)


class Planes(unittest.TestCase):
    def test_short_names(self):
        for name, expected in (("Airbus A320 NEO", "A320neo"), ("Airbus A321neo", "A321neo"), ("ATR 72", "ATR 72"),
                               ("Boeing 737-800 (winglets)", "737-800"), ("Boeing 737 MAX 8", "737 MAX 8"), ("", "")):
            self.assertEqual(planes.short(name), expected)

    def test_aircraft_seen_beats_the_planned_one(self):
        now = datetime.now(board.LONDON)
        arr = [flight("LS 896", "EXS", "LPFR", 8, now, aircraft="Boeing 737")]
        shown = lambda: {k: board.build_board(arr, [])["arrivals"][0][k] for k in ("plane", "rare")}
        self.assertEqual(shown(), {"plane": "737", "rare": False})
        for code, expected in (("B744", {"plane": "747-400", "rare": True}), ("ZZZZ", {"plane": "737", "rare": False})):
            seen = [{**aircraft([SEEN[2]])[0], "t": code}]
            live.apply(live.candidates(seen, arr, []), arr, [], FakeRoutes(), "EGCC", now)
            self.assertEqual(shown(), expected)


class Wording(unittest.TestCase):
    def test_overdue_is_not_on_time(self):
        self.assertEqual(board.status_text(flight("A 1", "EXS", "LPFR", 5), "arr", NOW)[0], "ON TIME")
        self.assertEqual(board.status_text(flight("A 1", "EXS", "LPFR", -15), "arr", NOW)[0], "DUE 16:22")

    def test_unseen_flight_is_dropped_after_half_an_hour(self):
        now = datetime.now(board.LONDON)
        arr = [flight("A 1", "EXS", "LPFR", -25, now), flight("A 2", "EXS", "LPFR", -35, now)]
        self.assertEqual([f["flight"] for f in board.build_board(arr, [])["arrivals"]], ["A 1"])

    def test_old_boarding_status_expires(self):
        fl = flight("A 1", "EXS", "LPFR", 5, status="Boarding")
        self.assertEqual(board.status_text(fl, "dep", NOW)[0], "ON TIME")
        fl["fetched"] = NOW
        self.assertEqual(board.status_text(fl, "dep", NOW)[0], "BOARDING")

    def test_waiting_at_gate(self):
        dep = [flight("FR 9", "RYR", "LIMC", -15)]
        see(SEEN, [], dep)
        self.assertEqual(board.status_text(dep[0], "dep", NOW)[0], "DELAYED")


class Allowance(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "flights.json"
        self.addCleanup(self.dir.cleanup)

    def table(self):
        return timetable.Timetable(self.path, SLOTS, 400)

    def run_days(self, days, fail=False, restart_every=None):
        t, now, calls = self.table(), NOW, []
        for i in range(days * 24 * 12):
            now += timedelta(minutes=5)
            if restart_every and i % restart_every == 0:
                t = self.table()
            if t.due(now) and t.can_afford(now):
                t.start_call(now)
                calls.append(now)
                t.failed(now, refund=False) if fail else t.succeeded([], [], now)
        most = max(sum(c - timedelta(days=31) < x <= c for x in calls) for c in calls) * 2
        return calls, most

    def test_two_months_of_normal_running(self):
        calls, most = self.run_days(62)
        self.assertLessEqual(most, 374)
        self.assertGreaterEqual(len(calls), 62 * 6)     # and it never had to skip one

    def test_restarts_are_free(self):
        steady = self.run_days(10)[0]
        self.path.unlink()
        self.assertEqual(self.run_days(10, restart_every=7)[0], steady)

    def test_constant_failures_stay_inside(self):
        self.assertLessEqual(self.run_days(62, fail=True, restart_every=2)[1], 390)

    def test_early_calls_fit_beside_the_normal_ones(self):
        """Even if flights are always stuck, no fixed fetch time is ever missed."""
        t, now, calls, early = self.table(), NOW, 0, []
        for i in range(62 * 24 * 12):
            now += timedelta(minutes=5)
            if i % 50 == 0:
                t = self.table()    # restarts don't reset the count
            if t.due(now):
                self.assertTrue(t.can_afford(now))
                t.start_call(now)
                t.succeeded([], [], now)
            elif t.can_call_early(now):
                t.start_call(now, early=True)
                t.succeeded([], [], now)
                early.append(now)
            self.assertLessEqual(t.units_used(now), 390)
        self.assertEqual(len(early), 16)

    def test_stuck_flights(self):
        arr = [flight("A 1", "EXS", "LPFR", -15), flight("A 2", "EXS", "LPFR", -20),
               flight("A 3", "EXS", "LPFR", 5),                      # not due yet
               flight("A 4", "EXS", "LPFR", -20, fetched=NOW),       # already checked since
               flight("A 5", "EXS", "LPFR", -90),                    # long gone
               flight("A 6", "EXS", "LPFR", -15, status="Arrived")]
        t = self.table()
        t.arr, t.dep = arr, [flight("A 7", "EXS", "LPFR", -12)]
        with mock.patch.object(board, "TABLE", t):
            self.assertEqual(board.stuck_flights(NOW), 3)

    def test_coverage_never_runs_out(self):
        """Just before each call, the stored timetable still reaches 2 hours ahead."""
        mins = [int(s[:2]) * 60 + int(s[3:]) for s in SLOTS]
        for a, b in zip(mins, mins[1:] + [mins[0] + 1440]):
            self.assertGreaterEqual(a - timetable.WINDOW_BACK + timetable.WINDOW_LENGTH - b, 120)

    def test_merge_and_reload(self):
        t = self.table()
        t.succeeded([flight("A 1", "EXS", "LPFR", 30), flight("A 2", "EXS", "LPFR", 60)], [], NOW)
        t.arr[0]["live"] = {"phase": "landed", "seen": NOW, "at": NOW, "hex": "x", "callsign": "y"}
        later = NOW + timedelta(hours=1)
        t.succeeded([flight("A 1", "EXS", "LPFR", 35)], [], later)   # retimed, and A 2 withdrawn
        again = self.table()
        self.assertEqual([f["flight"] for f in again.arr], ["A 1"])
        self.assertEqual(again.arr[0]["live"]["at"], NOW)
        self.assertEqual(again.arr, t.arr)

    def test_damaged_file(self):
        self.path.write_text('{"arr": [')
        self.assertTrue(self.table().due(NOW))


class Routes(unittest.TestCase):
    def test_cached_and_unknown(self):
        asked = []

        def fetch(url):
            asked.append(url)
            if "RYR120R" in url:
                return {"airport_codes": "EIKN-EGCC"}
            raise urllib.error.HTTPError(url, 404, "no", None, None)

        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "routes.json"
            for _ in range(2):
                r = live.Routes(path)
                r.lookup(["RYR120R", "ZZZ1"], fetch, NOW)
                self.assertEqual((r.get("RYR120R"), r.get("ZZZ1")), (["EIKN", "EGCC"], []))
        self.assertEqual(len(asked), 2)



class Pages(unittest.TestCase):
    def test_row_limits(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(board, "HERE", Path(d)), \
                mock.patch.dict(board.CFG):
            board.apply_settings({"rows": "15"})
            self.assertEqual(board.CFG["rows"], 15)
            with self.assertRaises(ValueError):
                board.apply_settings({"rows": "16"})

    def test_enough_flights_for_every_page(self):
        soon = datetime.now(board.LONDON)
        arr = [flight(f"FR {i}", "RYR", "EIDW", i, soon, fetched=soon) for i in range(1, 41)]
        for pages, rows, expected in ((2, 12, 24), (1, 12, 12), (4, 15, 40)):
            with mock.patch.dict(board.CFG, pages=pages, rows=rows):
                self.assertEqual([f["flight"] for f in board.build_board(arr, [])["arrivals"]],
                                 [f"FR {i}" for i in range(1, expected + 1)])

    def test_browsers_check_for_new_pages(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), board.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            for path, expected in (("/", "no-cache"), ("/settings", "no-cache"), ("/api/board", "no-store")):
                with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}{path}") as r:
                    self.assertEqual(r.headers.get_all("Cache-Control"), [expected])
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
