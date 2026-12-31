import contextlib, http.server, io, json, os, shutil, tempfile, threading, time, unittest
from unittest import mock
from crashwatch import doctor, firebase, server, yok

GOOD = {"gcloud": 'echo me@x.example', "claude": '''echo '{"loggedIn": true, "email": "me@x.example"}' ''', "adb": "", "emulator": "echo 'INFO    | Storing crashdata in: /tmp/x'; echo Pixel_9", "git": "echo refs/heads/master"}
YOK = [{"name": n, "optional": False, "status": "ok", "detail": "", "fix": []} for n in ("git", "tmux", "git-repo")]
ANDROID = {"id": "a", "name": "Demo", "platform": "android", "projectId": "p", "appId": "1:2:android:3", "branch": "master"}

class Page(http.server.BaseHTTPRequestHandler):
    text = b'<meta name="crashwatch-token" content="REAL-TOKEN">'
    def do_GET(self): self.send_response(200); self.end_headers(); self.wfile.write(self.text)
    def log_message(self, *a): pass

class DoctorTest(unittest.TestCase):
    def setUp(self):
        self.home = os.path.realpath(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.home, True)
        self.bin, self.data, self.code = self.home + "/bin", self.home + "/data", self.home + "/code"
        os.mkdir(self.bin); self.web(Page)
        env = {k: v for k, v in os.environ.items() if k not in ("ANDROID_HOME", "ANDROID_SDK_ROOT", "JAVA_HOME")}
        for p in (mock.patch.dict(os.environ, dict(env, HOME=self.home, CRASHWATCH_HOME=self.data), clear=True), mock.patch.object(firebase, "environment", lambda **k: dict(os.environ, PATH=self.bin + ":/bin", **k)),
                  mock.patch.object(yok, "_java", lambda: "/jdk"), mock.patch.object(firebase.Client, "releases", lambda c: self.read(c))):
            p.start(); self.addCleanup(p.stop)
        self.read = lambda client: ["1.0 (1)"]
    def web(self, page):
        web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), page); threading.Thread(target=web.serve_forever, daemon=True).start()
        self.addCleanup(web.server_close); self.addCleanup(web.shutdown); p = mock.patch.object(server, "PORT", web.server_address[1]); p.start(); self.addCleanup(p.stop)
    def tool(self, name, script):
        with open(self.bin + "/" + name, "w") as f: f.write("#!/bin/sh\n" + script + "\n")
        os.chmod(self.bin + "/" + name, 0o700)
    def yok(self, results=YOK, code=0): self.tool("yok", "cat <<'X'\n%s\nX\nexit %d" % (json.dumps({"results": results}), code))
    def save(self, name, value):
        os.makedirs(self.data, exist_ok=True)
        with open("%s/%s.json" % (self.data, name), "w") as f: f.write(value if isinstance(value, str) else json.dumps(value))
    def files(self):
        out = {}
        for n in os.listdir(self.data):
            with open(self.data + "/" + n) as f: out[n] = f.read()
        return out
    def good(self, *apps):
        for name, script in GOOD.items(): self.tool(name, script)
        self.yok(); self.save("setup", {"quotaProject": "demo-project"}); os.makedirs(self.code, exist_ok=True); open(self.code + "/orchestrate.config.yaml", "w").close()
        self.save("apps", list(apps) or [dict(ANDROID, folder=self.code)]); os.makedirs(self.home + "/Library/LaunchAgents", exist_ok=True); open(self.home + "/Library/LaunchAgents/com.crashwatch.app.plist", "w").close()
    def go(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out): code = doctor.main()
        self.text = out.getvalue(); return code, self.text.strip().splitlines()[-1]
    def problems(self): return [i for i in doctor.checks() if i.state != "ok"]

    def test_all_good(self):
        self.good(); self.assertEqual(self.go(), (0, "The daily report is ready. Solve is ready."), self.text); self.assertNotIn("Fix:", self.text)
        for part in ("Daily report", "Solve (optional)", "Demo (Android)"): self.assertIn("\n" + part + "\n", "\n" + self.text)
    def test_fresh_mac(self):
        self.assertEqual(self.go(), (1, "The daily report needs 5 fixes. Solve needs 1 fix."), self.text)
        for fix in ("click Set up everything", "claude.com/claude-code", "yok", "/ and click Add an app"): self.assertRegex(self.text, "Fix: .*" + fix)
        self.assertFalse(os.path.exists(self.data))
    def test_solve_problems_do_not_fail(self):
        self.good(); os.remove(self.bin + "/yok"); self.assertEqual(self.go(), (0, "The daily report is ready. Solve needs 1 fix."), self.text); self.assertIn("⚠️", self.text); self.assertNotIn("❌", self.text)
    def test_broken_tools_leave_the_other_checks(self):
        for name in ("gcloud", "claude", "emulator", "yok"):
            for script in ("exit 3", "echo '[not json'"):
                self.good(); self.tool(name, script)
                with self.subTest(name=name, script=script):
                    self.go(); self.assertNotIn("Traceback", self.text); self.assertIn("CrashWatch is running", self.text); self.assertIn("Demo", self.text)
        self.good(); self.tool("yok", "exit 3"); self.assertEqual(self.go()[1], "The daily report is ready. Solve could not be fully checked.")
    def test_a_stuck_tool_does_not_stop_the_doctor(self):
        self.good()
        for name in ("claude", "yok", "emulator"): self.tool(name, "exec sleep 20")
        with mock.patch.object(doctor, "LIMIT", 1): start = time.monotonic(); code, last = self.go()
        self.assertLess(time.monotonic() - start, 8); self.assertEqual((code, last), (1, "The daily report could not be fully checked. Solve could not be fully checked.")); self.assertIn("Crashlytics can be read", self.text)
    def test_a_check_that_fails_is_told(self):
        self.good(); self.read = lambda c: 1 / 0; code, last = self.go(); self.assertEqual((code, last), (1, "The daily report could not be fully checked. Solve is ready.")); self.assertNotIn("division", self.text)
    def test_damaged_files_are_left_alone(self):
        for name, value in (("apps", "{oops"), ("apps", {"a": 1}), ("setup", "{oops"), ("setup", [])):
            self.good(); self.save(name, value); before = self.files()
            with self.subTest(name=name, value=value): self.assertEqual(self.go()[0], 1); self.assertIn("damaged", self.text); self.assertEqual(self.files(), before)
    def test_nothing_private(self):
        self.good(); self.yok([{"name": "tmux", "optional": False, "status": "fail", "detail": "me@x.example ya29.SECRET at %s/x" % self.home, "fix": ["see %s/y for me@x.example" % self.home]}], 1)
        self.go(); self.assertIn("tmux", self.text)
        for secret in ("me@x", "ya29", self.home, "REAL-TOKEN", "demo-project"): self.assertNotIn(secret, self.text)
    def test_not_running(self):
        self.good(); os.remove(self.home + "/Library/LaunchAgents/com.crashwatch.app.plist")
        with mock.patch.object(server, "PORT", 1): bad = self.problems()
        self.assertEqual([(i.state, i.text) for i in bad], [("bad", "CrashWatch is not running."), ("bad", "CrashWatch does not start at login.")]); self.assertIn("crashwatch update", bad[0].fix)
        self.good(); self.web(type("Other", (Page,), {"text": b"hello"})); self.assertIn("Another program", self.problems()[0].text)
    def test_signed_out(self):
        self.good(); self.tool("gcloud", "exit 0"); self.tool("claude", """echo '{"loggedIn": false}'; exit 1"""); self.read = lambda c: self.fail("no use without a sign-in")
        self.assertEqual([i.fix for i in self.problems() if i.state == "bad"], ["open %s and click Set up everything in Setup" % doctor._url(), "claude auth login"])
    def test_crashlytics_answers(self):
        for kind, word in (("signin", "Set up everything"), ("access", "account"), ("api_off", "Turn on the API"), ("offline", "internet"), ("other", "again")):
            self.good()
            def read(c, kind=kind): raise firebase.FirebaseError(kind)
            self.read = read; bad = self.problems(); self.assertEqual([(i.part, i.state) for i in bad], [("Demo (Android)", "bad")], kind); self.assertIn(word, bad[0].fix)
    def test_code_folder(self):
        self.good(dict(ANDROID, name="Phone", platform="ios", folder="")); self.assertEqual(self.go()[0], 0, self.text); self.assertIn("No code folder", self.text)
        self.good(dict(ANDROID, folder=self.home + "/gone")); bad = self.problems(); self.assertEqual([i.state for i in bad], ["bad"]); self.assertIn("folder", bad[0].text)
        self.good(dict(ANDROID, folder=self.code, branch="release")); bad = self.problems(); self.assertEqual([i.state for i in bad], ["bad"]); self.assertIn("release", bad[0].text)
        self.good(); os.remove(self.code + "/orchestrate.config.yaml"); bad = self.problems(); self.assertEqual([(i.part, i.state, i.fix) for i in bad], [("Demo (Android)", "warn", "run yok init in the project folder")])
    def test_android_tools_only_for_android_code(self):
        self.good(); os.remove(self.bin + "/adb"); self.tool("emulator", "true")
        with mock.patch.object(yok, "_java", lambda: ""): self.assertEqual([i.state for i in self.problems()], ["warn"] * 3)
        self.save("apps", [dict(ANDROID, platform="ios", folder=self.code)]); self.assertEqual(self.problems(), [])
    def test_yok_results(self):
        r = lambda name, fix, **k: dict({"name": name, "optional": False, "status": "fail", "detail": "not found", "fix": fix}, **k); found = [r("jq", ["apt install jq", "brew install jq"]), r("samskara", ["x"], optional=True), r("claude", ["x"]), r("git-repo", ["git init"])]
        self.good(); self.yok(found, 1); self.assertEqual([(i.part, i.state, i.fix) for i in self.problems()], [("Solve (optional)", "warn", "brew install jq"), ("Demo (Android)", "warn", "git init")])
        self.save("apps", [dict(ANDROID, folder="")]); self.assertEqual([i.fix for i in self.problems()], ["brew install jq"])
    def test_yok_without_its_plugin(self):
        self.good(); self.tool("yok", "echo 'the yok plugin 0.0.20 is not installed; run: yok plugin install --agent claude' >&2; exit 1")
        self.assertEqual([(i.state, i.fix) for i in self.problems()], [("warn", "yok plugin install --agent claude")])
    def test_gcloud_with_an_old_python(self):
        self.good(); self.tool("gcloud", "echo 'ERROR: gcloud failed to load. You are running gcloud with Python 3.9' >&2; exit 1"); bad = self.problems()[0]; self.assertEqual(bad.state, "bad"); self.assertIn("Python 3.10", bad.text); self.assertIn("Set up everything", bad.fix)
    def test_one_bad_app_leaves_the_others(self):
        self.good(dict(ANDROID, folder=self.code), {"name": "Old"}, dict(ANDROID, id="b", name="Odd", folder=5)); code, last = self.go(); self.assertEqual(code, 1); self.assertIn("Demo (Android)\n  ✅ Crashlytics can be read.", self.text)
        for name in ("Old", "Odd"): self.assertRegex(self.text, name + r" \(Android\)\n  ❌ .*\n     Fix: open Setup")
    def test_a_file_that_cannot_be_read(self):
        self.good(); os.chmod(self.data + "/apps.json", 0); self.addCleanup(os.chmod, self.data + "/apps.json", 0o600); self.assertEqual(self.go()[0], 1); self.assertIn("apps.json", self.text)
    def test_other_programs_on_the_port(self):
        self.good()
        def do_GET(s): s.send_response(404); s.end_headers()
        self.web(type("Gone", (Page,), {"do_GET": do_GET})); self.assertIn("Another program", self.problems()[0].text)
        def raw(s): s.wfile.write(b"\x00\x01hello\n")
        self.web(type("Raw", (Page,), {"do_GET": raw})); self.assertIn("Another program", self.problems()[0].text); self.assertIn("It starts at login", self.go() and self.text)
    def test_a_folder_without_git(self):
        self.good(); self.tool("git", "exit 128"); bad = self.problems(); self.assertEqual([i.state for i in bad], ["bad"]); self.assertIn("git", bad[0].text)
    def test_an_app_that_firebase_does_not_know(self):
        self.good()
        def read(c): raise firebase.FirebaseError("other", "(HTTP 404)")
        self.read = read; self.assertIn("App ID", self.problems()[0].fix)
    def test_expired_google_sign_in(self):
        for err, state, word in (("Reauthentication required", "bad", "expired"), ("Connection refused", "unknown", "internet")):
            self.good(); self.tool("gcloud", """case "$2" in print-access-token) echo '%s' >&2; exit 1;; esac; echo me@x.example""" % err); i = self.problems()[0]; self.assertEqual(i.state, state); self.assertIn(word, i.text)
