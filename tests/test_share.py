import base64, http.client, json, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from crashwatch import report, share, solve
class Inner(BaseHTTPRequestHandler):
    seen, reply = [], None
    def log_message(s, *a): pass
    def answer(s):
        n = int(s.headers.get("Content-Length") or 0); s.rfile.read(n); Inner.seen.append((s.command, s.path, s.headers.get("X-CrashWatch-Token"), s.headers.get("Host")))
        body, kind = {"/": (b'<meta name="crashwatch-token" content="REAL-TOKEN">', "text/html"), "/style.css": (b"a{}", "text/css")}.get(s.path.split("?")[0], (json.dumps(Inner.reply or {"apps": [{"id": "a", "folder": "/Volumes/secret"}], "state": {}}).encode(), "application/json"))
        s.send_response(200); s.send_header("Content-Type", kind); s.send_header("Content-Security-Policy", "default-src 'self'"); s.send_header("Content-Length", str(len(body))); s.end_headers(); s.wfile.write(body)
    do_GET = do_POST = answer
class ShareTest(unittest.TestCase):
    def setUp(self):
        Inner.seen, Inner.reply = [], None; inner = ThreadingHTTPServer(("127.0.0.1", 0), Inner); self.port = inner.server_address[1]; self.s = share.make("pass-word", port=0, inner=self.port)
        for x in (inner, self.s): threading.Thread(target=x.serve_forever, daemon=True).start(); self.addCleanup(x.server_close); self.addCleanup(x.shutdown)
    def ask(self, method, path, password="pass-word", body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.s.server_address[1], timeout=5); head = {"Host": "x.trycloudflare.com", "X-CrashWatch-Token": "guess"}
        if password is not None: head["Authorization"] = "Basic " + base64.b64encode(("demo:" + password).encode()).decode()
        c.request(method, path, body, head); r = c.getresponse(); d = r.read(); c.close(); return r.status, d, r
    def test_password(self):
        for p in (None, "", "wrong"):
            s, _, r = self.ask("GET", "/", p); self.assertEqual(s, 401); self.assertIn("Basic", r.getheader("WWW-Authenticate"))
        self.assertEqual(self.ask("GET", "/api/overview", None)[0], 401); self.assertEqual(Inner.seen, []); self.assertEqual(self.ask("GET", "/")[0], 200)
    def test_many_wrong_passwords_lock_it(self):
        for _ in range(share.TRIES): self.ask("GET", "/", "wrong")
        self.assertEqual(self.ask("GET", "/")[0], 429)
    def test_view_only(self):
        for p in ("/api/refresh", "/api/apps", "/api/apps/remove", "/api/detect", "/api/choose-folder", "/api/explain", "/api/version", "/api/period", "/api/message/copied", "/api/message/text", "/api/setup/signin", "/api/solve/list", "/api/solve/start", "/api/solve/stop", "/api/crash/../apps", "/"):
            s, d, _ = self.ask("POST", p, body="{}"); self.assertEqual(s, 400, p); self.assertIn("view only", json.loads(d)["error"])
        for p in ("/api/other", "/../x", "/api/state/../setup", "//evil.com/"): self.assertEqual(self.ask("GET", p)[0], 404, p)
        self.assertEqual(Inner.seen, []); self.assertEqual(self.ask("POST", "/api/crash", body="{}")[0], 200); self.assertEqual(self.ask("POST", "/api/crash", body="x" * 9999)[0], 400)
    def test_nothing_private_leaves(self):
        s, d, r = self.ask("GET", "/"); self.assertNotIn(b"REAL-TOKEN", d); self.assertIn("default-src", r.getheader("Content-Security-Policy")); self.assertIn("noindex", r.getheader("X-Robots-Tag"))
        s, d, _ = self.ask("GET", "/api/state?app=a"); self.assertEqual(s, 200); self.assertNotIn(b"/Volumes", d); self.assertEqual(Inner.seen[-1][1:], ("/api/state?app=a", "REAL-TOKEN", "127.0.0.1:%d" % self.port))
        self.assertIn(b"#nav", self.ask("GET", "/style.css")[1])

    def shown(self, reply, path="/api/overview", method="GET"):
        Inner.reply = reply; s, d, _ = self.ask(method, path, body="{}" if method == "POST" else None); self.assertEqual(s, 200); return d, json.loads(d)
    def test_solve_buttons_are_hidden(self):
        self.assertRegex(self.ask("GET", "/style.css")[1], rb"\.c-action[^{}]*\{display:none!important\}")
    def test_a_query_does_not_get_around_the_clean_up(self):
        s, d, _ = self.ask("GET", "/?x=1"); self.assertEqual(s, 200); self.assertNotIn(b"REAL-TOKEN", d)
        self.assertIn(b"#nav", self.ask("GET", "/style.css?x=1")[1])
    def test_a_run_shows_only_its_state(self):
        secret = {"url": "http://yok/SECRET", "folder": "/Users/SECRET/.worktrees/x", "branch": "crash-SECRET", "issues": ["SECRET"], "results": [{"note": "SECRET"}], "step": "SECRET", "new": "SECRET"}
        cases = [("solving", "Making a separate branch", "Making a separate branch"), ("solving", "Starting", "Starting"), ("solving", "Stopping", "Stopping"),
                 ("solving", "Working. yok could not stop the run. /Users/SECRET", "Solving"), ("question", "Needs an answer", "Needs an answer"),
                 ("paused", solve.PAUSED["usage-limit"], "Paused"), ("paused", "The Mac restarted or the session closed. Run: yok resume crash-SECRET", "Paused"),
                 ("ready", "Ready to test. The Mac restarted. Before you approve or send issues, run: yok resume crash-SECRET", "Ready to test"),
                 ("ready", "Ready to test", "Ready to test"), ("approved", "Fixed", "Fixed"), ("approved", "Finished. Open yok's page to see what changed.", "Finished"),
                 ("unchanged", "No code changed", "No code changed"), ("stopped", "Stopped", "Stopped"), ("failed", "yok could not start the run. /Users/SECRET", "Failed"),
                 ("failed", "Working", "Failed")]
        for state, text, expected in cases:
            run = dict(secret, state=state, text=text)
            d, out = self.shown({"apps": [], "message": {"lines": [{"id": "a", "solve": run, "busy": False, "error": None}]}, "deep": [[{"solve": run}]], "solve": None})
            plain = {"state": state, "text": expected}
            self.assertEqual((out["message"]["lines"][0], out["deep"], out["solve"]), ({"id": "a", "solve": plain, "busy": False, "error": None}, [[{"solve": plain}]], None), text)
            self.assertNotIn(b"SECRET", d)
    def test_solved_crashes_are_not_shown(self):
        self.assertEqual(share.clean({"title": "A", "still": 2, "fixes": 3}), {"title": "A", "still": 0, "fixes": 0}); self.assertNotIn("/api/fix/version", share.VIEW); self.assertNotIn("/api/tracking", share.VIEW); self.assertEqual(share.clean({"off": "Delete /Users/me/solves.json"}), {"off": ""})
    def test_nobody_can_be_told_apart(self):
        params = {"userId": "SECRET1", "purchase_order_id": "SECRET2", "device_id": "SECRET3", "phoneNumber": "SECRET4", "fcm_token": "SECRET5", "note": "mail SECRET6@example.com now", "category_id": "7", "SECRET7@example.com": "x"}
        raw = {"eventTime": "2026-12-29T09:31:54Z", "installationUuid": "SECRET8", "user": {"id": "SECRET9"}, "device": {"displayName": "Google (Pixel 6a)", "architecture": "ARM64"},
               "breadcrumbs": [{"eventTime": "2026-12-29T09:31:50Z", "title": "open_SECRET10@example.com", "params": params}],
               "logs": [{"logTime": "t", "message": "signed in SECRET11@example.com and SECRET12%40example.com"}], "customKeys": {"androidId": "SECRET13", "user": "SECRET14", "email": "SECRET15", "screen": "editor"},
               "exceptions": [{"type": "E", "exceptionMessage": "no SECRET16@example.co.in", "frames": [{"symbol": "a.Foo$1@4f2a.run", "file": "Foo.java", "line": "3"}]}]}
        event = report._event(raw)
        pairs = [{"key": "user_id", "value": "SECRET17"}, {"name": "email", "value": "SECRET18"}, {"key": "screen", "value": "home"}]
        d, out = self.shown({"events": [event, raw], "keys": pairs}, "/api/crash", "POST")
        self.assertNotIn(b"SECRET", d)
        shown = out["events"][0]
        self.assertEqual(shown["steps"][0], {"time": "2026-12-29T09:31:50Z", "name": "[email]", "params": {}})
        self.assertEqual((shown["keys"], shown["logs"][0]["text"], shown["facts"], shown["device"]), ({}, "signed in [email] and [email]", event["facts"], "Google (Pixel 6a)"))
        self.assertIn("Foo$1@4f2a.run(Foo.java:3)", shown["trace"]); self.assertEqual(out["keys"], [])
    def test_the_page_keeps_what_it_needs(self):
        app = {"id": "1:2:android:3", "appId": "1:2:android:3", "projectId": "p", "identity": "a.b", "name": "Logo", "platform": "android", "messageName": "Logo", "ownCode": ["com.ui"], "limits": {"highUsers": 5}}
        row = {"id": "i1", "users": 3, "crashes": 4, "uri": "https://console.firebase.google.com/x", "title": "lib:billing@@9.1.0 - a.B.c", "firstVersion": "1 (1)", "isNew": True, "reason": {"what": "w", "file": "A.java"}}
        value = {"apps": [app], "ready": True, "state": {"id": app["id"], "busy": False, "report": {"rows": [row], "newIds": ["i1"], "totals": [{"key": "7d", "users": 3, "totalUsers": 9, "crashFreeUsers": 99.5}]}},
                 "cards": [{"id": app["id"], "report": {"levels": {"HIGH": 1}, "new": 0}}], "message": {"text": "T", "auto": "T", "lines": [{"id": app["id"], "ids": ["i1"], "solve": None}]}}
        self.assertEqual(self.shown(value, "/api/state?app=1")[1], value)
        self.assertEqual(self.shown(value)[1], value)
    def test_no_step_details_and_no_custom_keys(self):
        typed = {"event_details": "TYPED1 12 May, Hall", "ai_logo_company_name": "TYPED2", "a_name_nobody_knows_yet": "TYPED3"}
        raw = {"eventTime": "2026-12-29T09:31:54Z", "processState": "FOREGROUND", "device": {"displayName": "Pixel", "architecture": "ARM64"}, "customKeys": {"screen": "TYPED4"},
               "breadcrumbs": [{"eventTime": "2026-12-29T09:31:50Z", "title": "search", "params": typed}, {"eventTime": "2026-12-29T09:31:51Z", "title": "open"}],
               "logs": [{"logTime": "t", "message": "a log line"}], "exceptions": [{"type": "E", "exceptionMessage": "boom", "frames": [{"symbol": "a.B.c", "file": "B.java", "line": "3"}]}]}
        event = report._event(raw)
        others = {"params": [{"key": "a", "value": "TYPED5"}], "keys": [{"key": "a", "value": "TYPED6"}], "customKeys": None}
        for path, method in (("/api/crash", "POST"), ("/api/state", "GET"), ("/api/overview", "GET")):
            d, out = self.shown({"events": [event], "raw": [raw], "others": others, "count": 7}, path, method)
            self.assertNotIn(b"TYPED", d, path)
            shown, was = out["events"][0], out["raw"][0]
            self.assertEqual(shown, dict(event, keys={}, steps=[dict(step, params={}) for step in event["steps"]]))
            self.assertEqual([s["name"] for s in shown["steps"]], ["search", "open"])
            self.assertEqual(was, dict(raw, customKeys={}, breadcrumbs=[dict(raw["breadcrumbs"][0], params={}), raw["breadcrumbs"][1]]))
            self.assertEqual((out["others"], out["count"]), ({"params": {}, "keys": [], "customKeys": {}}, 7))
