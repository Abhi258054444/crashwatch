import json, os, subprocess, tempfile, unittest
from unittest import mock
from crashwatch import analyze
FX = os.path.join(os.path.dirname(__file__), "fixtures")
with open(FX + "/events.json") as f: EVENT = json.load(f)[3]["events"][0]
EVENT["installationUuid"] = "PRIVATE-ID"
ISSUE = {"id": "i1", "title": "t", "subtitle": "s", "signals": []}
APP = {"id": "a", "name": "Logo", "platform": "android", "ownCode": ["com.ui"]}
GOOD = {"what": "w", "why": "y", "certainty": "confirmed", "file": "src/A.java"}

THREADS = {"threads": [{"title": "Other", "frames": [{"symbol": "wait", "library": "libsystem_kernel.dylib"}]},
    {"crashed": True, "title": "Crashed: com.apple.main-thread", "subtitle": "EXC_BREAKPOINT 0x1", "frames": [{"symbol": "objc_class::realizeIfNeeded()", "library": "libobjc.A.dylib", "owner": "PLATFORM"},
        {"symbol": "EditVC.tap()", "file": "EditVC.swift", "line": "88", "library": "DemoApp", "owner": "DEVELOPER"}, {"symbol": "main", "file": "<compiler-generated>", "line": "4384473064", "library": "DemoApp", "owner": "DEVELOPER"}]}]}
class AnalyzeTest(unittest.TestCase):
    def test_trace_of_a_crash_without_an_exception(self):
        """Most iOS crashes have only threads."""
        self.assertEqual(analyze.trace_lines(THREADS), [("Crashed: com.apple.main-thread", False), ("EXC_BREAKPOINT 0x1", False), ("0   libobjc.A.dylib          objc_class::realizeIfNeeded()", False),
            ("1   DemoApp                  EditVC.tap() (EditVC.swift:88)", True), ("2   DemoApp                  main", False)])
        self.assertEqual(analyze.trace(THREADS).split("\n")[3], "1   DemoApp                  EditVC.tap() (EditVC.swift:88)"); self.assertTrue(analyze.trace(THREADS, limit=1).endswith("\n    ... 2 more"))
        for odd in (None, {}, {"threads": []}, {"threads": [{}]}, {"threads": [{"title": "Main", "frames": None}]}): self.assertIn(analyze.trace(odd), ("", "Main"))
        self.assertEqual(analyze.trace({"threads": [{"title": "Only", "frames": []}]}), "Only", "no thread is marked as crashed")
    def test_strange_threads(self):
        self.assertEqual(analyze.trace({"threads": [None, {"crashed": True, "title": "T", "frames": [None, {"symbol": "a", "library": "L"}]}]}).split("\n"), ["T", "0   L                        a"])
        both = dict(THREADS, exceptions=[{"type": "X", "exceptionMessage": "m"}]); text = analyze.trace(both); self.assertTrue(text.startswith("X: m\nCrashed: ")); self.assertIn("EditVC.tap()", text)
    def test_only_lines_with_a_source_file_are_own_code(self):
        """In a simulator build Firebase calls also Apple's libraries and unknown lines the developer's."""
        f = lambda **k: dict({"owner": "DEVELOPER"}, **k); thread = {"threads": [{"crashed": True, "frames": [f(symbol="$ss17_assert", library="libswiftCore.dylib"), f(symbol="A.b()", library="DemoApp", file="A.swift", line="7"), f()]}]}
        self.assertEqual(analyze.trace_lines(thread), [("0   libswiftCore.dylib       $ss17_assert", False), ("1   DemoApp                  A.b() (A.swift:7)", True), ("2   (unknown)                (no name)", False)])
        self.assertEqual(analyze.trace_lines({"exceptions": [{"type": "X", "exceptionMessage": "m", "frames": [f(library="CoreFoundation"), f(symbol="k", file="<compiler-generated>", line="9")]}]})[1:], [("    at (no name)(CoreFoundation)", False), ("    at k(<compiler-generated>:9)", False)])
    def test_trace_marks_the_apps_own_lines(self):
        e = {"exceptions": [{"type": "X", "exceptionMessage": "m", "frames": [{"symbol": "a.B.c", "file": "B.java", "line": "3", "owner": "DEVELOPER"}, {"symbol": "android.V.d", "file": "V.java", "line": "4", "owner": "SYSTEM"}]}], "threads": THREADS["threads"]}
        self.assertEqual(analyze.trace_lines(e), [("X: m", False), ("    at a.B.c(B.java:3)", True), ("    at android.V.d(V.java:4)", False)])
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        p = mock.patch.dict(os.environ, {"CRASHWATCH_HOME": t.name + "/h"}); p.start(); self.addCleanup(p.stop)
        os.makedirs(t.name + "/m/src"); open(t.name + "/m/src/A.java", "w").close()
        self.m = {"path": t.name + "/m", "version": {"name": "170.0", "code": "170"}, "stale": False}
    def runner(self, out=GOOD, code=0, exc=None):
        def run(cmd, **k):
            self.cmd, self.k = cmd, k
            if exc: raise exc
            return subprocess.CompletedProcess(cmd, code, json.dumps({"structured_output": out, "is_error": False}) if isinstance(out, dict) else out, "")
        return run
    def go(self, **k): return analyze.reason(APP, ISSUE, EVENT, k.pop("m", self.m), run=self.runner(**k))

    def test_command_and_prompt(self):
        self.assertEqual(self.go()["certainty"], "confirmed")
        c = " ".join(self.cmd)
        for f in ("--print", "--restricted", "--strict-mcp-config", "--no-session-persistence", "--tools Read,Grep,Glob", "--json-schema"): self.assertIn(f, c)
        self.assertEqual(self.k["cwd"], self.m["path"]); p = self.k["input"]
        self.assertIn("DemoFragment.java:1211", p); self.assertNotIn("PRIVATE-ID", p); self.assertIn("untrusted", p); self.assertIn("search the whole folder", p)
    def test_steps_are_the_last_ones_before_the_crash(self):
        crumbs = [{"eventTime": "2026-12-30T10:00:%02dZ" % i, "title": "s%d" % i} for i in range(30)]
        self.assertEqual([s["name"] for s in analyze.steps({"breadcrumbs": crumbs[::-1]})], ["s%d" % i for i in range(10, 30)])
    def test_failures_save_nothing(self):
        for k in ({"exc": subprocess.TimeoutExpired("c", 1)}, {"out": "not json"}, {"code": 1}, {"out": {"why": ""}}):
            with self.assertRaises(analyze.AnalysisError): self.go(**k)
        self.assertIsNone(analyze.cached("a", "i1", "170.0 (170)"))
    def test_cache_by_version(self):
        self.go()
        self.assertEqual(analyze.cached("a", "i1", "170.0 (170)")["why"], "y")
        self.assertIsNotNone(analyze.cached("a", "i1", "168.0 (168)")); self.assertIsNone(analyze.cached("a", "i1", "171.0 (171)"))
        self.assertIsNone(analyze.cached("b", "i1", "170.0 (170)"))
    def test_step_details_for_claude(self):
        crumbs = [{"title": "search", "eventTime": "2026-12-27T16:08:%02dZ" % i, "params": {"text": "logo CRASH-DATA", "plan": "none", "empty": "", "long": "x" * 400}} for i in range(30)]
        out = analyze.told_steps({"breadcrumbs": crumbs}, "2026-12-27T16:08:31Z")
        self.assertEqual((len(out), out[-1]["event"], out[-1]["secondsBefore"], sorted(out[-1]["details"])), (20, "search", 2, ["long", "text"]))
        self.assertEqual(len(out[-1]["details"]["long"]), 100)
        self.assertEqual(analyze.told_steps({"breadcrumbs": [{"title": "a"}]}, ""), [{"event": "a"}]); self.assertEqual(analyze.told_steps(None, None), [])
        sent = []
        def run(command, input=None, **k): sent.append(input); raise OSError
        event = {"breadcrumbs": crumbs, "installationUuid": "UUID", "user": {"id": "PERSON"}}
        with self.assertRaises(analyze.AnalysisError): analyze.reason({"id": "a", "name": "n"}, {"id": "i", "time": "2026-12-27T16:08:31Z"}, event, {"path": "/tmp", "version": {}}, run=run)
        self.assertIn("logo CRASH_DATA", sent[0]); self.assertIn("Never repeat", sent[0]); self.assertNotIn("UUID", sent[0]); self.assertNotIn("PERSON", sent[0])
    def test_older_version_does_not_replace_newer(self):
        analyze.remember("a", "i", "170.0 (170)", {"why": "new"}); analyze.remember("a", "i", "168.0 (168)", {"why": "old"})
        self.assertEqual(analyze.cached("a", "i", "170.0 (170)")["why"], "new")
        analyze.remember("a", "i", "168.0 (168)", {"why": "asked"}, again=True); self.assertEqual(analyze.cached("a", "i", "170.0 (170)")["why"], "asked")
    def test_ios_build_numbers_restart(self):
        analyze.remember("1:2:ios:3", "i", "1.9 (57)", {"why": "y"}); self.assertIsNone(analyze.cached("1:2:ios:3", "i", "2.0 (1)"))
        self.assertFalse(analyze.same_version("ios", "2.0 (1)", {"name": "1.9", "code": "1"})); self.assertTrue(analyze.same_version("ios", "2.0 (1)", {"name": "2.0", "code": "1"}))
    def test_certainty_is_lowered(self):
        self.assertEqual(self.go(out=dict(GOOD, file="src/None.java"))["certainty"], "likely")
        self.assertEqual(self.go(out=dict(GOOD, file="../../etc/hosts"))["certainty"], "likely")
        self.assertEqual(self.go(m=dict(self.m, version={"name": "1", "code": "168"}))["certainty"], "likely")
