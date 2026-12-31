import copy, datetime as d, os, tempfile, unittest
from unittest import mock
from crashwatch import mirror, store, track
from crashwatch.firebase import FirebaseError
UTC = d.timezone.utc
def v(n): return {"name": "%d.0" % n, "code": str(n)}
def name(n): return "%d.0 (%d)" % (n, n)
class FakeClient:
    """Users per version, each with the day the version came out, and crashes of the one issue per version."""
    def __init__(s): s.users, s.born, s.crashes, s.hidden, s.asked, s.broken, s.when = {name(170): 11226}, {name(170): 0}, {name(170): 1}, set(), [], None, {}
    def _check(s):
        if s.broken: raise s.broken
    def releases(s, days=7): s._check(); return [x for x in s.users if x not in s.hidden]
    def _crashed(s, start, end):
        """`when` tells on which day a version's crashes were. Without it they are always in the period."""
        at = lambda x: DAY0 + d.timedelta(days=s.when[x]); return {x: n for x, n in s.crashes.items() if n and (x not in s.when or start <= at(x) <= end)}
    def versions(s, start, end, issue=None): s._check(); return s._crashed(start, end)
    def crashing_versions(s, start, end): s._check(); return list(s.others)
    others = ()
    def summary(s, start, end, version=None, issue=None):
        s._check(); s.asked.append((version, issue)); names = [version] if isinstance(version, str) else version; day = (end - DAY0).total_seconds() / 86400
        if issue: n = sum(s._crashed(start, end).get(x, 0) for x in names); return {"crashes": n, "users": n, "totalUsers": 0}
        return {"crashes": 0, "users": 0, "totalUsers": sum(s.users.get(x, 0) for x in names if s.born.get(x, 0) <= day)}
DAY0 = d.datetime(2026, 12, 30, 12, tzinfo=UTC)
class TrackTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); p = mock.patch.dict(os.environ, {"CRASHWATCH_HOME": t.name}); p.start(); self.addCleanup(p.stop)
        self.now, self.c, self.h, self.asked = DAY0, FakeClient(), {"merged": False, "date": "", "versions": [], "fresh": True}, []
        self.app = {"id": "a", "name": "A", "folder": "/a", "branch": "master", "platform": "android", "projectId": "p", "appId": "a"}
        self.t = self.make()
    def make(self):
        def history(app, commit, since):
            self.asked.append(commit)
            if isinstance(self.h, Exception): raise self.h
            return copy.deepcopy(self.h)
        return track.Tracker(lambda: self.now, lambda job, *a: job(*a), client=lambda app: self.c, history=history)
    def record(self, issue="i1", commit="c1", result="simple", run="crash-fix-x", state="approved", version=name(170), **more):
        return dict({"name": run, "startedAt": self.now.isoformat(), "endedAt": self.now.isoformat(), "from": version, "rows": {issue: {"place": "A.java:1", "title": "T", "subtitle": "S", "uri": "u"}},
                     "last": {"state": state, "branch": run, "results": [{"issue": issue, "result": result, "commit": commit}]}}, **more)
    def begin(self, **k): self.t.take(self.app, self.record(**k)); self.t.tick([self.app]); return self.one()
    def day(self, n): self.now = DAY0 + d.timedelta(days=n); self.t.tick([self.app]); return self.one()
    def one(self, i=0): return self.t.list("a")[i]
    def merge(self, day, *versions): self.h = {"merged": True, "date": (DAY0 + d.timedelta(days=day)).isoformat(), "versions": [v(n) for n in versions], "fresh": True}
    def release(self, n, day, users, crashes=0): self.c.users[name(n)], self.c.born[name(n)], self.c.crashes[name(n)] = users, day, crashes
    def test_from_the_branch_to_gone(self):
        e = self.begin(); self.assertEqual((e["state"], e["place"], e["branch"], e["before"]), ("not_found", "A.java:1", "crash-fix-x", {"version": name(170), "crashes": 1, "users": 1, "all": 11226}))
        self.merge(2, 170); e = self.day(3); self.assertEqual((e["state"], e["version"]), ("waiting", ""), "170 is live already")
        self.merge(2, 170, 171); e = self.day(4); self.assertEqual((e["state"], e["version"], e["by"]), ("waiting", name(171), "auto")); self.assertEqual(e["mergedAt"][:10], "2027-01-01")
        self.release(171, 5, 2100); e = self.day(6); self.assertEqual((e["state"], e["after"]["all"], e["need"]), ("so_far", 2100, 33678))
        self.c.users[name(171)] = 40000; self.assertEqual(self.day(8)["state"], "so_far", "not 7 days yet"); self.assertEqual(self.day(13)["state"], "gone")
        self.c.crashes[name(171)] = 2; e = self.day(20); self.assertEqual((e["state"], e["after"]["crashes"], e["after"]["seen"]), ("still", 2, [[name(171), 2]])); self.assertEqual(self.t.still("a"), 1)
    def test_still_happening_at_the_first_crash(self):
        self.begin(); self.merge(1, 171); self.day(1); self.release(171, 2, 30, crashes=1); self.assertEqual(self.day(3)["state"], "still")
    def test_old_versions_never_count(self):
        self.begin(); self.merge(1, 171); self.c.crashes[name(170)] = 500; self.release(171, 2, 900); e = self.day(3); self.assertEqual((e["state"], e["after"]["crashes"]), ("so_far", 0))
    def test_later_versions_count_and_a_skipped_one_is_no_problem(self):
        self.begin(); self.merge(1, 171, 172); self.day(1); self.release(172, 5, 900, crashes=1); e = self.day(6); self.assertEqual((e["state"], e["version"], e["after"]["versions"]), ("still", name(171), [name(172)]))
        self.release(173, 7, 100, crashes=3); e = self.day(8); self.assertEqual(e["after"]["seen"], [[name(173), 3], [name(172), 1]])
    def test_a_version_that_firebase_does_not_list(self):
        self.begin(); self.merge(1, 171); self.day(1); self.release(171, 2, 900); self.c.hidden = {name(171)}; self.assertEqual(self.day(3)["after"]["all"], 900)
    def test_testers_are_no_release(self):
        self.begin(); self.merge(2, 171); self.release(171, 0, 19); self.assertEqual(self.day(3)["version"], name(171)); self.assertEqual(self.one()["state"], "waiting"); self.c.users[name(171)] = 20; self.assertEqual(self.day(4)["state"], "so_far")
    def test_test_builds_never_count(self):
        self.begin(); self.merge(1, 171); self.day(1)
        for x in ("171.0.debug (171)", "172.0.qarelease (172)"): self.c.users[x], self.c.crashes[x] = 5000, 9
        self.assertEqual(self.day(3)["state"], "waiting")
    def test_merged_after_the_version_was_live(self):
        """A fast-forward keeps the date of the fix, so the last day without it in the branch counts."""
        self.begin(); self.release(171, 5, 900); self.assertEqual(self.day(9)["state"], "not_found"); self.merge(0, 170, 171); e = self.day(10); self.assertEqual((e["state"], e["version"]), ("waiting", "")); self.assertEqual(e["mergedAt"][:10], "2027-01-08")
        self.merge(0, 170, 171, 172); self.assertEqual(self.day(11)["version"], name(172))
    def test_an_old_copy_of_the_branch_proves_nothing(self):
        self.begin(); self.h["fresh"] = False; self.day(9); self.merge(1, 171); self.assertEqual(self.day(10)["mergedAt"][:10], "2026-12-31")
    def test_version_stays_once_live(self):
        self.begin(); self.merge(1, 171); self.release(171, 2, 900); self.day(3); self.h = mirror.MirrorError("no"); n = len(self.asked); e = self.day(4); self.assertEqual((e["state"], e["version"], e["problem"], len(self.asked)), ("so_far", name(171), "", n))
    def test_few_users_are_never_enough(self):
        self.c.crashes[name(170)] = 5000; self.assertEqual(self.begin()["need"], 300); self.merge(1, 171); self.release(171, 2, 299); self.day(3); self.assertEqual(self.day(11)["state"], "so_far"); self.c.users[name(171)] = 300; self.assertEqual(self.day(12)["state"], "gone")
    def test_ninety_days(self):
        self.begin(); self.merge(1, 171); self.release(171, 2, 900); self.day(3); e = self.day(93); self.assertEqual((e["state"], e["done"]), ("so_far", True)); n = len(self.c.asked); self.c.crashes[name(171)] = 1; self.assertEqual(self.day(94)["state"], "so_far"); self.assertEqual(len(self.c.asked), n)
    def test_last_check_happens_when_the_mac_was_off(self):
        self.begin(); self.merge(1, 171); self.release(171, 2, 900); self.day(3); self.c.crashes[name(171)] = 1; self.assertEqual(self.day(150)["state"], "still")
    def test_version_by_hand(self):
        self.release(171, 0, 900); self.begin()
        for text in ("171", "171.0", name(171), " 171.0 "):
            self.t.set_version(self.app, "i1", text); e = self.one(); self.assertEqual((e["state"], e["version"], e["by"]), ("so_far", name(171), "hand"), text)
        self.merge(1, 172); self.assertEqual(self.day(3)["version"], name(171), "never overwritten"); self.t.set_version(self.app, "i1", ""); e = self.one(); self.assertEqual((e["state"], e["version"], e["by"]), ("waiting", name(172), "auto"))
        self.t.set_version(self.app, "i1", "180.0"); e = self.one(); self.assertEqual((e["state"], e["version"]), ("waiting", "180.0")); self.release(180, 4, 50); self.assertEqual((self.day(5)["state"], self.one()["version"]), ("so_far", name(180)))
        for bad in ("x", "1.0; rm", "171.0.debug (171)", "1" * 50, None, 5):
            with self.assertRaises(track.TrackError): self.t.set_version(self.app, "i1", bad)
        with self.assertRaises(track.TrackError): self.t.set_version(self.app, "nope", "171")
    def test_no_code_folder_works_by_hand(self):
        self.app["folder"] = ""; self.release(171, 0, 900); self.assertEqual(self.begin()["state"], "not_found"); self.assertEqual(self.asked, []); self.t.set_version(self.app, "i1", "171"); self.assertEqual(self.one()["state"], "so_far")
    def test_version_that_the_code_does_not_tell(self):
        self.begin(); self.h = {"merged": True, "date": DAY0.isoformat(), "versions": [{"name": "", "code": ""}], "fresh": True}; e = self.day(1); self.assertEqual((e["state"], e["version"], e["unreadable"]), ("waiting", "", True))
    def test_before_when_the_list_had_no_release(self):
        self.c.users[name(168)], self.c.crashes[name(168)] = 12671, 2
        for version in (None, "170.0.debug (170)", ""): self.t = self.make(); store.save("fixes", {}); self.assertEqual(self.begin(version=version)["before"]["version"], name(170))
        store.save("fixes", {}); self.c.crashes = {"170.0.debug (170)": 1}; e = self.begin(version="170.0.debug (170)"); self.assertEqual((e["before"], e["need"]), (None, None)); self.merge(1, 171); self.release(171, 2, 10**6); self.day(3); self.assertEqual(self.day(20)["state"], "so_far")
    def test_what_is_followed(self):
        for result, commit, state, n in (("simple", "c", "approved", 1), ("proven", "c", "approved", 1), ("not_proven", "c", "approved", 1), ("not_fixed", "c", "approved", 0), ("already_fixed", "c", "approved", 0), ("simple", "", "approved", 0), ("simple", "c", "solving", 0), ("simple", None, "approved", 0)):
            store.save("fixes", {}); self.t.take(self.app, self.record(result=result, commit=commit, state=state)); self.assertEqual(len(self.t.list("a")), n, (result, commit, state))
    def test_later_runs(self):
        self.begin(); self.merge(1, 171); self.release(171, 2, 900, crashes=1); self.day(3); self.t.take(self.app, self.record()); self.assertEqual(self.one()["state"], "still", "the same run changes nothing")
        self.t.take(self.app, self.record("i2", "c2", run="crash-fix-y")); self.assertEqual([e["issue"] for e in self.t.list("a")], ["i1", "i2"], "still happening first")
        self.t.take(self.app, self.record("i1", "", "not_fixed", run="crash-fix-z")); self.assertEqual(self.t.still("a"), 1); self.t.take(self.app, self.record("i1", "c9", run="crash-fix-z2", version=name(171))); e = [e for e in self.t.list("a") if e["issue"] == "i1"][0]; self.assertEqual((e["state"], e["version"], self.t.still("a")), ("not_found", "", 0))
        self.t.tick([self.app]); self.assertEqual([e["before"]["version"] for e in self.t.list("a") if e["issue"] == "i1"], [name(171)])
        self.t.take(self.app, self.record("i1", "c1")); self.assertEqual([e["run"] for e in self.t.list("a") if e["issue"] == "i1"], ["crash-fix-z2"], "an older run does not come back")
    def test_problems_keep_the_last_state(self):
        self.begin(); self.merge(1, 171); self.release(171, 2, 900); self.day(3); self.c.broken = FirebaseError("offline"); e = self.day(4); self.assertEqual((e["state"], e["after"]["all"], e["checkedAt"][:10]), ("so_far", 900, "2027-01-02")); self.assertIn("internet", e["problem"].lower())
        self.c.broken = None; self.now += d.timedelta(minutes=10); self.t.tick([self.app]); self.assertNotEqual(self.one()["problem"], "", "not at once"); self.now += d.timedelta(hours=1); self.t.tick([self.app]); self.assertEqual(self.one()["problem"], "")
    def test_one_failing_entry(self):
        self.t.take(self.app, self.record()); self.t.take(self.app, self.record("i2", "c2", run="r2")); real = self.t._history
        def history(app, commit, since):
            if commit == "c1": raise KeyError("x")
            return real(app, commit, since)
        self.t._history = history
        with mock.patch("traceback.print_exc"): self.t.tick([self.app])
        got = {e["issue"]: e["problem"] for e in self.t.list("a")}; self.assertEqual(got["i2"], ""); self.assertIn("KeyError", got["i1"])
    def test_once_a_day(self):
        self.begin(); n = len(self.asked); self.now += d.timedelta(hours=2); self.t.tick([self.app]); self.assertEqual(len(self.asked), n); self.day(1); self.assertEqual(len(self.asked), n + 1)
    def test_removed_app_and_damaged_file(self):
        self.begin(); self.t.tick([]); self.assertEqual(self.t.still("a"), 0 if self.one()["state"] != "still" else 1); store.save("fixes", {"a": {"i1": "junk", "i2": {}}, "b": 5}); self.assertEqual(self.t.list("a"), []); self.assertEqual(self.t.list("b"), []); self.t.tick([self.app])
        store.save("fixes", ["junk"]); self.assertEqual(self.t.list("a"), []); self.t.tick([self.app]); self.t.take(self.app, self.record()); self.assertEqual(len(self.t.list("a")), 1)
    def test_ios_versions(self):
        self.app["platform"] = "ios"; self.c.users, self.c.born, self.c.crashes = {"2.22 (2.22.4)": 4144}, {}, {"2.22 (2.22.4)": 2}; self.begin(version="2.22 (2.22.4)"); self.h = {"merged": True, "date": DAY0.isoformat(), "versions": [{"name": "2.22", "code": "2.22.4"}, {"name": "2.23", "code": "2.23.1"}], "fresh": True}
        self.assertEqual(self.day(1)["version"], "2.23 (2.23.1)"); self.c.users["2.23 (2.23.2)"] = 60; self.assertEqual((self.day(2)["state"], self.one()["after"]["versions"]), ("so_far", ["2.23 (2.23.2)"]))
        self.t.set_version(self.app, "i1", "2.22"); self.assertEqual(self.one()["version"], "2.22 (2.22.4)")
    def test_ios_hotfix_is_later(self):
        self.app["platform"] = "ios"; self.c.users, self.c.born, self.c.crashes = {"2.22 (44)": 4000}, {}, {"2.22 (44)": 2}; self.begin(version="2.22 (44)"); self.h = {"merged": True, "date": DAY0.isoformat(), "versions": [{"name": "2.23", "code": "45"}], "fresh": True}
        self.day(1); self.c.users.update({"2.23 (45)": 9000}); self.day(2); self.c.users["2.23.1 (46)"], self.c.crashes["2.23.1 (46)"] = 9000, 40; self.assertEqual(self.day(12)["state"], "still")
        self.assertTrue(track._from("ios", "2.23 (45)", "2.23.0 (45)")); self.assertFalse(track._from("ios", "2.22.9 (99)", "2.23 (45)"))
    def test_still_happening_stays(self):
        """The crash of the first days leaves the 90 days that Firebase answers for before the last check."""
        self.begin(); self.merge(1, 171); self.day(1); self.release(171, 2, 40000, crashes=1); self.c.when[name(171)] = 2.2; self.assertEqual(self.day(3)["state"], "still")
        for n in (92, 95): e = self.day(n); self.assertEqual((e["state"], e["after"]["crashes"], e["after"]["seen"]), ("still", 1, [[name(171), 1]]))
        self.assertTrue(e["done"]); self.t.set_version(self.app, "i1", "170"); self.t.set_version(self.app, "i1", "171"); self.assertEqual(self.one()["after"]["crashes"], 0, "another version starts anew")
    def test_testers_before_the_merge_do_not_count(self):
        self.release(171, -5, 5, crashes=1); self.c.when[name(171)] = -3; self.begin(); self.merge(1, 171); self.c.users[name(171)] = 5000; self.c.born[name(171)] = 2; self.assertEqual(self.day(5)["state"], "so_far")
    def test_build_number_of_the_store_differs(self):
        self.app["platform"] = "ios"; self.c.users, self.c.born, self.c.crashes = {"2.21 (80)": 4000, "2.22 (87)": 3000}, {}, {"2.21 (80)": 2}; self.begin(version="2.21 (80)"); self.c.crashes["2.22 (87)"] = 1
        self.h = {"merged": True, "date": DAY0.isoformat(), "versions": [{"name": "2.22", "code": "1"}], "fresh": True}; e = self.day(1); self.assertEqual((e["state"], e["version"]), ("waiting", ""))
        self.h["versions"].append({"name": "2.23", "code": "1"}); self.day(2); self.c.users["2.23 (90)"] = 100; e = self.day(3); self.assertEqual((e["state"], e["version"], e["after"]["versions"]), ("so_far", "2.23 (90)", ["2.23 (90)"]))
    def test_android_build_number_that_differs_or_is_missing(self):
        for code in ("1", ""):
            self.setUp(); self.begin(); self.h = {"merged": True, "date": DAY0.isoformat(), "versions": [{"name": "170.0", "code": code}, {"name": "171.0", "code": code}], "fresh": True}; self.c.crashes[name(170)] = 9
            e = self.day(1); self.assertEqual((e["state"], e["version"].split(" ")[0]), ("waiting", "171.0"), code); self.release(171, 2, 500); e = self.day(3); self.assertEqual((e["state"], e["version"], e["after"]["versions"]), ("so_far", name(171), [name(171)]))
    def test_same_name_with_a_newer_build_has_the_fix(self):
        self.app["platform"] = "ios"; self.c.users, self.c.born, self.c.crashes = {"2.69 (2.69.3)": 4000}, {}, {"2.69 (2.69.3)": 2}; self.begin(version="2.69 (2.69.3)"); self.h = {"merged": True, "date": DAY0.isoformat(), "versions": [{"name": "2.69", "code": "2.69.4"}], "fresh": True}
        self.day(1); self.c.users["2.69 (2.69.4)"] = 90; e = self.day(2); self.assertEqual((e["state"], e["after"]["versions"]), ("so_far", ["2.69 (2.69.4)"]))
    def test_typed_version_that_only_other_crashes_tell(self):
        self.begin(); self.release(183, 0, 10206); self.c.hidden = {name(183)}; self.c.others = (name(183), "x.debug (1)"); self.t.set_version(self.app, "i1", "183.0"); self.assertEqual((self.one()["state"], self.one()["version"]), ("so_far", name(183)))
    def test_a_version_live_at_the_merge_is_never_chosen_later(self):
        self.c.users[name(169)], self.c.crashes = 9000, {name(169): 1}; self.begin(version=name(169)); self.c.crashes[name(170)] = 4; self.merge(1, 170)
        for n in (2, 89, 91, 120): e = self.day(n); self.assertEqual((e["state"], e["version"]), ("waiting", ""), n)
    def test_merged_long_ago_and_never_looked(self):
        self.c.users[name(169)], self.c.crashes = 9000, {name(169): 1}; self.begin(version=name(169)); self.c.crashes[name(170)] = 4; self.merge(1, 170); self.assertEqual(self.day(150)["version"], "")
    def test_a_failed_save_blocks_nothing(self):
        self.t.take(self.app, self.record()); self.t.take(self.app, self.record("i2", "c2", run="r2")); real, fails = self.t._put, [1]
        def put(*a):
            if fails: fails.pop(); raise OSError("disk full")
            return real(*a)
        self.t._put = put
        with mock.patch("traceback.print_exc"): self.t.tick([self.app])
        self.assertEqual([e["busy"] for e in self.t.list("a")], [False, False]); self.assertEqual(sorted(bool(e["checkedAt"]) for e in self.t.list("a")), [False, True]); self.t.tick([self.app]); self.assertTrue(all(e["checkedAt"] for e in self.t.list("a")))
    def test_restart_right_after_a_typed_version(self):
        self.release(171, 0, 900); self.begin(); self.t._submit = lambda *a: None; self.t.set_version(self.app, "i1", "171"); self.t = self.make(); self.t.tick([self.app]); self.assertEqual(self.one()["state"], "so_far")
    def test_a_run_brought_back_with_another_commit(self):
        self.begin(); self.t.take(self.app, self.record(commit="c5")); self.t.tick([self.app]); self.now += d.timedelta(days=1); self.t.tick([self.app]); self.assertEqual((self.one()["commit"], self.asked[-1]), ("c5", "c5"))
    def test_no_emails(self):
        r = self.record(); r["rows"]["i1"]["subtitle"] = "Bad user joe@example.com"; self.t.take(self.app, r); self.assertNotIn("joe@", str(store.load("fixes", {})))
