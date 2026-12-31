import os, tempfile, threading, time, unittest
from unittest import mock
from crashwatch import gcp, quick, store, tools

class Google(gcp.Setup):
    """Stands in for gcloud and the person's browser."""
    def __init__(s): super().__init__(run=None, find=lambda n: "/x"); s.works, s.who, s.names, s.may_create, s.may_enable, s.opened, s.made, s.login, s.stale, s.net, s.stopped, s.bad = True, "me@x.example", [], True, True, 0, 0, None, False, True, 0, ()
    def account(s): return s.who
    def signin(s): s.opened += 1; s._login = mock.Mock(poll=lambda: 0 if s.who and not s.stale else s.login); return {"state": "needed", "message": ""}
    def projects(s): return {"state": "done", "message": "", "projects": [{"id": n, "name": n} for n in s.names]}
    def create(s): s.made += 1; return s.choose("crashwatch-new1") if s.may_create else s._blocked("Google did not allow a new project for this account.")
    def session(s): return "offline" if not s.net else "" if s.who and not s.stale else "needed"
    def cancel(s): s.stopped += 1
    def enable(s): return {"state": "done", "message": ""} if s.may_enable and store.load("setup", {}).get("quotaProject") not in s.bad else s._blocked("Google did not allow it.")

class QuickTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); p = mock.patch.dict(os.environ, {"CRASHWATCH_HOME": t.name}); p.start(); self.addCleanup(p.stop)
        self.g, self.installs = Google(), []
        def install(progress): self.installs.append(1); progress(40); self.g.ok = True
        self.g.ok = True; self.g.works = lambda: self.g.ok; self.q = quick.Quick(self.g, install=install); q = mock.patch.multiple(quick, PAUSE=0.01, SIGNIN_LIMIT=0.5); q.start(); self.addCleanup(q.stop)
    def end(self, **k): self.q.start(**k); return self.wait(lambda s: not s["running"])
    def wait(self, ok):
        for _ in range(500):
            s = self.q.state()
            if ok(s): return s
            time.sleep(0.01)
        self.fail(s)
    def states(self, s): return [x["state"] for x in s["steps"]]
    def test_before_the_click(self): s = self.q.state(); self.assertEqual((s["running"], self.states(s)), (False, ["waiting"] * 4))
    def test_fresh_mac(self):
        self.g.ok, self.g.who = False, ""; self.q.start(); s = self.wait(lambda s: s["steps"][1]["state"] == "working"); self.assertEqual(self.installs, [1]); self.assertIn("browser", s["steps"][1]["text"]); self.g.who = "me@x.example"
        s = self.wait(lambda s: not s["running"]); self.assertEqual(self.states(s), ["done"] * 4); self.assertEqual((self.g.opened, self.g.made, store.load("setup", {})["quotaProject"]), (1, 1, "crashwatch-new1"))
    def test_what_is_there_is_used(self):
        store.save("setup", {"quotaProject": "own-project"}); s = self.end(); self.assertEqual(self.states(s), ["done"] * 4); self.assertEqual((self.installs, self.g.opened, self.g.made, store.load("setup", {})["quotaProject"]), ([], 0, 0, "own-project"))
    def test_own_project_is_used_again(self):
        self.g.names = ["shop-app", "crashwatch-ab12cd34"]; self.end(); self.assertEqual((self.g.made, store.load("setup", {})["quotaProject"]), (0, "crashwatch-ab12cd34"))
    def test_failed_download(self):
        self.g.ok = False; self.q._install = mock.Mock(side_effect=tools.ToolsError("No internet. Try again.")); s = self.end(); self.assertEqual(self.states(s), ["failed"] + ["waiting"] * 3); self.assertEqual(s["steps"][0]["text"], "No internet. Try again.")
        self.g.ok = True; self.assertEqual(self.states(self.end()), ["done"] * 4)
    def test_a_download_that_does_not_run(self):
        self.g.ok = False; self.q._install = lambda p: None; s = self.end(); self.assertEqual(s["steps"][0]["state"], "failed")
    def test_sign_in_not_finished(self):
        self.g.who = ""; s = self.end(); self.assertEqual(self.states(s)[:2], ["done", "failed"]); self.g.login = 1; start = time.monotonic(); self.end(); self.assertLess(time.monotonic() - start, 0.4, "a closed sign-in is seen at once")
    def test_open_the_sign_in_again(self):
        self.g.who = ""; self.q.start(); self.wait(lambda s: s["steps"][1]["state"] == "working"); self.q.start(again=True); self.assertEqual(self.g.opened, 2); self.g.who = "me@x.example"; self.assertEqual(self.states(self.wait(lambda s: not s["running"])), ["done"] * 4)
    def test_project_refused_then_chosen(self):
        self.g.may_create, self.g.names = False, ["shop-app"]; s = self.end(); self.assertEqual(self.states(s), ["done", "done", "choose", "waiting"]); self.assertEqual([p["id"] for p in s["projects"]], ["shop-app"])
        self.assertEqual(self.end(project="--evil")["steps"][2]["state"], "choose"); s = self.end(project="shop-app"); self.assertEqual(self.states(s), ["done"] * 4); self.assertEqual(store.load("setup", {})["quotaProject"], "shop-app")
    def test_api_refused(self):
        self.g.may_enable, self.g.names = False, ["shop-app"]; s = self.end(); self.assertEqual(self.states(s), ["done", "done", "done", "choose"]); self.assertEqual([p["id"] for p in s["projects"]], ["shop-app"]); self.g.may_enable = True; self.assertEqual(self.states(self.end()), ["done"] * 4)
    def test_two_clicks_are_one_run(self):
        gate = threading.Event(); self.g.ok = False; self.q._install = lambda p: (self.installs.append(1), gate.wait(5), setattr(self.g, "ok", True))
        for _ in range(5): self.q.start()
        gate.set(); self.wait(lambda s: not s["running"]); self.assertEqual(self.installs, [1])
    def test_surprise(self):
        self.g.projects = lambda: 1 / 0; s = self.end(); self.assertEqual(s["steps"][2]["state"], "failed"); self.assertNotIn("division", s["steps"][2]["text"])
    def test_expired_sign_in(self):
        self.g.stale = True; self.q.start(); s = self.wait(lambda s: s["steps"][1]["state"] == "working" and s["steps"][1]["text"]); self.assertEqual(self.g.opened, 1); self.g.stale = False; self.assertEqual(self.states(self.wait(lambda s: not s["running"])), ["done"] * 4)
    def test_no_internet_is_no_missing_sign_in(self):
        self.g.net = False; s = self.end(); self.assertEqual((self.states(s)[1], self.g.opened), ("failed", 0)); self.assertIn("internet", s["steps"][1]["text"])
    def test_a_sign_in_that_takes_too_long_is_stopped(self): self.g.who = ""; self.end(); self.assertEqual(self.g.stopped, 1)
    def test_no_project_at_all(self):
        self.g.may_create = False; s = self.end()["steps"][2]; self.assertEqual(s["state"], "choose"); self.assertIn("console.cloud.google.com/projectcreate", " ".join(s["manual"])); self.assertNotIn("Choose a project", s["text"])
        self.g.names = ["shop"]; self.assertEqual(self.end()["steps"][2]["manual"], [])
    def test_a_project_of_a_colleague_is_not_kept(self):
        self.g.names, self.g.bad = ["crashwatch-theirs"], ("crashwatch-theirs",); s = self.end(); self.assertEqual(self.states(s), ["done"] * 4); self.assertEqual((self.g.made, store.load("setup", {})["quotaProject"]), (1, "crashwatch-new1")); self.assertIn("crashwatch-new1", s["steps"][2]["text"])
        store.save("setup", {}); self.g.may_create = False; s = self.end(); self.assertIn("choose", self.states(s)); self.assertFalse(store.load("setup", {}).get("quotaProject"))
