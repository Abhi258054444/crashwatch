import datetime as d, unittest
from crashwatch import message as m
TODAY = d.date(2026, 12, 30)
A = {"id": "a", "name": "DemoWork", "platform": "android", "messageName": "DemoApp"}
I = {"id": "i", "name": "DemoApp", "platform": "ios"}
def row(i, kind="own", first="170.0", origin="", **k): return dict({"id": i, "kind": kind, "firstVersion": first, "origin": origin, "signals": []}, **k)
def rep(rows, free=99.9, version="170.0 (170)", when=None, crashes=None):
    when = when or d.datetime(2026, 12, 30, 12).astimezone()
    return {"version": version, "rows": rows, "fetchedAt": when.isoformat(), "totals": [{"key": "7d", "crashes": len(rows) if crashes is None else crashes, "crashFreeUsers": free}]}
def line(rows, free=99.9, reported=None, app=A, **k): return m.line(app, rep(rows, free, **k), reported, TODAY)
class MessageTest(unittest.TestCase):
    def test_new_and_old_app_crashes_use_the_same_limits(self):
        x = line([row("1"), row("2", first="160.0"), row("3", "system")], 99.78); self.assertEqual((x["impact"], x["why"]), ("OK", "1 new crash in app code, 99.78% crash-free users"))
        self.assertEqual(x["text"], "DemoApp (And) (170.0.170) : Done\nHave 2 new and 1 old crash (Crash-free user 99.78 %)")
        for free, want in ((98.99, "HIGH"), (99.0, "MEDIUM"), (99.25, "LOW"), (99.5, "OK"), (None, "UNKNOWN")): self.assertEqual(line([row("1")], free)["impact"], want, free)
        self.assertNotIn("Done", line([row("1")], 98.5)["text"])
    def test_old_app_crashes_use_the_limits(self):
        for free, want in ((98.99, "HIGH"), (99.0, "MEDIUM"), (99.2499, "MEDIUM"), (99.25, "LOW"), (99.4999, "LOW"), (99.5, "OK"), (100, "OK"), (None, "UNKNOWN")):
            self.assertEqual(line([row("1")], free, {"1": "2026-12-29"})["impact"], want, free)
    def test_other_code_has_its_own_words(self):
        x = line([row("1", "system"), row("2", "system", first="1.0")], 90); self.assertEqual((x["impact"], x["text"].split("\n")[1]), ("HIGH", "Have 1 new and 1 old system crash, High impact (Crash-free user 90.00 %)")); self.assertNotIn("Done", x["text"])
        self.assertIn("1 new library crash", line([row("1", "library")], 90)["text"]); self.assertIn("2 new crash", line([row("1", "library"), row("2", "system")], 90)["text"])
    def test_mod_and_debug_builds(self):
        x = line([row("1", origin="mod"), row("2", first="1.0")], 99.87, {"2": ""}); self.assertEqual(x["text"].split("\n")[1], "Have 1 old crash, 1 mod apk crash (Crash-free user 99.87 %)"); self.assertEqual(x["impact"], "OK")
        x = line([row(str(n), origin="debug") for n in range(4)], 98.78, app=I, version="2.22 (2.22.4)"); self.assertEqual((x["impact"], x["text"]), ("LOW", "DemoApp (iOS) (2.22) : Done\nHave 4 debug build crash, Low impact (Crash-free user 98.78 %)"))
        x = line([row("1", origin="maybe_mod")]); self.assertEqual(x["impact"], "OK"); self.assertIn("probably", x["why"])
        self.assertIn("1 probably mod apk crash", line([row("1", "library", origin="maybe_mod")])["text"])
    def test_crash_while_opening_is_high_from_three_users(self):
        rows = [row("1", "system", origin="start", users=2), row("2", "system", first="1.0", origin="start", users=1)]
        x = line(rows, 99.98, {"1": "", "2": ""}); self.assertEqual((x["impact"], x["why"]), ("HIGH", "2 crashes while the app is opening")); self.assertEqual(x["text"].split("\n")[1], "Have 2 old app opening crash, High impact (Crash-free user 99.98 %)")
        self.assertEqual(line([row("1", origin="start", users=3)], None)["impact"], "HIGH")
    def test_crash_while_opening_is_at_least_medium_for_fewer_users(self):
        for free, want in ((98.9, "HIGH"), (99.1, "MEDIUM"), (99.3, "MEDIUM"), (99.98, "MEDIUM"), (None, "UNKNOWN")):
            self.assertEqual(line([row("1", "system", origin="start", users=2), row("2")], free)["impact"], want, free)
        self.assertEqual(line([row("1", "system", origin="start", users=1)], 99.98)["why"], "1 crash while the app is opening, 99.98% crash-free users")
        self.assertEqual(line([row("1", origin="start")], 99.98)["impact"], "MEDIUM", "a saved crash without its users")
    def test_percentage_counts_for_libraries_and_the_system_too(self):
        for kind in ("system", "library"):
            for free, want in ((97.0, "HIGH"), (99.1, "MEDIUM"), (99.3, "LOW"), (99.5, "OK"), (None, "UNKNOWN")): self.assertEqual(line([row("1", kind)], free)["impact"], want, (kind, free))
        self.assertEqual(line([row("1", "system")], 97.0)["why"], "All crashes are in the phone's system, 97.00% crash-free users")
        self.assertEqual(line([row("1", "system"), row("2", "library")], 97.0)["why"], "No crash is in app code, 97.00% crash-free users")
        self.assertEqual(line([row("1", origin="debug"), row("2", "library")], 97.0)["impact"], "HIGH")
    def test_debug_builds_and_mod_apks_stay_low(self):
        for rows in ([row("1", origin="debug")], [row("1", origin="mod"), row("2", "library", origin="mod")], [row("1", origin="mod"), row("2", origin="debug")]):
            for free in (90, 99.9, None): self.assertEqual(line(rows, free)["impact"], "LOW", (rows, free))
        self.assertEqual(line([row("1", origin="mod"), row("2", origin="debug")], 90)["why"], "All crashes are from debug builds and mod APKs")
    def test_impact_is_written_only_when_there_is_one(self):
        self.assertIn("Medium impact", line([row("1")], 99.1, {"1": ""})["text"]); self.assertNotIn("impact", line([row("1")], 99.9, {"1": ""})["text"]); self.assertNotIn("impact", line([])["text"])
    def test_no_crashes_and_closed_issues(self):
        self.assertEqual((line([])["text"], line([])["impact"]), ("DemoApp (And) (170.0.170) : Done", "NONE"))
        x = line([], 99.4, crashes=2); self.assertEqual(x["impact"], "UNKNOWN"); self.assertIn("(Crash-free user 99.40 %)", x["text"]); self.assertIn("closed", x["why"])
    def test_numbers_that_are_not_from_today(self):
        x = line([row("1")], when=d.datetime(2026, 12, 29, 12).astimezone()); self.assertTrue(x["stale"]); self.assertEqual((x["text"], x["ids"], x["impact"]), ("DemoApp (And) : Not updated today", [], ""))
        x = m.line(A, None, None, TODAY); self.assertTrue(x["stale"]); self.assertEqual(x["ids"], [])
        self.assertTrue(m.line(A, dict(rep([]), fetchedAt="x"), None, TODAY)["stale"])
    def test_period(self):
        r = rep([row("1")]); r["totals"][0]["key"] = "90d"; x = m.line(A, r, None, TODAY, "90d"); self.assertIn("Crash-free user 99.90 %", x["text"])
        self.assertIn("Date : 30/12/2026 (last 90 days)\n\n", m.compose([x], TODAY, "90d")); self.assertIn("Date : 30/12/2026\n\n", m.compose([x], TODAY, "7d"))
    def test_note(self):
        note = dict(A, note="we are checking it"); self.assertIn("1 new crash, Low impact, we are checking it (Crash-free", line([row("1")], 99.3, app=note)["text"]); self.assertEqual(line([], app=note)["text"], "DemoApp (And) (170.0.170) : Done\nwe are checking it")
    def test_copy_makes_crashes_old_from_the_next_day(self):
        rows = [row("1"), row("2", first="1.0")]; seen = m.mark(rep(rows), None, ["1", "2", "gone"], TODAY); self.assertEqual(seen, {"1": "2026-12-30", "2": ""})
        self.assertEqual(line(rows, reported=seen)["text"], line(rows)["text"])
        x = m.line(A, rep(rows + [row("9", first="1.0")], when=d.datetime(2026, 12, 31, 12).astimezone()), seen, d.date(2026, 12, 31)); self.assertIn("1 new and 2 old", x["text"])
        self.assertEqual(m.mark(rep(rows), seen, ["1"], d.date(2026, 12, 31))["1"], "2026-12-30")
    def test_layout(self):
        L = [dict(line([]), name="DemoApp", platform="android"), dict(line([], app=dict(A, messageName="1Demo"))), line([], app=I, version="2.22 (2.22.4)")]
        self.assertEqual([x["title"] for x in m.arrange(L)], ["DemoApp (iOS)", "DemoApp (And)", "1Demo (And)"])
        self.assertEqual(m.compose(L, TODAY), "App Crash Status\nDate : 30/12/2026\n\nDemoApp (iOS) (2.22) : Done\nDemoApp (And) (170.0.170) : Done\n\n1Demo (And) (170.0.170) : Done")
