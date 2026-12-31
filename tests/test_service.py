import datetime as d, os, tempfile, threading, unittest
from unittest import mock
from crashwatch import service, solve, store, analyze
from crashwatch.firebase import FirebaseError
class Now:
    def __init__(s): s.t = d.datetime(2026, 12, 30, 5, 59).astimezone()
    def __call__(s): return s.t
def rep(ids, choice="latest"):
    return {"choice": choice, "version": "170.0 (170)", "versions": [], "totals": [], "newIds": [], "notices": [], "fetchedAt": "x",
            "rows": [{"id": i, "priority": "LOW", "version": "170.0 (170)", "title": i, "event": {}, "file": "", "line": 0, "symbol": ""} for i in ids]}
class ServiceTest(unittest.TestCase):
    def test_tests_cannot_reach_real_data(self):
        import tests; self.assertTrue(tests._safe and "Application Support" not in store.home())
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        p = mock.patch.dict(os.environ, {"CRASHWATCH_HOME": t.name}); p.start(); self.addCleanup(p.stop)
        self.now, self.opened, self.builds, self.analyzed, self.broken = Now(), [], [], [], {}
        self.ids = ["i1", "i2"]; store.save("apps", [{"id": "a"}, {"id": "b"}])
        self.s = self.make()
    def make(self):
        def build(app, choice):
            self.builds.append((app["id"], choice))
            if app["id"] in self.broken: raise FirebaseError(self.broken[app["id"]])
            return rep(self.ids, choice)
        def reason(app, row, info):
            self.analyzed.append((app["id"], row["id"])); r = {"what": "w", "why": "y", "certainty": "likely", "file": ""}
            analyze.remember(app["id"], row["id"], row["version"], r); return r
        s = service.Service(self.now, lambda: self.opened.append(1), build, reason, lambda app: {"path": "/x", "version": {}, "stale": False, "date": "d"})
        self.addCleanup(s.stop); self.addCleanup(lambda: self.assertTrue(s.wait_idle())); return s
    def six(self): self.now.t = self.now.t.replace(hour=6, minute=0)

    def test_ios_uses_the_most_used_version(self):
        store.save("apps", [{"id": "a", "platform": "ios"}]); self.assertEqual(self.s.choice("a"), "busiest"); self.six(); self.s.tick(); self.assertEqual(self.builds, [("a", "busiest")]); self.assertIsNone(self.s.state("a")["latestError"])
    def test_ios_without_code_asks_for_no_reasons(self):
        store.save("apps", [{"id": "a", "platform": "ios", "folder": ""}]); self.s.refresh("a"); self.s.wait_idle(); self.s.explain("a", "i1", True); self.s.wait_idle()
        self.assertEqual(self.analyzed, []); st = self.s.state("a"); self.assertEqual((st["code"], st["report"]["rows"][0]["reasonState"]), ({"none": True}, "none"))
    def message(self): return self.s.message()
    def fresh(self, choice="latest"):
        r = rep(self.ids, choice); r["fetchedAt"] = self.now.t.isoformat(); r["totals"] = [{"key": "7d", "crashes": 2, "crashFreeUsers": 99.9}]
        for x in r["rows"]: x.update(kind="own", firstVersion="170.0", origin="", signals=[])
        return r
    def test_message_copy_and_edit(self):
        store.save("apps", [{"id": "a", "name": "A"}]); self.s._build = lambda app, choice: self.fresh(choice); self.s.refresh("a")
        m = self.message(); self.assertIn("Have 2 new crash", m["text"]); self.assertEqual((m["edited"], m["changed"], m["lines"][0]["ids"]), (False, False, ["i1", "i2"]))
        self.s.copied({"a": ["i1", "i2"], "zzz": ["x"], "b": "bad"}); self.assertEqual(self.message()["text"], m["text"]); self.assertEqual(list(store.load("reported", {})), ["a"])
        self.s.edit_message("mine", m["auto"]); x = self.message(); self.assertEqual((x["text"], x["edited"], x["changed"]), ("mine", True, False))
        self.ids = ["i1"]; self.s.refresh("a"); self.assertTrue(self.message()["changed"]); self.s.edit_message(None, ""); self.assertFalse(self.message()["edited"])
        self.s.edit_message("mine", ""); self.now.t += d.timedelta(days=1); self.s.refresh("a"); x = self.message(); self.assertFalse(x["edited"]); self.assertIn("Have 1 old crash", x["text"])
    def test_app_page_period(self):
        store.save("apps", [{"id": "a", "name": "A"}])
        def build(app, choice, period="7d"):
            self.builds.append((choice, period))
            if self.broken: raise FirebaseError("offline")
            return dict(self.fresh(choice), period=period, versions=["v1", "v2"])
        self.s._update_code = lambda app: {"path": "/x", "commit": "c", "version": {}, "stale": False, "date": "d"}
        self.s._build = build; self.s.refresh("a"); self.assertTrue(self.s.wait_idle()); self.analyzed.clear(); self.ids = ["i8", "i9"]
        self.s.view_period("a", "90d"); self.assertTrue(self.s.wait_idle()); st = self.s.state("a"); self.assertEqual((st["period"], st["report"]["period"], st["choice"], len(st["versions"])), ("90d", "90d", "latest", 2))
        self.assertEqual(self.analyzed, []); self.s.explain("a", "i9"); self.assertTrue(self.s.wait_idle()); self.assertEqual(self.analyzed, [("a", "i9")]); self.assertEqual(self.s.state("a")["report"]["rows"][1]["reasonState"], "ready")
        self.assertEqual(self.s.state("a", "7d")["report"]["period"], "7d"); self.assertEqual(self.s.overview()[0]["report"]["fetchedAt"], self.fresh()["fetchedAt"]); self.assertNotIn("latest|90d", store.load("reports", {})["a"])
        self.builds.clear(); self.s.start("a", "v2", "90d"); self.assertTrue(self.s.wait_idle()); self.assertEqual(sorted(self.builds), [("v2", "7d"), ("v2", "90d")])
        self.builds.clear(); self.s.start("a", None, "90d"); self.assertTrue(self.s.wait_idle()); self.assertEqual(self.builds, [("v2", "90d")])
        self.broken = {"a": "offline"}; self.s.start("a", None, "90d"); self.assertTrue(self.s.wait_idle()); self.assertEqual(self.s.state("a")["error"]["kind"], "offline"); self.assertIsNone(self.s.state("a", "7d")["error"]); self.broken = {}
        self.s.start("a", "v1"); self.assertTrue(self.s.wait_idle()); self.assertIsNone(self.s.state("a")["report"]); x = self.s.page("a"); self.assertTrue(x["busy"] or x["report"]); self.assertTrue(self.s.wait_idle()); self.assertEqual((self.s.page("a")["report"]["period"], self.s.page("a")["busy"]), ("90d", False))
        self.s.view_period("a", "bad"); self.assertEqual(self.s.state("a")["period"], "90d"); self.now.t += d.timedelta(days=1); self.assertEqual(self.s.state("a")["period"], "7d")
    def test_message_period(self):
        store.save("apps", [{"id": "a", "name": "A"}]); self.s._build = lambda app, choice: self.fresh(choice); self.s.refresh("a"); asked = []
        def short(app, choice, period):
            asked.append((choice, period))
            if self.broken: raise FirebaseError("offline")
            r = self.fresh(choice); r["rows"] = r["rows"][:1]; r["totals"][0].update(key=period, crashFreeUsers=98.5); return r
        self.s._short = short; self.assertEqual(self.message()["period"], "7d")
        self.s.message_period("90d"); self.assertTrue(self.s.wait_idle()); x = self.message(); self.assertEqual((x["period"], asked), ("90d", [("latest", "90d")])); self.assertIn("last 90 days", x["text"]); self.assertIn("Have 1 new crash, High impact (Crash-free user 98.50 %)", x["text"])
        self.s.message_version("a", "168.0 (168)"); self.assertTrue(self.s.wait_idle()); self.assertEqual(asked[-1], ("168.0 (168)", "90d")); self.s.message_version("a", "latest"); self.assertTrue(self.s.wait_idle())
        self.s.copied({"a": ["i1", "i2"]}); self.assertEqual(list(store.load("reported", {})["a"]), ["i1"])
        self.broken = {"x": 1}; self.s.refresh_message(); self.assertTrue(self.s.wait_idle()); self.assertEqual(self.message()["lines"][0]["error"]["kind"], "offline")
        self.s.message_period("7d"); self.assertTrue(self.s.wait_idle()); self.assertIn("Have 2 new crash", self.message()["text"])
        self.s.message_period("bad"); self.assertEqual(self.message()["period"], "7d"); self.broken = {}
        self.s.message_period("30d"); self.assertTrue(self.s.wait_idle()); self.now.t += d.timedelta(days=1); self.assertEqual(self.message()["period"], "7d")
    def test_message_has_its_own_version(self):
        self.s._build = lambda app, choice: self.builds.append((app["id"], choice)) or self.fresh(choice)
        self.s.message_version("a", "168.0 (168)"); self.s.wait_idle(); self.assertEqual(self.builds, [("a", "168.0 (168)")]); self.assertEqual(self.s.choice("a"), "latest"); self.assertEqual(self.message()["lines"][0]["choice"], "168.0 (168)")
        self.builds.clear(); self.s.refresh_message(); self.s.wait_idle(); self.assertEqual(sorted(self.builds), [("a", "168.0 (168)"), ("b", "latest")])
        self.builds.clear(); self.six(); self.s.tick(); self.assertIn(("a", "168.0 (168)"), self.builds)
    def test_opens_once_per_day(self):
        self.s.tick(); self.assertEqual(self.builds, [])
        self.six(); [self.s.tick() for _ in range(20)]; self.make().tick()
        self.assertEqual((len(self.opened), len(self.builds)), (1, 2))
        self.now.t += d.timedelta(days=1); self.s.tick(); self.assertEqual(len(self.opened), 2)
    def test_offline_retries_quietly(self):
        self.six(); self.broken = {"a": "offline", "b": "offline"}; self.s.tick(); self.assertEqual(self.opened, [])
        self.broken = {}; self.s.tick(); self.assertEqual(len(self.opened), 1)
    def test_signin_problem_still_opens(self):
        self.six(); self.broken = {"a": "signin", "b": "signin"}; self.s.tick(); self.s.tick()
        self.assertEqual((len(self.opened), len(self.builds)), (1, 2))
        self.now.t += d.timedelta(minutes=16); self.s.tick(); self.assertEqual(len(self.builds), 4)
    def test_one_app_failing_keeps_its_last_report(self):
        self.s.refresh("a"); self.six(); self.broken = {"a": "access"}; self.s.tick()
        a, b = self.s.state("a"), self.s.state("b")
        self.assertEqual(a["error"]["kind"], "access"); self.assertEqual(a["report"]["fetchedAt"], "x"); self.assertIsNone(b["error"]); self.assertTrue(b["report"])
    def test_daily_always_checks_latest(self):
        self.s.refresh("a", "all"); self.builds.clear(); self.six(); self.s.tick()
        self.assertIn(("a", "latest"), self.builds); self.assertEqual(self.s.state("a")["choice"], "all")
    def test_two_refreshes_share_one_fetch(self):
        gate, started = threading.Event(), threading.Event(); inner = self.s._build
        def slow(app, choice): started.set(); gate.wait(5); return inner(app, choice)
        self.s._build = slow
        ts = [threading.Thread(target=self.s.refresh, args=("a",)) for _ in range(2)]
        ts[0].start(); started.wait(5); ts[1].start(); ts[1].join(0.1); self.assertTrue(ts[1].is_alive()); gate.set(); [t.join(5) for t in ts]
        self.s.wait_idle(); self.assertEqual(len(self.builds), 1); self.assertEqual(sorted(self.analyzed), [("a", "i1"), ("a", "i2")])
        self.s.refresh("a"); self.s.wait_idle(); self.assertEqual(len(self.analyzed), 2)
    def test_rows_before_reasons_and_failed_retry(self):
        gate = threading.Event(); good = self.s._reason
        def bad(*a): gate.wait(5); raise analyze.AnalysisError("no claude")
        self.s._reason = bad; self.s.refresh("a")
        self.assertEqual([r["reasonState"] for r in self.s.state("a")["report"]["rows"]], ["analyzing"] * 2)
        gate.set(); self.s.wait_idle(); self.assertEqual(self.s.state("a")["report"]["rows"][0]["reasonState"], "failed")
        self.s._reason = good; self.s.refresh("a"); self.s.wait_idle(); self.assertEqual(self.s.state("a")["report"]["rows"][0]["reason"]["why"], "y")
    def test_switching_version_answers_at_once(self):
        self.s.refresh("a", "latest"); gate = threading.Event(); inner = self.s._build
        self.s._build = lambda app, choice: gate.wait(5) and inner(app, choice)
        self.s.start("a", "168.0 (168)"); st = self.s.state("a")
        self.assertEqual((st["choice"], st["busy"], st["report"]), ("168.0 (168)", True, None)); self.assertTrue(st["versions"] is not None)
        self.s.start("a", "latest"); st = self.s.state("a"); self.assertTrue(st["busy"]); self.assertIsNotNone(st["report"])
        gate.set(); self.assertTrue(self.s.wait_idle()); self.s.start("a", "168.0 (168)"); self.assertTrue(self.s.wait_idle())
        st = self.s.state("a"); self.assertFalse(st["busy"]); self.assertIsNotNone(st["report"])
    def test_late_background_load_keeps_the_newer_choice(self):
        jobs = []; self.s._submit = lambda pool, job, *args: jobs.append((job, args))
        self.s.start("a", "168.0 (168)"); self.s.start("a", "latest")
        for job, args in list(jobs): job(*args)
        self.assertEqual(self.s.state("a")["choice"], "latest"); self.assertFalse(self.s.state("a")["busy"])
    def test_dashboard_lists_every_app(self):
        store.save("apps", [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}]); self.s.refresh("a")
        a, b = self.s.overview(); self.assertEqual((a["id"], b["id"], b["report"], b["busy"]), ("a", "b", None, False))
        rows = self.s.state("a")["report"]["rows"]; self.assertEqual(sum(a["report"]["levels"].values()), len(rows))
        self.assertEqual(a["report"]["totals"], self.s.state("a")["report"]["totals"]); self.assertNotIn("rows", a["report"]); self.assertEqual(a["versions"], self.s.state("a")["versions"])
        self.broken = {"b": "offline"}; self.s.refresh("b"); self.assertEqual(self.s.overview()[1]["error"]["kind"], "offline")
    def test_events_are_sent_only_when_asked(self):
        self.s.refresh("a"); store.update("reports", {}, lambda r: r["a"]["latest"]["rows"][0].update(events=[{"trace": "T"}]))
        self.assertNotIn("events", self.s.state("a")["report"]["rows"][0])
        issue = self.s.state("a")["report"]["rows"][0]["id"]
        self.assertEqual(self.s.events("a", issue), [{"trace": "T"}]); self.assertEqual(self.s.events("a", "nope"), [])
    def test_explain_again_keeps_old_reason_on_failure(self):
        self.s.refresh("a"); self.s.wait_idle(); good = self.s._reason
        def bad(*a): raise analyze.AnalysisError("limit")
        self.s._reason = bad; self.s.explain("a", "i1", again=True); self.s.wait_idle()
        r = self.s.state("a")["report"]["rows"][0]; self.assertEqual((r["reason"]["why"], r["reasonProblem"], r["reasonState"]), ("y", "limit", "ready"))
        self.s._reason = good; n = len(self.analyzed); self.s.explain("a", "i1", again=True); self.s.wait_idle()
        self.assertEqual(len(self.analyzed), n + 1); self.assertIsNone(self.s.state("a")["report"]["rows"][0]["reasonProblem"])
    def test_replaced_report_never_leaves_analyzing(self):
        gate = threading.Event(); code = self.s._update_code
        self.s._update_code = lambda app: gate.wait(5) and code(app)
        self.ids = ["x"] + ["i%d" % i for i in range(20)]; self.s.refresh("a")
        self.ids = ["i%d" % i for i in range(20)] + ["x"]; self.s.refresh("a"); gate.set(); self.s.wait_idle()
        self.assertNotIn("analyzing", [r["reasonState"] for r in self.s.state("a")["report"]["rows"]])
    def test_latest_error_is_separate_from_chosen_version(self):
        self.broken = {"a": "offline"}; self.s.refresh("a"); self.broken = {}; self.s.refresh("a", "all")
        st = self.s.state("a"); self.assertIsNone(st["error"]); self.assertEqual(st["latestError"]["kind"], "offline")
    def test_page_that_did_not_open_is_tried_again(self):
        self.six(); self.s._open = lambda: False; self.s.tick(); self.s._open = lambda: self.opened.append(1); self.s.tick(); self.assertEqual(len(self.opened), 1)
    def test_slow_fetch_is_not_a_success(self):
        gate, started = threading.Event(), threading.Event(); inner = self.s._build
        def slow(app, choice): started.set(); gate.wait(5); return inner(app, choice)
        self.s._build = slow; t = threading.Thread(target=self.s.refresh, args=("a",)); t.start(); started.wait(5)
        with mock.patch("crashwatch.service.JOIN_SECONDS", 0.05): self.assertIsNotNone(self.s.refresh("a"))
        gate.set(); t.join(5)
    def test_only_top_rows_are_automatic(self):
        self.ids = ["i%d" % i for i in range(20)]; self.s.refresh("a"); self.s.wait_idle()
        self.assertEqual(len(self.analyzed), 15); self.assertEqual(self.s.state("a")["report"]["rows"][19]["reasonState"], "none")
        self.s.explain("a", "i19"); self.s.wait_idle(); self.assertIn(("a", "i19"), self.analyzed)
    def with_solver(self):
        """The real Solver with a yok that has no runs, and nothing fetched from Firebase."""
        self.yok = mock.Mock(); self.yok.ready.return_value = ""; self.yok.runs.return_value = []; self.yok.start.return_value = {"id": "r-1", "url": "http://u"}
        self.s = service.Service(self.now, lambda: True, lambda app, choice, period="7d": self.fresh(choice), lambda *a: None, lambda app: {"path": "/x", "commit": "c", "version": {}},
                                 short=self.short, solver=lambda clock, submit: solve.Solver(clock, yok=self.yok, fetch=lambda *a: {}, submit=submit))
        self.addCleanup(self.s.stop); self.addCleanup(lambda: self.assertTrue(self.s.wait_idle())); return self.s
    def short(self, app, choice, period):
        r = self.fresh(choice); r.update(version="168.0 (168)", rows=r["rows"][:1]); r["totals"][0]["key"] = period; r["rows"][0]["origin"] = "mod"; return r
    def test_solve_list_matches_the_row(self):
        store.save("apps", [{"id": "a", "name": "A", "folder": "/a"}]); s = self.with_solver(); s.refresh("a"); s.copied({"a": ["i1"]}); self.now.t += d.timedelta(days=1); s.refresh("a")
        out = s.solve_list("a"); line = s.message()["lines"][0]; self.assertEqual([r["id"] for r in out["rows"]], line["ids"]); self.assertEqual((line["count"], line["solve"]), (2, None))
        self.assertEqual([(r["id"], r["new"], r["blocked"]) for r in out["rows"]], [("i1", False, ""), ("i2", True, "")])
        self.assertEqual((out["title"], out["version"], out["period"], out["off"], out["solve"], out["busy"], out["error"]), ("A (And)", "170.0 (170)", "7d", "", None, False, None)); self.assertNotIn("event", out["rows"][0])
        s.message_period("30d"); s.message_version("a", "168.0 (168)"); self.assertTrue(s.wait_idle()); out = s.solve_list("a"); line = s.message()["lines"][0]
        self.assertEqual(([r["id"] for r in out["rows"]], line["ids"], line["count"], out["version"], out["period"]), (["i1"], ["i1"], 1, "168.0 (168)", "30d")); self.assertIn("mod", out["rows"][0]["blocked"])
        self.assertEqual((s.choice("a"), s.period("a")), ("latest", "7d"))
    def test_solve_list_tells_why(self):
        """The reasons are the ones of the crash page, and a list of another period has no full record, so that is fetched."""
        store.save("apps", [{"id": "a", "name": "A", "folder": "/a"}]); s = self.with_solver(); asked, fetched = [], []
        def answer(app, row, info): asked.append((row["id"], row["event"]["eventTime"], row["time"], bool(row.get("again")))); analyze.remember(app["id"], row["id"], row["version"], {"what": "W", "why": "Y", "certainty": "likely"}, again=bool(row.get("again")))
        s._events = lambda app, report, period, ids: fetched.append((report["version"], period, ids)) or {i: [{"eventTime": "2026-12-30T01:00:00Z"}] for i in ids}
        s.message_period("30d"); s.message_version("a", "168.0 (168)"); self.assertTrue(s.wait_idle()); s._reason = answer
        row = s.solve_list("a")["rows"][0]; self.assertEqual((row["reason"], row["reasonState"], row["reasonProblem"]), (None, "none", None))
        s.solve_explain("a", "i1"); self.assertTrue(s.wait_idle()); row = s.solve_list("a")["rows"][0]; self.assertEqual((row["reason"]["what"], row["reasonState"]), ("W", "ready"))
        self.assertEqual((asked, fetched), ([("i1", "2026-12-30T01:00:00Z", "2026-12-30T01:00:00Z", False)], [("168.0 (168)", "30d", ["i1"])]))
        s.solve_explain("a", "i1"); s.solve_explain("a", "unknown"); self.assertTrue(s.wait_idle()); self.assertEqual(len(asked), 1, "it is there already")
        s.solve_explain("a", "i1", again=True); self.assertTrue(s.wait_idle()); self.assertEqual(asked[-1][3], True)
        def offline(*a): raise FirebaseError("offline")
        s._events = offline; s.solve_explain("a", "i1", again=True); self.assertTrue(s.wait_idle()); row = s.solve_list("a")["rows"][0]; self.assertEqual((row["reasonState"], row["reason"]["what"]), ("ready", "W")); self.assertIn("internet", row["reasonProblem"].lower())
        with self.assertRaises(solve.SolveError): s.solve_explain("zzz", "i1")
    def solved(self, **more):
        """A run that ended, as Solver saves it."""
        at = self.now.t.astimezone(d.timezone.utc).isoformat()
        return dict({"name": "crash-fix-x", "app": "A", "runId": "r", "url": "", "issues": ["i1"], "startedAt": at, "endedAt": at, "folder": "/a", "startEnded": True, "before": None,
                     "last": {"state": "approved", "text": "Fixed", "step": "", "url": "", "branch": "crash-fix-x", "folder": "", "results": [{"issue": "i1", "result": "simple", "commit": "c1"}]}}, **more)
    def tracked(self):
        store.save("apps", [{"id": "a", "name": "A", "folder": "/a", "platform": "android", "projectId": "p", "appId": "a"}]); s = self.with_solver(); s.refresh("a"); self.looks = []
        client = mock.Mock(); client.versions.return_value = {"170.0 (170)": 1}; client.releases.return_value = ["171.0 (171)", "170.0 (170)", "171.0.debug (171)"]; client.crashing_versions.return_value = []
        client.summary.side_effect = lambda start, end, version=None, issue=None: {"crashes": 1, "users": 1, "totalUsers": 900}
        s._tracker._client = lambda app: client; s._tracker._history = lambda app, commit, since: self.looks.append((commit, since)) or {"merged": False, "date": "", "versions": [], "fresh": True}; return s
    def test_a_solved_crash_is_followed(self):
        s = self.tracked(); self.assertEqual(s.tracking()["tracking"], []); store.save("solves", {"a": self.solved()})
        store.save("periods", {"a": {"latest|90d": {"rows": [{"id": "i1"}]}}})  # as saved by an older CrashWatch
        entry = s.tracking()["tracking"][0]; self.assertEqual((entry["issue"], entry["state"], entry["title"]), ("i1", "not_found", "i1"), "the saved report tells its title"); self.assertEqual(self.looks, [])
        s.tick(); self.assertTrue(s.wait_idle()); self.assertEqual(self.looks, [], "before six"); self.six(); s.tick(); self.assertTrue(s.wait_idle()); self.assertEqual(len(self.looks), 1); s.tick(); self.assertTrue(s.wait_idle()); self.assertEqual(len(self.looks), 1)
        self.assertNotIn("runs", s.tracking()["tracking"][0]); self.assertEqual(s.message()["lines"][0]["fixes"], 1)
        s.fix_version("a", "i1", "171"); self.assertTrue(s.wait_idle()); out = s.tracking(); self.assertEqual((out["tracking"][0]["state"], out["tracking"][0]["version"]), ("still", "171.0 (171)")); self.assertEqual(out["versions"], {"a": ["171.0 (171)", "170.0 (170)"]}); self.assertEqual((out["tracking"][0]["app"], out["tracking"][0]["branchName"], out["tracking"][0]["noCode"], out["tracking"][0]["off"], out["still"]), ("a", "master", False, "", 1))
        self.assertEqual((s.message()["lines"][0]["still"], s.message()["lines"][0]["fixes"]), (1, 1)); self.assertNotIn("still", s.message()["text"].lower())
    def test_the_crash_page_can_solve(self):
        """Its version and period are not the ones of the message, so the crash is taken from its own report."""
        s = self.tracked(); self.now.t += d.timedelta(minutes=1); s.message_version("a", "168.0 (168)"); s.message_period("30d"); self.assertTrue(s.wait_idle())
        with self.assertRaises(solve.SolveError): s.solve("a", ["i2"])
        page = s.page("a"); self.assertEqual((page["solve"], page["off"], page["fixes"], page["still"]), (None, "", [], 0)); self.assertEqual([r["blocked"] for r in page["report"]["rows"]], ["", ""])
        s.solve("a", ["i2"], "page"); self.assertTrue(s.wait_idle()); self.assertEqual(store.load("solves", {})["a"]["from"], "170.0 (170)"); page = s.page("a"); self.assertEqual((page["solve"]["issues"], page["solve"]["state"]), (["i2"], "solving")); self.assertIn("being solved", page["off"])
    def test_message_about_all_versions(self):
        for period in ("7d", "30d"):
            s = self.tracked(); s._build = lambda app, choice: dict(self.fresh(choice), version=None); s._short = lambda app, choice, period: dict(self.short(app, choice, period), version=None)
            s.message_period(period); s.message_version("a", "all"); self.assertTrue(s.wait_idle()); line = s.message()["lines"][0]; self.assertEqual((line["choice"], line["stale"]), ("all", False)); self.assertIn("(all versions) :", line["text"])
            out = s.solve_list("a"); self.assertIsNone(out["version"]); self.assertTrue(out["rows"]); self.assertEqual(s.choice("a"), "latest")
    def still_in(self, version):
        """The crash i1 was solved, and it happens again in this version."""
        s = self.tracked(); store.save("solves", {"a": self.solved()}); s.tracking()
        def put(f): f["a"]["i1"].update(state="still", version="169.0", after={"versions": [version], "crashes": 2, "users": 2, "all": 900, "seen": [[version, 2]]})
        store.update("fixes", {}, put); s._solver.start = mock.Mock(); return s
    def test_solve_again_uses_a_version_where_it_still_happens(self):
        s = self.still_in("170.0 (170)"); s.solve("a", ["i1"], "any"); app, found, period, ids = s._solver.start.call_args[0]
        self.assertEqual((found["version"], period, ids, found["fetchedAt"]), ("170.0 (170)", "7d", ["i1"], store.load("reports", {})["a"]["latest"]["fetchedAt"]))
    def test_solve_again_without_a_report_of_that_version(self):
        """The only saved report is of the version before the fix. Its crashes would tell Claude nothing."""
        s = self.still_in("171.0 (171)"); s.solve("a", ["i1"], "any"); app, found, period, ids = s._solver.start.call_args[0]
        self.assertEqual((found["version"], period, [r["id"] for r in found["rows"]]), ("171.0 (171)", "90d", ["i1"])); self.assertTrue(found["rows"][0]["title"]); self.assertTrue(d.datetime.fromisoformat(found["fetchedAt"]).tzinfo)
    def test_solve_again_needs_a_crash_that_still_happens(self):
        s = self.still_in("171.0 (171)")
        with self.assertRaises(solve.SolveError): s.solve("a", ["i2"], "any")
    def test_solve_uses_what_the_page_shows(self):
        """Another tab can have changed the version since."""
        s = self.tracked(); s._solver.start = mock.Mock();
        store.update("reports", {}, lambda r: r["a"].__setitem__("all", dict(r["a"]["latest"], version=None)))
        s.solve("a", ["i1"], "page", "all", "7d"); self.assertIsNone(s._solver.start.call_args[0][1]["version"]); s.solve("a", ["i1"], "page"); self.assertEqual(s._solver.start.call_args[0][1]["version"], "170.0 (170)")
    def test_the_next_run_does_not_lose_the_last_one(self):
        s = self.tracked(); store.save("solves", {"a": self.solved()}); s.solve("a", ["i2"]); self.assertTrue(s.wait_idle()); self.assertEqual([e["issue"] for e in s.tracking()["tracking"]], ["i1"])
        record = store.load("solves", {})["a"]; self.assertEqual((record["from"], record["rows"]["i2"]["title"]), ("170.0 (170)", "i2"))
    def test_a_run_that_ends_is_followed_at_once(self):
        """yok can bring an older run back in the same moment, and that one takes the only place."""
        s = self.tracked(); s.solve("a", ["i1"]); self.assertTrue(s.wait_idle()); record = store.load("solves", {})["a"]; self.now.t += d.timedelta(minutes=2)
        self.yok.runs.return_value = [{"id": "r-1", "name": record["name"], "status": "completed", "current": "", "cwd": "/a"}, {"id": "r-0", "name": "crash-old-1130-010101", "status": "running", "current": "find-cause", "prompt": "", "cwd": "/a"}]
        with mock.patch.object(solve, "results", lambda folder, name: [{"issue": "i1", "result": "simple", "commit": "c" * 40, "cause": "", "tried": "", "note": "", "logs": []}] if name == record["name"] else []): s._solver._ask()
        self.assertEqual(store.load("solves", {})["a"]["name"], "crash-old-1130-010101"); self.assertEqual([(e["issue"], e["run"], e["title"]) for e in s.tracking()["tracking"]], [("i1", record["name"], "i1")])
    def test_following_never_stops_the_page_or_the_daily_check(self):
        s = self.tracked(); store.save("solves", {"a": self.solved(last="junk"), "b": 5}); self.six()
        with mock.patch("traceback.print_exc"):
            self.assertEqual(s.tracking()["tracking"], []); s._tracker.tick = s._tracker.list = mock.Mock(side_effect=KeyError("x")); s.tick(); self.assertTrue(s.wait_idle()); self.assertEqual(s.tracking()["tracking"], []); s.message()
        self.assertEqual(store.load("days", {})["done"], {"a": self.now.t.date().isoformat()})
    def test_solve_list_without_code_has_no_reasons(self):
        store.save("apps", [{"id": "a", "name": "A", "folder": ""}]); s = self.with_solver(); s.refresh("a"); s.solve_explain("a", "i1"); self.assertTrue(s.wait_idle()); out = s.solve_list("a"); self.assertEqual((out["noCode"], out["rows"][0]["reasonState"]), (True, "none"))
    def test_solve_list_with_gaps(self):
        """No report yet, one saved before its rows had a place and a title, and an app that is gone."""
        store.save("apps", [{"id": "a", "name": "A"}]); s = self.with_solver(); self.yok.ready.return_value = "Add this app's code folder in Setup."
        out = s.solve_list("a"); self.assertEqual((out["rows"], out["version"], out["off"]), ([], None, "Add this app's code folder in Setup.")); self.assertEqual(s.message()["lines"][0]["count"], 0)
        store.save("reports", {"a": {"latest": {"version": "v", "totals": [], "fetchedAt": "x", "rows": [{"id": "i1", "kind": "own", "users": 2}]}}})
        row = s.solve_list("a")["rows"][0]; self.assertEqual((row["place"], row["title"], row["users"], row["crashes"], row["blocked"]), ("Unknown place", "", 2, 0, "")); self.assertEqual(s.message()["lines"][0]["count"], 1)
        for call in (lambda: s.solve_list("zzz"), lambda: s.solve("zzz", ["i1"])):
            with self.assertRaises(solve.SolveError): call()
    def test_broken_solver_stops_nothing_else(self):
        """The daily check and the Dashboard go on, and the log says what happened."""
        broken = mock.Mock(); broken.tick.side_effect = broken.state.side_effect = KeyError("last"); broken.off.return_value = "x"
        self.s = service.Service(self.now, lambda: self.opened.append(1), lambda app, choice, period="7d": self.fresh(choice), lambda *a: None, lambda app: {"path": "/x", "version": {}}, solver=lambda clock, submit: broken); self.addCleanup(self.s.stop)
        store.save("apps", [{"id": "a", "name": "A", "folder": "/a"}]); self.now.t = self.now.t.replace(hour=7)
        with mock.patch("traceback.print_exc") as printed:
            self.s.tick(); self.assertTrue(self.s.wait_idle()); self.assertEqual((self.opened, store.load("days", {})["done"]), ([1], {"a": "2026-12-30"})); self.assertEqual(printed.call_count, 1)
            self.assertEqual((self.s.message()["lines"][0]["solve"], self.s.solve_list("a")["solve"]), (None, None)); self.assertEqual(printed.call_count, 3)
    def test_damaged_solves_file(self):
        store.save("apps", [{"id": "a", "name": "A", "folder": "/a"}]); s = self.with_solver(); self.now.t = self.now.t.replace(hour=7)
        for bad in ([], {"a": {"name": "x"}}):
            store.save("solves", bad); store.save("days", {"opened": "", "done": {}})
            with mock.patch("sys.stderr"): s.tick(); self.assertTrue(s.wait_idle()); self.assertEqual(store.load("days", {})["done"], {"a": "2026-12-30"}); self.assertIsNone(s.message()["lines"][0]["solve"])
            self.assertIn("cannot read its list of runs", s.solve_list("a")["off"])
            with self.assertRaises(solve.SolveError): s.solve("a", ["i1"])
        self.assertEqual(self.yok.start.call_count, 0)
    def test_solve_and_stop(self):
        store.save("apps", [{"id": "a", "name": "A", "folder": "/a"}, {"id": "b", "name": "B", "folder": "/b"}]); s = self.with_solver(); s.refresh("a"); s.refresh("b")
        self.assertEqual(s.solve("a", ["i1"])["state"], "solving"); self.assertTrue(s.wait_idle()); self.assertEqual(self.yok.start.call_count, 1); self.assertEqual(s.message()["lines"][0]["solve"]["state"], "solving")
        self.assertIn("A is being solved", s.solve_list("b")["off"])
        store.save("apps", [{"id": "b", "name": "B", "folder": "/b"}]); s.message(); s.tick(); self.assertTrue(s.wait_idle())
        with self.assertRaises(solve.SolveError): s.solve("b", ["i1"])
        s.solve_stop("a"); self.yok.stop.assert_called_once_with("r-1"); self.assertEqual(s.solve_list("b")["off"], "")
    def test_tick_asks_yok_before_six(self):
        store.save("apps", [{"id": "a", "name": "A", "folder": "/a"}]); s = self.with_solver(); s.refresh("a"); s.solve("a", ["i1"]); self.assertTrue(s.wait_idle())
        self.now.t += d.timedelta(seconds=11); self.assertLess(self.now.t.hour, 6); asked = self.yok.runs.call_count; s.tick(); self.assertTrue(s.wait_idle()); self.assertEqual(self.yok.runs.call_count, asked + 1)
