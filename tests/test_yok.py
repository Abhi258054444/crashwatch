import json, os, subprocess, sys, tempfile, time, unittest
from unittest import mock
from crashwatch import firebase, yok

FAKE = """#!%s
import json, os, subprocess, sys, time
here = os.path.dirname(os.path.abspath(__file__))
if sys.argv[1:] == ["--version"]:
    with open(here + "/version") as f: words = f.read()
    if words == "slow": time.sleep(20)
    print(words); sys.exit(0)
with open(here + "/asked", "w") as f: json.dump({"argv": sys.argv[1:], "cwd": os.getcwd(), "stdin": sys.stdin.read(), "env": dict(os.environ)}, f)
with open(here + "/reply") as f: reply = json.load(f)
sys.stdout.buffer.write(reply["out"].encode()); sys.stderr.buffer.write(reply["err"].encode()); sys.stdout.flush()
if reply["child"]:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
    with open(here + "/child", "w") as f: f.write(str(child.pid))
time.sleep(reply["sleep"])
sys.exit(reply["code"])
""" % sys.executable
STARTED = "r-12ab\nyok attach --run-id r-12ab\nview: http://127.0.0.1:5/runs/r-12ab\n"
# What yok run writes to stderr when its doctor blocks a start (blockedText in yok's server/src/render.ts).
BLOCKED = """BLOCKED yok-gitignored orchestrate-config
yok-gitignored: .yok/ is not gitignored
  fix: echo '.yok/' >> .gitignore
  fix: remove any narrower .yok/* exception
orchestrate-config: /x/project has no orchestrate.config.yaml
  fix: keep exactly one v2 config file, orchestrate.config.yaml (version: 2), at the repository root
"""
REFUSED = ("yok could not start the run. yok-gitignored: .yok/ is not gitignored. "
           "Fix: echo '.yok/' >> .gitignore; remove any narrower .yok/* exception. "
           "orchestrate-config: /x/project has no orchestrate.config.yaml. "
           "Fix: keep exactly one v2 config file, orchestrate.config.yaml (version: 2), at the repository root.")


class YokTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.bin, self.folder = os.path.realpath(t.name) + "/bin", os.path.realpath(t.name) + "/app"
        os.mkdir(self.bin); os.mkdir(self.folder)
        self.fake = self.bin + "/yok"
        with open(self.fake, "w") as f: f.write(FAKE)
        os.chmod(self.fake, 0o755)
        # The real environment() puts Homebrew first, where the real yok is. Only the fake may be found.
        self.patch(firebase, "environment", lambda **more: dict(os.environ, PATH=self.bin, **more))
        self.assertEqual(firebase.tool("yok"), self.fake)
        self.version("0.0.20"); self.reply()
        self.patch(os, "environ", dict(os.environ, CRASHWATCH_HOME=os.path.dirname(self.bin) + "/data"))

    def version(self, words):
        with open(self.bin + "/version", "w") as f: f.write(words)
    def patch(self, obj, name, value):
        p = mock.patch.object(obj, name, value); p.start(); self.addCleanup(p.stop)
    def reply(self, out=STARTED, err="", code=0, sleep=0, child=False):
        with open(self.bin + "/reply", "w") as f: json.dump({"out": out, "err": err, "code": code, "sleep": sleep, "child": child}, f)
    def asked(self):
        with open(self.bin + "/asked") as f: return json.load(f)
    def error(self, call, *args):
        with self.assertRaises(yok.YokError) as caught: call(*args)
        return str(caught.exception)
    def start(self): return yok.start(self.folder, "crash-x", "/tmp/crashes.json")

    def test_each_yok_gets_the_form_that_it_reads(self):
        """yok 0.0.25 ended dependsOn, which the versions before it need. yok looks for ./skills in the app's project, so each gets the full path."""
        with open(yok.WORKFLOW) as f: old = f.read()
        copy = os.environ["CRASHWATCH_HOME"] + "/workflow/crash-solve.yaml"; skills = os.path.dirname(yok.WORKFLOW) + "/skills/"
        full = [line.replace("./skills/find-cause", json.dumps(skills + "find-cause")).replace("./skills/crash-report", json.dumps(skills + "crash-report")) for line in old.splitlines()]
        for words, wanted in [(w, full) for w in ("0.0.20", "0.0.24\n")] + [(w, [l for l in full if not l.strip().startswith("dependsOn:")]) for w in ("0.0.25", "0.0.29\n", "0.1.0", "1.0.0", "yok 0.0.30-rc.1", "what?", "")]:
            self.version(words); self.start(); self.assertEqual(self.asked()["argv"][1], copy, words)
            with open(copy) as f: new = f.read()
            self.assertEqual(new.splitlines(), wanted, words); self.assertNotIn("stage: ./", new)
        self.assertEqual("dependsOn:" in new, False)
        with open(copy, "w") as f: f.write("from an older CrashWatch")
        self.version("0.0.29"); self.start()
        with open(copy) as f: self.assertEqual(f.read(), new)
        self.assertEqual(os.listdir(os.path.dirname(copy)), ["crash-solve.yaml"])
    def test_a_check_writes_nothing(self):
        """The doctor only looks."""
        self.version("0.0.29"); self.reply(out='{"results": []}'); yok.check(self.folder); argv = self.asked()["argv"]; self.assertEqual(argv[:3] + [os.path.basename(argv[3])], ["doctor", "--json", "--workflow", "crash-solve.yaml"])
        self.assertNotEqual(argv[3], yok.WORKFLOW); self.assertFalse(os.path.exists(argv[3])); self.assertFalse(os.path.exists(os.environ["CRASHWATCH_HOME"]))
    def test_no_version_means_no_run(self):
        """Nothing was started, so this is no unsure answer, which would keep the crash waiting for a run."""
        self.version("slow"); self.patch(yok, "LIMIT", 0.5)
        with self.assertRaises(yok.YokError) as e: self.start()
        self.assertNotIsInstance(e.exception, yok.YokUnsure); self.assertFalse(os.path.exists(self.bin + "/asked"))
    def test_android_tools(self):
        """yok's server keeps the environment of the call that starts it, and launchd's has no Android tools and no Java."""
        home = os.path.dirname(self.bin) + "/home"; sdk = home + "/Library/Android/sdk"; java = home + "/jdk"; plain = {"HOME": home, "PATH": "/usr/bin"}
        def seen(**env):
            with mock.patch.dict(os.environ, dict(plain, **env), clear=True), mock.patch.object(yok, "_java", lambda: java): self.start()
            with open(self.bin + "/asked") as f: return json.load(f)["env"]
        os.mkdir(home); out = seen(); self.assertNotIn("ANDROID_HOME", out); self.assertEqual(out["PATH"], self.bin); self.assertNotIn("JAVA_HOME", out)
        for folder in (sdk + "/platform-tools", sdk + "/emulator", java, home + "/own/emulator"): os.makedirs(folder)
        out = seen(); self.assertEqual((out["ANDROID_HOME"], out["JAVA_HOME"], out["PATH"]), (sdk, java, ":".join((self.bin, sdk + "/platform-tools", sdk + "/emulator"))))
        out = seen(ANDROID_HOME=home + "/own", JAVA_HOME="/my/java"); self.assertEqual((out["ANDROID_HOME"], out["JAVA_HOME"], out["PATH"]), (home + "/own", "/my/java", self.bin + ":" + home + "/own/emulator"))
        self.assertEqual(seen(ANDROID_SDK_ROOT=home + "/own")["ANDROID_HOME"], home + "/own")
    def test_java_17(self):
        """The user's terminal uses 17, and it is the one that runs both projects' Gradle versions."""
        yok._java.cache_clear(); self.addCleanup(yok._java.cache_clear); asked = []
        def run(command, **k): asked.append(command); return subprocess.CompletedProcess(command, 0, "/jdk 17/Home\n", "")
        with mock.patch.object(subprocess, "run", run): self.assertEqual((yok._java(), yok._java()), ("/jdk 17/Home", "/jdk 17/Home"))
        self.assertEqual(asked, [["/usr/libexec/java_home", "-F", "-v", "17"]]); yok._java.cache_clear()
        with mock.patch.object(subprocess, "run", lambda c, **k: subprocess.CompletedProcess(c, 1, "/other\n", "none")): self.assertEqual(yok._java(), "")
        yok._java.cache_clear()
        with mock.patch.object(subprocess, "run", mock.Mock(side_effect=OSError)): self.assertEqual(yok._java(), "")

    def test_start(self):
        self.assertEqual(yok.start(self.folder, "crash-x", 'a "b" $(touch bad) `c`'), {"id": "r-12ab", "url": "http://127.0.0.1:5/runs/r-12ab"})
        self.assertEqual(self.asked()["argv"], ["run", os.environ["CRASHWATCH_HOME"] + "/workflow/crash-solve.yaml", "--name", "crash-x", "--no-attach", "--no-open", "--learning", "false", "--prompt", 'a "b" $(touch bad) `c`'])
        self.assertEqual((self.asked()["cwd"], self.asked()["stdin"]), (self.folder, "")); self.assertFalse(os.path.exists(os.path.join(self.folder, "bad")))
        self.assertTrue(os.path.isabs(yok.WORKFLOW) and os.path.isfile(yok.WORKFLOW))

    def test_start_reads_only_the_run_lines(self):
        self.reply(out="a note first\n" + STARTED, err="warning: é\n")
        self.assertEqual(self.start()["id"], "r-12ab")
        # A run that started must not be reported as failed only because the page link is missing.
        self.reply(out="r-9\nyok attach --run-id r-9\n"); self.assertEqual(self.start(), {"id": "r-9", "url": ""})
        self.reply(out="something else\n"); self.assertIn("something else", self.error(self.start))

    def test_unsure_whether_a_run_exists(self):
        self.reply(out="something else\n"); self.assertRaises(yok.YokUnsure, self.start)
        self.patch(yok, "START_LIMIT", 0.5); self.reply(sleep=20); self.assertRaises(yok.YokUnsure, self.start)
        for reply in ({"err": BLOCKED, "code": 1}, {"code": 1}):
            self.reply(out="", **reply)
            with self.assertRaises(yok.YokError) as e: self.start()
            self.assertNotIsInstance(e.exception, yok.YokUnsure)

    def test_refused(self):
        for err in (BLOCKED, "warning: a new yok is out\n  fix: npm i -g yok\n" + BLOCKED):
            self.reply(out="", err=err, code=1); self.assertEqual(self.error(self.start), REFUSED)
        # Every failed check is told, however long the text is.
        self.reply(out="", err=BLOCKED.replace("is not gitignored", "x" * 900), code=1)
        self.assertIn("yok-gitignored: .yok/ x", self.error(self.start))
        self.reply(out="", err="error: run name crash-x is taken\n", code=1); self.assertIn("run name crash-x is taken", self.error(self.start))
        self.reply(out="", code=1); self.assertIn("exit 1", self.error(self.start))

    def test_refused_without_a_fix(self):
        self.reply(out="", err="BLOCKED git my check\ngit: git is too old\nmy check: exit 1: first\nnote: second.\n", code=1)
        self.assertEqual(self.error(self.start), "yok could not start the run. git: git is too old. my check: exit 1: first note: second.")

    def test_runs(self):
        found = [{"id": "r-1", "name": "crash-x", "status": "running", "cwd": "/x"}]
        self.reply(out=json.dumps({"runs": found}), err="warning: new version\n")
        self.assertEqual(yok.runs(), found); self.assertEqual(self.asked()["argv"], ["ls", "--all", "--json"])
        for out in ("", "not json", "[]", "{}", '{"runs": null}', '{"runs": [1]}'):
            self.reply(out=out); self.assertIn("could not be read", self.error(yok.runs), out)
        self.reply(out="", err="database is locked\n", code=1); self.assertIn("database is locked", self.error(yok.runs))

    def test_stop(self):
        self.reply(out="stopped\n"); self.assertIsNone(yok.stop("r-1")); self.assertEqual(self.asked()["argv"], ["stop", "r-1"])
        self.reply(out="", err="no run r-1\n", code=1); self.assertIn("no run r-1", self.error(yok.stop, "r-1"))

    def test_missing_or_slow(self):
        self.assertEqual((yok.START_LIMIT, yok.LIMIT), (120, 20))
        self.patch(yok, "START_LIMIT", 0.5); self.patch(yok, "LIMIT", 0.5); self.reply(sleep=20)
        for call, args in ((self.start, ()), (yok.runs, ()), (yok.stop, ("r-1",))): self.assertIn("too long", self.error(call, *args))
        os.remove(self.fake); self.assertIsNone(firebase.tool("yok"))
        for call, args in ((self.start, ()), (yok.runs, ()), (yok.stop, ("r-1",))): self.assertEqual(self.error(call, *args), "yok is not installed on this Mac.")

    def child(self):
        with open(self.bin + "/child") as f: return int(f.read())
    def alive(self, pid):
        try: os.kill(pid, 0)
        except ProcessLookupError: return False
        return True

    def test_timeout_leaves_no_child(self):
        # The installed yok is a script that starts a second program; both must go.
        self.patch(yok, "LIMIT", 2); self.reply(sleep=20, child=True)
        self.error(yok.runs); pid = self.child()
        for _ in range(50):
            if not self.alive(pid): break
            time.sleep(0.1)
        self.assertFalse(self.alive(pid))

    def test_program_left_running_does_not_hold_the_reply(self):
        self.patch(yok, "START_LIMIT", 5); self.reply(child=True)
        self.assertEqual(self.start()["id"], "r-12ab")
        self.addCleanup(os.kill, self.child(), 9)

    def test_folder_gone(self):
        os.rmdir(self.folder); self.assertEqual(self.error(self.start), "yok could not be started.")

    def test_ready(self):
        for folder in ("", None, self.folder + "/none"): self.assertEqual(yok.ready(folder), "Add this app's code folder in Setup.")
        self.assertEqual(yok.ready(self.folder), "This project has no yok settings. Run yok init in it.")
        open(self.folder + "/orchestrate.config.yaml", "w").close(); self.assertEqual(yok.ready(self.folder), "")
