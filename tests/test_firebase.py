import datetime as d, io, json, os, subprocess, unittest, unittest.mock, urllib.error
from crashwatch import firebase
FX = os.path.join(os.path.dirname(__file__), "fixtures")
def fx(n): return json.load(open(os.path.join(FX, n + ".json")))
A, B = d.datetime(2026, 12, 23, tzinfo=d.timezone.utc), d.datetime(2026, 12, 30, tzinfo=d.timezone.utc)

class ClientTest(unittest.TestCase):
    def client(self, reply, token=lambda: "SECRET"):
        self.reqs = []
        def opener(req, timeout=None):
            self.reqs.append(req)
            if isinstance(reply, Exception): raise reply
            return io.BytesIO(json.dumps(reply).encode())
        return firebase.Client("proj", "app", "quota", token=token, opener=opener)
    def err(self, code, body): return urllib.error.HTTPError("u", code, "m", {}, io.BytesIO(json.dumps(body).encode()))
    def kind(self, reply, **k):
        with self.assertRaises(firebase.FirebaseError) as c: self.client(reply, **k).releases()
        self.assertNotIn("SECRET", str(c.exception)); return c.exception.kind

    def test_details_of_older_crashes_need_the_dates(self):
        c = self.client({}); asked = []; c._get = lambda path, q: asked.append((path, dict(q))) or {}; c.events("I", "1.0", A, B)
        self.assertEqual(asked[0][0], "events"); q = asked[0][1]; self.assertEqual((q["filter.issue.id"], q["filter.version.displayNames"]), ("I", "1.0")); self.assertTrue(q["filter.interval.startTime"] and q["filter.interval.endTime"])
    def test_most_used_version(self):
        g = lambda *v: {"groups": [{"version": {"displayName": n}, "metrics": [{"totalUsersCount": str(u)}]} for n, u in v]}
        self.assertEqual(self.client(g(("2.70 (1)", 11), ("2.67 (2)", 917), ("2.66.debug (3)", 5000))).busiest(), "2.67 (2)"); self.assertEqual(self.client({}).busiest(), "")
    def test_users_are_counted_per_phone_model(self):
        def g(*pairs): return {"groups": [{"device": {}, "metrics": [{"eventsCount": str(c), "impactedUsersCount": str(u)}]} for c, u in pairs]}
        ask = lambda reply, crashes, users: self.client(reply).console_users(A, B, None, {"crashes": crashes, "users": users})
        self.assertEqual(ask(g((5, 2), (3, 1)), 8, 2), 3)            # every crash is covered
        self.assertEqual(ask(g((5, 2), (1, 1)), 10, 4), 7)           # 4 models beyond the list, with one crash each
        self.assertEqual(ask(g((5, 2), (3, 1)), 20, 9), 9)           # the rest is unknown: keep Firebase's own estimate
        self.assertEqual(ask({}, 0, 0), 0); self.assertEqual(ask({}, 4, 2), 2)
        self.assertEqual(ask(self.err(400, {}), 4, 2), 2)
    def test_crashing_versions(self):
        g = lambda n, c: {"version": {"displayName": n}, "metrics": [{"eventsCount": c}]}
        self.assertEqual(self.client({"groups": [g("183.0 (183)", "1"), g("184.0 (184)", "0"), g("180.0 (180)", "2"), {}]}).crashing_versions(A, B), ["183.0 (183)", "180.0 (180)"])
    def test_real_samples(self):
        self.assertEqual(self.client(fx("releases")).releases()[0], "170.0 (170)")
        i = self.client(fx("issues")).issues(A, B, "170.0 (170)")
        self.assertEqual(len(i), 6)
        self.assertEqual((i[0]["users"], i[0]["crashes"], i[0]["signals"]), (3, 3, ["EARLY"]))
        self.assertIn("filter.version.displayNames=170.0+%28170%29", self.reqs[0].full_url)
        self.assertIn("filter.issue.errorTypes=FATAL", self.reqs[0].full_url)
        s = self.client(fx("summary")).summary(A, B)
        self.assertEqual((s["crashes"], s["users"]), (8, 8)); self.assertAlmostEqual(s["crashFreeUsers"], 99.8, 2)
    def test_event_uses_list_and_quota_header(self):
        e = self.client(fx("events")[3]).events("ISS")[0]
        self.assertEqual(e["blameFrame"]["line"], "1211")
        u = self.reqs[0].full_url
        self.assertIn("/events?", u); self.assertIn("filter.issue.id=ISS", u); self.assertIn("pageSize=1", u); self.assertNotIn("batchGet", u)
        self.assertEqual(self.reqs[0].get_header("X-goog-user-project"), "quota")
    def test_empty(self):
        self.assertEqual(self.client({}).issues(A, B), []); self.assertEqual(self.client({}).events("x"), [])
        self.assertIsNone(self.client({}).summary(A, B)["crashFreeUsers"])
    def test_error_kinds(self):
        off = {"error": {"message": "x SECRET", "details": [{"reason": "SERVICE_DISABLED"}]}}
        self.assertEqual(self.kind(self.err(403, off)), "api_off")
        self.assertEqual(self.kind(self.err(403, {"error": {"message": "no"}})), "access")
        self.assertEqual(self.kind(self.err(401, {})), "signin")
        self.assertEqual(self.kind(self.err(500, {})), "other")
        self.assertEqual(self.kind(urllib.error.URLError("down")), "offline")
        self.assertEqual(self.kind(TimeoutError()), "offline")
        def bad(): raise firebase.FirebaseError("signin", "x")
        self.assertEqual(self.kind({}, token=bad), "signin")

class ToolTest(unittest.TestCase):
    def test_background_path_finds_homebrew_first(self):
        with unittest.mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):
            parts = firebase.environment()["PATH"].split(":")
        self.assertLess(parts.index("/opt/homebrew/bin"), parts.index("/usr/bin"))
    def token_error(self, stderr):
        done = subprocess.CompletedProcess([], 1, "", stderr)
        with unittest.mock.patch("crashwatch.firebase.tool", return_value="/g"), unittest.mock.patch("crashwatch.firebase.subprocess.run", return_value=done) as run:
            with self.assertRaises(firebase.FirebaseError) as c: firebase.gcloud_token()
        self.assertIn("/opt/homebrew/bin", run.call_args[1]["env"]["PATH"]); return c.exception
    def test_broken_gcloud_is_not_called_signed_out(self):
        e = self.token_error("ERROR: gcloud failed to load. You are running gcloud with Python 3.9")
        self.assertEqual(e.kind, "other"); self.assertIn("Google Cloud CLI could not start", str(e))
        self.assertEqual(self.token_error("Reauthentication required").kind, "signin")
    def test_warning_with_a_token_is_fine(self):
        done = subprocess.CompletedProcess([], 0, "TOK\n", "WARNING: set CLOUDSDK_PYTHON")
        with unittest.mock.patch("crashwatch.firebase.tool", return_value="/g"), unittest.mock.patch("crashwatch.firebase.subprocess.run", return_value=done):
            self.assertEqual(firebase.gcloud_token(), "TOK")
    def test_one_token_per_client(self):
        n = []
        c = firebase.Client("p", "a", "q", token=lambda: n.append(1) or "T", opener=lambda r, timeout: io.BytesIO(b"{}"))
        c.releases(); c.releases(); self.assertEqual(len(n), 1)
    def test_one_crash_in_some_versions(self):
        c, asked = firebase.Client("p", "1:2:android:3", "q"), []; now = B
        def get(path, query): asked.append((path, query)); return {"groups": [{"version": {"displayName": "2.0 (2)"}, "metrics": [{"eventsCount": "3", "impactedUsersCount": "2", "totalUsersCount": "9"}]}, {"version": {"displayName": "1.0 (1)"}, "metrics": [{"eventsCount": "0"}]}]}
        c._get = get; self.assertEqual({k: c.summary(now, now, ["2.0 (2)", "3.0 (3)"], "i1")[k] for k in ("crashes", "users", "totalUsers")}, {"crashes": 3, "users": 2, "totalUsers": 9})
        self.assertEqual([x for x in asked[0][1] if "issue.id" in x[0] or "displayNames" in x[0]], [("filter.version.displayNames", "2.0 (2)"), ("filter.version.displayNames", "3.0 (3)"), ("filter.issue.id", "i1")])
        self.assertEqual(c.versions(now, now, "i1"), {"2.0 (2)": 3}); self.assertEqual(asked[-1][0], "reports/topVersions"); self.assertIn(("filter.issue.id", "i1"), asked[-1][1])

