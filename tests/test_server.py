import base64, datetime, http.client, json, os, tempfile, threading, unittest
from unittest import mock
from crashwatch import report, server, service, share, solve, store, track, yok
from crashwatch.firebase import FirebaseError
class FakeService:
    def __init__(s): s.log, s.fail = [], None
    def app(s, i): return next((a for a in s.apps() if a["id"] == i), None)
    def solve_list(s, i): s.log.append(("list", i)); return {"rows": [], "solve": None}
    def still(s): return 0
    def solve(s, i, ids, source="", *shown):
        if s.fail: raise s.fail
        s.log.append(("solve", i, ids) + ((source,) if source else ()) + shown); return {"state": "solving"}
    def solve_stop(s, i):
        if s.fail: raise s.fail
        s.log.append(("stop", i))
    def apps(s): return store.load("apps", [])
    def page(s, i): return s.state(i)
    def state(s, i): return {"id": i, "report": None}
    def refresh(s, i, c=None): s.log.append((i, c))
    def message(s): return {"text": "T"}
    def message_version(s, i, c): s.log.append(("version", i, c))
    def message_period(s, p): s.log.append(("period", p))
    def edit_message(s, t, b): s.log.append(("edit", t, b))
    def copied(s, x): s.log.append(("copied", x))
    def refresh_message(s): s.log.append(("refresh",))
    def overview(s): return [{"id": a["id"]} for a in s.apps()]
    def start(s, i, c=None, p="7d"): s.log.append((i, c) if p == "7d" else (i, c, p))
    def view_period(s, i, p): s.log.append(("view", i, p))
    def explain(s, i, n, again=False): s.log.append((i, n, again))
APP = {"name": "L", "folder": "/tmp", "branch": "master", "platform": "android", "variant": "V1", "identity": "a.b", "projectId": "p", "appId": "1:2:android:3", "ownCode": ["com.ui"]}
class ServerTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        p = mock.patch.dict(os.environ, {"CRASHWATCH_HOME": t.name}); p.start(); self.addCleanup(p.stop)
        store.save("setup", {"quotaProject": "q-project"})
        self.svc, self.refusal = FakeService(), None
        def check(app, quota):
            if self.refusal: raise FirebaseError(self.refusal)
            return {"release": "170.0 (170)", "users": 5}
        self.s = server.make(self.svc, port=0, check=check); self.port = self.s.server_address[1]
        threading.Thread(target=self.s.serve_forever, daemon=True).start(); self.addCleanup(self.s.server_close); self.addCleanup(self.s.shutdown)
    def ask(self, method, path, body=None, **h):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        head = {"Host": "127.0.0.1:%d" % self.port, "X-CrashWatch-Token": self.s.token}; head.update({k.replace("_", "-"): v for k, v in h.items()})
        c.request(method, path, json.dumps(body) if body is not None else None, {k: v for k, v in head.items() if v is not None})
        r = c.getresponse(); d = r.read(); c.close(); return r.status, d, r
    def test_only_local(self): self.assertEqual(self.s.server_address[0], "127.0.0.1")
    def test_guards(self):
        for h in ({"Host": "evil.com"}, {"Origin": "https://evil.com"}, {"X_CrashWatch_Token": None}, {"X_CrashWatch_Token": "bad"}):
            self.assertEqual(self.ask("POST", "/api/refresh", {"app": "x"}, **h)[0], 403, h)
        self.assertEqual(self.ask("GET", "/api/state", X_CrashWatch_Token=None)[0], 403); self.assertEqual(self.ask("GET", "/", Host="evil.com")[0], 403)
        self.assertEqual(self.svc.log, [])
    def test_page(self):
        s, d, r = self.ask("GET", "/", X_CrashWatch_Token=None); self.assertEqual(s, 200); self.assertIn(self.s.token.encode(), d)
        self.assertIn("default-src 'self'", r.getheader("Content-Security-Policy")); self.assertEqual(r.getheader("X-Frame-Options"), "DENY")
        self.assertEqual(self.ask("GET", "/static/../store.py")[0], 404); self.assertEqual(self.ask("GET", "/favicon.ico")[0], 204)
    def test_actions(self):
        store.save("apps", [dict(APP, id="x")])
        self.assertEqual(self.ask("POST", "/api/version", {"app": "x", "choice": "all"})[0], 200); self.assertEqual(self.svc.log, [("x", "all")])
        self.svc.log.clear(); self.ask("POST", "/api/period", {"app": "x", "period": "30d"}); self.ask("POST", "/api/version", {"app": "x", "choice": "all", "period": "30d"}); self.ask("POST", "/api/refresh", {"app": "x", "wait": False, "period": "30d"}); self.ask("POST", "/api/refresh", {"app": "x", "wait": False, "period": "../x"})
        self.assertEqual(self.svc.log, [("view", "x", "30d"), ("x", "all", "30d"), ("x", None, "30d"), ("x", None)])
        self.assertEqual(json.loads(self.ask("GET", "/api/overview")[1])["cards"], [{"id": "x"}])
        self.assertEqual(self.ask("POST", "/api/refresh", {"app": "missing"})[0], 404); self.assertEqual(self.ask("POST", "/api/refresh", [])[0], 400)
    def test_message(self):
        store.save("apps", [dict(APP, id="x")]); self.assertEqual(json.loads(self.ask("GET", "/api/overview")[1])["message"], {"text": "T"})
        for path, body in (("version", {"app": "x", "choice": "1"}), ("text", {"text": "a", "base": "b"}), ("text", {"text": None}), ("copied", {"shown": {"x": ["i"]}}), ("refresh", {}), ("period", {"period": "90d"})): self.assertEqual(self.ask("POST", "/api/message/" + path, body)[0], 200, path)
        self.assertEqual(self.svc.log, [("version", "x", "1"), ("edit", "a", "b"), ("edit", None, ""), ("copied", {"x": ["i"]}), ("refresh",), ("period", "90d")])
        self.assertEqual(self.ask("POST", "/api/message/version", {"app": "no"})[0], 404); self.assertEqual(self.ask("POST", "/api/message/copied", {"shown": []})[0], 400)
        self.assertEqual(self.ask("POST", "/api/message/copied", {}, X_CrashWatch_Token="bad")[0], 403)
    def test_an_app_can_be_added_without_code(self):
        for platform in ("ios", "android"):
            bare = {"name": "N", "projectId": "p", "appId": "1:2:%s:3" % platform, "messageName": " M ", "note": " n "}
            self.assertEqual(self.ask("POST", "/api/apps", bare)[0], 200); a = store.load("apps", [])[-1]
            self.assertEqual((a["folder"], a["platform"], a["messageName"], a["note"], a["ownCode"], a["identity"]), ("", platform, "M", "n", [], ""))
        for key in ("name", "projectId", "appId"): self.assertEqual(self.ask("POST", "/api/apps", dict(bare, **{key: ""}))[0], 400, key)
        s, x, _ = self.ask("POST", "/api/apps", dict(bare, appId="com.ui.app")); self.assertEqual(s, 400); self.assertIn("App ID", json.loads(x)["error"])
        self.assertEqual(self.ask("POST", "/api/apps", dict(APP, appId="1:2:android:9", identity=""))[0], 400, "with a folder the package is still needed")
    def test_adding_without_code_never_drops_a_folder(self):
        self.ask("POST", "/api/apps", APP); s, x, _ = self.ask("POST", "/api/apps", {"name": "N", "projectId": "p", "appId": APP["appId"]})
        self.assertEqual(s, 400); self.assertIn("already", json.loads(x)["error"]); self.assertEqual(store.load("apps", [])[0]["folder"], "/tmp")
    def test_code_can_be_added_later(self):
        bare = {"name": "N", "projectId": "p", "appId": APP["appId"], "messageName": "M", "note": "n"}; self.ask("POST", "/api/apps", bare)
        self.assertEqual(self.ask("POST", "/api/apps", dict(bare, name="New", original=APP["appId"]))[0], 200, "it can be edited")
        self.assertEqual(self.ask("POST", "/api/apps", dict(APP, name="New", messageName="M", note="n", original=APP["appId"]))[0], 200)
        (a,) = store.load("apps", []); self.assertEqual((a["folder"], a["messageName"], a["note"], a["ownCode"]), ("/tmp", "M", "n", ["com.ui"]))
    def test_save_needs_live_test(self):
        self.refusal = "access"; s, d, _ = self.ask("POST", "/api/apps", APP); self.assertEqual(s, 400); self.assertIn("cannot read", json.loads(d)["error"]); self.assertEqual(store.load("apps", []), [])
        self.refusal = "api_off"; self.assertIn("wait a few minutes", json.loads(self.ask("POST", "/api/apps", APP)[1])["error"])
        self.refusal = None; self.assertEqual(self.ask("POST", "/api/apps", APP)[0], 200); self.ask("POST", "/api/apps", dict(APP, name="New"))
        self.assertEqual([(a["id"], a["name"]) for a in store.load("apps", [])], [("1:2:android:3", "New")])
        self.ask("POST", "/api/apps", dict(APP, appId="1:2:android:9", original="1:2:android:3")); self.assertEqual([a["id"] for a in store.load("apps", [])], ["1:2:android:9"])
        self.assertEqual(self.ask("POST", "/api/apps", dict(APP, name=""))[0], 400)
        self.assertEqual(self.ask("POST", "/api/apps", dict(APP, limits={"highUsers": "x"}))[0], 400)
    def post(self, path, body, **h):
        status, data, _ = self.ask("POST", path, body, **h); return status, json.loads(data)
    def test_solve_routes(self):
        store.save("apps", [dict(APP, id="x")]); listed = {"rows": [], "solve": None}
        self.assertEqual(self.post("/api/solve/list", {"app": "x"}), (200, listed))
        self.assertEqual(self.post("/api/solve/start", {"app": "x", "issues": ["i1", "i2"]}), (200, listed))
        self.svc.solve_explain = lambda i, n, again=False: self.why.append((i, n, again)); self.why = []; self.assertEqual(self.post("/api/solve/explain", {"app": "x", "issue": "i1", "again": True}), (200, listed)); self.assertEqual(self.why, [("x", "i1", True)]); self.svc.log.pop()
        self.assertEqual(self.post("/api/solve/stop", {"app": "x"}), (200, listed))
        self.assertEqual(self.svc.log, [("list", "x"), ("solve", "x", ["i1", "i2"]), ("list", "x"), ("stop", "x"), ("list", "x")])
        for path in ("list", "start"): self.assertEqual(self.post("/api/solve/" + path, {"app": "no", "issues": ["i1"]})[0], 404, path)
    def test_solve_from_the_crash_page_and_tracking(self):
        store.save("apps", [dict(APP, id="x")])
        for source in ("page", "any"): self.svc.log.clear(); self.assertEqual(self.post("/api/solve/start", {"app": "x", "issues": ["i1"], "source": source})[0], 200); self.assertEqual(self.svc.log[0], ("solve", "x", ["i1"], source))
        self.svc.log.clear(); self.post("/api/solve/start", {"app": "x", "issues": ["i1"], "source": ["bad"]}); self.assertEqual(self.svc.log[0], ("solve", "x", ["i1"]))
    def test_the_crash_page_tells_its_version(self):
        store.save("apps", [dict(APP, id="x")]); self.post("/api/solve/start", {"app": "x", "issues": ["i1"], "source": "page", "choice": "all", "period": "30d"}); self.assertEqual(self.svc.log[0], ("solve", "x", ["i1"], "page", "all", "30d"))
        self.svc.log.clear(); self.post("/api/solve/start", {"app": "x", "issues": ["i1"], "source": "page", "choice": "all", "period": "9y"}); self.assertEqual(self.svc.log[0], ("solve", "x", ["i1"], "page"))
    def test_fix_version(self):
        store.save("apps", [dict(APP, id="x")]); self.svc.fix_version = lambda *a: self.svc.log.append(a); self.svc.tracking = lambda: {"tracking": []}; body = {"app": "x", "issue": "i1", "version": "171"}
        self.assertEqual(self.post("/api/fix/version", body), (200, {"tracking": []})); self.assertEqual(self.svc.log, [("x", "i1", "171")])
        self.assertEqual(self.post("/api/fix/version", dict(body, app="no"))[0], 404); self.assertEqual(self.post("/api/fix/version", body, X_CrashWatch_Token="bad")[0], 403)
        def bad(*a): raise track.TrackError("Type a version like 171.0.")
        self.svc.fix_version = bad; self.assertEqual(self.post("/api/fix/version", body), (400, {"error": "Type a version like 171.0."}))
    def test_solve_needs_the_token(self):
        store.save("apps", [dict(APP, id="x")])
        for path in ("list", "start", "stop"):
            for token in (None, "bad"): self.assertEqual(self.post("/api/solve/" + path, {"app": "x", "issues": ["i1"]}, X_CrashWatch_Token=token)[0], 403, path)
        self.assertEqual(self.svc.log, [])
    def test_solve_issues_must_be_texts(self):
        store.save("apps", [dict(APP, id="x")])
        for body in ({}, {"issues": None}, {"issues": "i1"}, {"issues": []}, {"issues": [1]}, {"issues": ["i1", 2]}, {"issues": [["i1"]]}, {"issues": {"i1": 1}}, {"issues": 5}):
            self.assertEqual(self.post("/api/solve/start", dict(body, app="x")), (400, {"error": "Tick at least one crash."}), body)
        self.assertEqual(self.svc.log, [])
    def test_solve_problems_are_told(self):
        store.save("apps", [dict(APP, id="x")])
        for error in (solve.SolveError("Up to 5 crashes at a time."), yok.YokError("yok took too long."), yok.YokUnsure("yok's answer could not be read.")):
            self.svc.fail = error
            for path in ("start", "stop"): self.assertEqual(self.post("/api/solve/" + path, {"app": "x", "issues": ["i1"]}), (400, {"error": str(error)}), path)
    def test_stop_of_a_removed_app(self):
        self.assertEqual(self.post("/api/solve/stop", {"app": "gone"}), (200, {})); self.assertEqual(self.svc.log, [("stop", "gone")])

    def test_typed_text_stays_on_the_own_page(self):
        raw = {"breadcrumbs": [{"eventTime": "t", "title": "search", "params": {"event_details": "TYPED1", "ai_logo_company_name": "TYPED2"}}], "customKeys": {"screen": "TYPED3"}}
        event = report._event(raw); store.save("apps", [dict(APP, id="x")])
        self.svc.events = lambda app_id, issue: [event]
        self.svc.state = lambda app_id: {"id": app_id, "events": [event], "raw": raw}
        self.svc.overview = lambda: [{"id": "x", "events": [event], "raw": raw}]
        link = share.make("pw", port=0, inner=self.port)
        threading.Thread(target=link.serve_forever, daemon=True).start(); self.addCleanup(link.server_close); self.addCleanup(link.shutdown)
        for method, path, body in (("POST", "/api/crash", {"app": "x", "issue": "i"}), ("GET", "/api/state", None), ("GET", "/api/overview", None)):
            status, own, _ = self.ask(method, path, body)
            self.assertEqual((status, [b"TYPED%d" % n in own for n in (1, 2, 3)]), (200, [True] * 3), path)
            c = http.client.HTTPConnection("127.0.0.1", link.server_address[1], timeout=5)
            c.request(method, path, json.dumps(body) if body else None, {"Authorization": "Basic " + base64.b64encode(b"demo:pw").decode()})
            r = c.getresponse(); seen = r.read(); c.close()
            self.assertEqual(r.status, 200, path); self.assertNotIn(b"TYPED", seen, path); self.assertIn(b'"search"', seen, path)


class Yok:
    def __init__(s): s.go, s.stopped, s.broken = threading.Event(), [], ""
    def ready(s, folder): return ""
    def start(s, folder, name, prompt): s.go.wait(10); return {"id": "r-1", "url": "http://yok/r-1"}
    def runs(s): return []
    def stop(s, run_id):
        if s.broken: raise yok.YokError(s.broken)
        s.stopped.append(run_id)


class SolveWithServiceTest(unittest.TestCase):
    """The routes against the real Service and Solver, with a fake yok."""
    setUp, ask, post = ServerTest.setUp, ServerTest.ask, ServerTest.post

    def real(self):
        self.yok = Yok(); now = datetime.datetime.now().astimezone()
        store.save("apps", [dict(APP, id="x")]); store.save("reports", {"x": {"latest": {"version": "1", "fetchedAt": now.isoformat(), "totals": [], "rows": [{"id": "i1", "origin": ""}]}}})
        self.svc = service.Service(lambda: datetime.datetime.now().astimezone(), lambda: True,
                                   solver=lambda clock, submit: solve.Solver(clock, yok=self.yok, fetch=lambda *a: {}, submit=submit))
        self.addCleanup(self.svc.stop); self.addCleanup(self.svc.wait_idle); self.addCleanup(self.yok.go.set)
        self.s.shutdown(); self.s.server_close()
        self.s = server.make(self.svc, port=0); self.port = self.s.server_address[1]
        threading.Thread(target=self.s.serve_forever, daemon=True).start(); self.addCleanup(self.s.server_close); self.addCleanup(self.s.shutdown)

    def test_start_answers_at_once_and_a_removed_app_can_be_stopped(self):
        self.real()
        status, out = self.post("/api/solve/start", {"app": "x", "issues": ["i1"]})
        self.assertEqual((status, out["solve"]["state"], out["rows"][0]["id"]), (200, "solving", "i1"))
        self.yok.go.set(); self.assertTrue(self.svc.wait_idle())
        store.save("apps", [])
        self.yok.broken = "yok could not stop the run. No."
        self.assertEqual(self.post("/api/solve/stop", {"app": "x"}), (400, {"error": "yok could not stop the run. No."}))
        self.yok.broken = ""
        self.assertEqual(self.post("/api/solve/stop", {"app": "x"}), (200, {})); self.assertEqual(self.yok.stopped, ["r-1"])
        self.assertEqual(store.load("solves", {})["x"]["last"]["state"], "stopped")

    def test_without_a_run_or_an_app(self):
        self.real()
        for body in ({"app": "never"}, {}, {"app": None}, {"app": 5}): self.assertEqual(self.post("/api/solve/stop", body), (200, {}), body)
        self.assertEqual(self.post("/api/solve/stop", {"app": "x"})[0], 200)
        self.assertEqual(self.post("/api/solve/start", {"app": "x", "issues": ["nope"]}), (400, {"error": "A ticked crash is no longer in the list. Reload the page."}))
        self.assertEqual(self.yok.stopped, [])
