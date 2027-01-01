import datetime as d, json, os, tempfile, unittest
from unittest import mock
from crashwatch import report
FX = os.path.join(os.path.dirname(__file__), "fixtures")
with open(FX + "/events.json") as f: EV = json.load(f)
NOW = d.datetime(2026, 12, 30, 4, 30, tzinfo=d.timezone.utc)
APP = {"id": "a", "ownCode": ["com.ui", "com.core"], "platform": "android"}
class Fake:
    def __init__(s, ids=("i0",), total=100): s.ids, s.total, s.calls = ids, total, []
    def releases(s): return ["170.0 (170)", "168.0 (168)"]
    def console_users(s, a, b, version, total): return total["users"] + 4
    def crashing_versions(s, a, b): return ["167.0 (167)", "168.0 (168)"]
    def summary(s, a, b, version=None): s.calls.append((a, b, version)); return {"crashes": 1, "users": 1, "totalUsers": s.total, "crashFreeUsers": 99.0}
    def issues(s, a, b, version=None):
        s.v = version; return [{"id": i, "title": "com.ui.A", "subtitle": "x.Y - boom", "uri": "https://x", "signals": [], "users": 1, "crashes": 1} for i in s.ids]
    def events(s, i, version=None, start=None, end=None): s.asked = (start, end); return EV[3]["events"][:1]
class ReportTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        p = mock.patch.dict(os.environ, {"CRASHWATCH_HOME": t.name}); p.start(); self.addCleanup(p.stop)
    def test_choices(self):
        for choice, v in (("latest", "170.0 (170)"), ("168.0 (168)", "168.0 (168)"), ("all", None)):
            f = Fake(); r = report.build(APP, f, choice, NOW)
            self.assertEqual(f.v, v); self.assertEqual({c[2] for c in f.calls}, {v, None}); self.assertEqual(r["version"], v)
    def test_crashes_in_other_versions_are_not_hidden(self):
        class Quiet(Fake):
            def summary(s, a, b, version=None): return dict(Fake.summary(s, a, b, version), crashes=0 if version else 3)
        r = report.build(APP, Quiet([]), "latest", NOW); self.assertEqual((r["totals"][1]["crashes"], r["allVersions"]["crashes"]), (0, 3))
        self.assertIsNone(report.build(APP, Quiet([]), "all", NOW)["allVersions"])
    def test_versions_that_crashed_can_be_chosen(self):
        r = report.build(APP, Fake(), "167.0 (167)", NOW); self.assertEqual((r["version"], r["versions"]), ("167.0 (167)", ["170.0 (170)", "168.0 (168)", "167.0 (167)"]))
        f = Fake(); f.releases = lambda: []; r = report.build(APP, f, "latest", NOW); self.assertIsNone(r["version"]); self.assertIn("167.0 (167)", r["versions"])
    def test_most_used_version(self):
        f = Fake(); f.busiest = lambda: "168.0 (168)"; r = report.build(APP, f, "busiest", NOW); self.assertEqual((r["choice"], r["version"], f.v), ("busiest", "168.0 (168)", "168.0 (168)")); self.assertEqual(r["rows"][0]["origin"], "")
        f.busiest = lambda: ""; self.assertIsNone(report.build(APP, f, "busiest", NOW)["version"])
    def test_short_report_for_another_period(self):
        D, mid = d.timedelta(days=1), NOW.replace(hour=0, minute=0)
        for period, start in (("24h", NOW - D), ("30d", mid - 29 * D), ("90d", mid - 89 * D)):
            f = Fake(); r = report.short(APP, f, "latest", period, NOW); self.assertEqual(f.calls, [(start, NOW, "170.0 (170)")])
            self.assertEqual(f.asked, (start, NOW)); self.assertEqual((r["version"], r["totals"][0]["key"], r["totals"][0]["crashFreeUsers"], r["rows"][0]["id"], r["rows"][0]["origin"]), ("170.0 (170)", period, 99.0, "i0", "")); self.assertNotIn("events", r["rows"][0])
        f = Fake(); self.assertEqual(report.short(APP, f, "168.0 (168)", "90d", NOW)["version"], "168.0 (168)")
    def test_app_code_is_found_without_a_folder(self):
        bare = dict(APP, ownCode=[], folder=""); kinds = lambda app, f: {r["rows"][0]["kind"] for r in (report.build(app, f, "latest", NOW), report.short(app, f, "latest", "30d", NOW))}
        self.assertEqual(kinds(bare, Fake()), {"own"}); self.assertEqual(kinds(dict(bare, folder="/x"), Fake()), {"library"})
        f = Fake(); f.events = lambda *a: [{"blameFrame": {"library": "1Demo", "file": "A.swift", "line": "3", "symbol": "A.b()", "owner": "DEVELOPER"}, "threads": [{"crashed": True, "frames": [{"library": "1Demo", "symbol": "main", "owner": "DEVELOPER"}]}]}]
        self.assertEqual(kinds(dict(bare, platform="ios"), f), {"own"})
    def test_short_rows_can_be_listed(self):
        row = report.short(APP, Fake(), "latest", "30d", NOW)["rows"][0]
        for key in ("place", "title", "subtitle", "label", "users", "crashes", "priority", "version", "uri", "file", "line"):
            self.assertIn(key, row)
        self.assertEqual((row["place"], row["line"]), ("DemoFragment.java:1211", 1211))
        self.assertFalse({"events", "event"} & set(row))
    def test_unlisted_version(self):
        r = report.build(APP, Fake(), "99 (99)", NOW)
        self.assertEqual((r["choice"], r["version"]), ("latest", "170.0 (170)")); self.assertIn("99 (99)", r["notices"][0]["text"])
    def test_periods(self):
        f = Fake(); r = report.build(APP, f, "latest", NOW); s = {(a, b) for a, b, _ in f.calls}; D = d.timedelta(days=1)
        mid = NOW.replace(hour=0, minute=0)
        self.assertEqual(s, {(NOW - D, NOW), (NOW - 2 * D, NOW - D), (mid - 6 * D, NOW), (mid - 13 * D, mid - 6 * D), (mid - 29 * D, NOW), (mid - 89 * D, NOW), (mid, NOW)} | {(mid - i * D, mid - (i - 1) * D) for i in range(1, 7)})
        self.assertEqual([t["key"] for t in r["totals"]], ["24h", "7d", "30d", "90d"]); self.assertIsNotNone(r["totals"][1]["previous"]); self.assertIsNone(r["totals"][2]["previous"])
    def test_other_periods(self):
        D, mid = d.timedelta(days=1), NOW.replace(hour=0, minute=0)
        for period, start, bars, step, before in (("24h", NOW - D, 8, D / 8, True), ("30d", mid - 29 * D, 10, 3 * D, True), ("90d", mid - 89 * D, 15, 6 * D, False)):
            f = Fake(); asked = []; inner = f.issues; f.issues = lambda a, b, version=None: asked.append((a, b)) or inner(a, b, version); r = report.build(APP, f, "latest", NOW, period)
            self.assertEqual((r["period"], len(r["daily"]), len(r["rows"][0]["days"])), (period, bars, bars)); self.assertIn((start, NOW), asked)
            self.assertEqual((r["daily"][0]["from"], r["daily"][-1]["to"]), (start.isoformat(), NOW.isoformat())); self.assertEqual(r["daily"][1]["from"], (start + step).isoformat())
            self.assertEqual(f.asked, (start, NOW)); t = next(t for t in r["totals"] if t["key"] == period); self.assertEqual(bool(t["previous"]), before); self.assertIn((start, NOW, None), f.calls)
        self.assertEqual(report.build(APP, Fake(), "latest", NOW)["period"], "7d")
    def test_daily_numbers(self):
        class Days(Fake):
            def summary(s, a, b, version=None): return dict(Fake.summary(s, a, b, version), crashes=a.day)
            def issues(s, a, b, version=None):
                rows = Fake.issues(s, a, b, version); return [dict(i, crashes=a.day) for i in rows] if b - a > d.timedelta(days=1) or a.day in (25, 30) else []
        r = report.build(APP, Days(), "latest", NOW)
        self.assertEqual([(x["date"], x["crashes"]) for x in r["daily"]], [("2026-12-%d" % n, n) for n in range(24, 31)])
        self.assertEqual(r["rows"][0]["days"], [0, 25, 0, 0, 0, 0, 30])
    def test_everything_recorded_with_the_crash(self):
        event = dict(EV[3]["events"][0], eventTime="2026-12-27T16:08:23Z", appOrientation="PORTRAIT", processState="FOREGROUND", memory={"used": "3", "free": "1"}, storage={"used": "1", "free": "0"},
                     customKeys={"tool": "logo"}, logs=[{"logTime": "2026-12-27T16:08:20Z", "message": "opened"}], user={"id": "SECRET"},
                     breadcrumbs=[{"title": "e%d" % i, "eventTime": "2026-12-27T16:07:%02dZ" % i, "params": {"n": str(i)}} for i in range(40)])
        with mock.patch.object(Fake, "events", lambda s, i, version=None, *dates: [event, event]): row = report.build(APP, Fake(), "latest", NOW)["rows"][0]
        self.assertEqual(len(row["events"]), 2); row = row["events"][0]
        self.assertEqual((len(row["steps"]), row["steps"][-1]), (40, {"time": "2026-12-27T16:07:39Z", "name": "e39", "params": {"n": "39"}}))
        self.assertEqual((row["logs"], row["keys"]), ([{"time": "2026-12-27T16:08:20Z", "text": "opened"}], {"tool": "logo"}))
        self.assertEqual((row["facts"]["memory"], row["facts"]["state"], row["facts"]["orientation"]), ({"used": 3, "free": 1}, "FOREGROUND", "PORTRAIT"))
        self.assertNotIn("SECRET", json.dumps(row))
    def test_crash_in_a_system_library(self):
        from tests.test_analyze import THREADS
        event = dict(THREADS, blameFrame={"symbol": "objc_class::realizeIfNeeded()", "library": "libobjc.A.dylib"}, eventTime="2026-12-29T01:00:00Z"); issue = dict(title="[libobjc.A.dylib] objc_class::realizeIfNeeded()", subtitle="EXC", id="i", users=1, crashes=1, signals=[], uri="")
        row = report._row(dict(APP, platform="ios"), issue, [event], "2 (2)", APP["ownCode"]); self.assertEqual((row["place"], row["library"]), ("objc_class::realizeIfNeeded()", "libobjc.A.dylib")); self.assertEqual(row["events"][0]["own"], [3]); self.assertIn("EditVC.tap()", row["events"][0]["trace"])
        self.assertEqual([t["crashed"] for t in row["event"]["threads"]], [True], "the other threads are large and tell nothing")
        for title, place in (("[QuartzCore] CA::Layer::sublayers()", "CA::Layer::sublayers()"), ("[DemoApp] SavedPhotosVC.swift - SavedPhotosVC.changed(index:)", "SavedPhotosVC.changed(index:)"), ("[A.b] ", "[A.b]"), ("com.ui.Editor.save", "Editor.save"), ("[libobjc.A.dylib] class_createInstance", "class_createInstance")): self.assertEqual(report._row(APP, dict(issue, title=title), [], "", APP["ownCode"])["place"], place, title)
    def test_nothing_recorded(self):
        with mock.patch.object(Fake, "events", lambda s, i, version=None, *dates: []): row = report.build(APP, Fake(), "latest", NOW)["rows"][0]
        self.assertEqual((row["events"], row["time"], row["event"]), ([], "", {}))
    def test_totals_use_the_console_user_count(self):
        t = report.build(APP, Fake(), "latest", NOW)["totals"]; self.assertEqual([x["users"] for x in t], [5, 5, 5, 5]); self.assertEqual(t[1]["previous"]["users"], 5)
        t = report.build(dict(APP, platform="ios"), Fake(), "latest", NOW)["totals"]; self.assertEqual(t[0]["users"], 1)
    def test_new_today(self):
        self.assertEqual(report.build(APP, Fake(["i0"]), "latest", NOW - d.timedelta(days=3))["newIds"], [])
        self.assertEqual(report.build(APP, Fake(["i0", "i1"]), "latest", NOW)["newIds"], ["i1"])
        self.assertEqual(report.build(APP, Fake(["i0", "i1"]), "latest", NOW)["newIds"], ["i1"])
        self.assertEqual(report.build(APP, Fake(["i0", "i1"]), "all", NOW)["newIds"], [])
    def test_wrong_app(self):
        self.assertEqual([n["kind"] for n in report.build(APP, Fake([], 0), "latest", NOW)["notices"]], ["wrong_app"])
        self.assertEqual(report.build(APP, Fake([]), "latest", NOW)["notices"], [])
    def test_row(self):
        r = report.build(APP, Fake(), "latest", NOW)["rows"][0]
        self.assertEqual((r["kind"], r["priority"], r["place"], r["version"]), ("own", "LOW", "DemoFragment.java:1211", "170.0 (170)"))
        self.assertIn("at com.ui.fragment.demo.DemoFragment$17.onClick(DemoFragment.java:1211)", r["events"][0]["trace"])
        self.assertNotIn("installationUuid", json.dumps(r))
