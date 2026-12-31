import json, os, unittest
from crashwatch import classify as c
FX = os.path.join(os.path.dirname(__file__), "fixtures")
OWN = ["com.ui", "com.core"]
class ClassifyTest(unittest.TestCase):
    def test_real_crashes(self):
        issues = json.load(open(FX + "/issues.json"))["groups"]; ev = json.load(open(FX + "/events.json"))
        got = [c.source(i["issue"], e["events"][0], OWN, "android") for i, e in zip(issues, ev)]
        self.assertEqual([g["kind"] for g in got], ["library", "system", "system", "own", "own", "own"])
        self.assertEqual(got[0]["label"], "Play Billing")
    def test_without_event_uses_title_only(self):
        self.assertEqual(c.source({"title": "com.ui.A.b", "subtitle": "java.lang.X"}, None, OWN, "android")["kind"], "own")
        self.assertEqual(c.source({"title": "com.uix.Foo.b", "subtitle": "com.ui.A"}, None, OWN, "android")["kind"], "library")
    def test_origin(self):
        o = lambda title="com.ui.A", sub="", events=(), platform="android": c.origin({"title": title, "subtitle": sub}, list(events), platform)
        fr = lambda s, lib="": {"threads": [{"frames": [{"symbol": s, "library": lib}]}]}
        self.assertEqual(o(sub="java.lang.ClassNotFoundException - MX.Mods"), "mod"); self.assertEqual(o(sub="java.lang.ClassNotFoundException - com.GETMODPC"), "mod")
        self.assertEqual(o("hm.mod.update.up2.show"), "mod"); self.assertEqual(o(events=[fr("hm.mod.update.up1.run")]), "mod"); self.assertEqual(o(events=[fr("hm.mod.update.up1.run"), fr("com.ui.A.b")]), "maybe_mod")
        self.assertEqual(o("SourceFile - \u00ec\u00ef.\u00ed.run"), "maybe_mod")
        for title, sub in (("com.ui.modules.A.model", "java.lang.ClassNotFoundException - com.core.model.Mode"), ("com.ui.A", "java.lang.IllegalStateException - mod value"), ("com.ui.A", "java.lang.ClassNotFoundException - com.google.x.Y")): self.assertEqual(o(title, sub), "")
        lib = lambda s: {"blameFrame": {"library": s}}
        self.assertEqual(o("[Notes.debug.dylib] A.swift - x", events=[lib("Notes.debug.dylib")] * 2, platform="ios"), "debug"); self.assertEqual(o("[Notes] A.swift - x", events=[lib("Notes.debug.dylib"), lib("Notes")], platform="ios"), "")
        opening = {"blameFrame": {"library": "UIKitCore"}, "threads": [{"crashed": True, "frames": [{"symbol": "-[UIApplication _callInitializationDelegatesWithActions:forScene:payload:fromOriginatingProcess:]"}]}]}
        self.assertEqual(o("[UIKitCore] x", events=[opening], platform="ios"), "start"); self.assertEqual(o("[UIKitCore] x", events=[opening, lib("UIKitCore")], platform="ios"), "")
        self.assertEqual(o("[UIKitCore] x", events=[dict(opening, threads=[dict(opening["threads"][0], crashed=False)])], platform="ios"), ""); self.assertEqual(o("x", events=[opening]), "")
        self.assertEqual(o("[Notes.debug.dylib] A.swift - x", platform="ios"), "debug"); self.assertEqual(o("hm.mod.x", platform="ios"), "")
        self.assertEqual(c.source({}, lib("Notes.debug.dylib"), ["Notes"], "ios")["kind"], "own"); self.assertEqual(c.source({"title": "[1Demo] A.swift - x"}, None, ["1Demo"], "ios")["kind"], "own")
    def test_ios(self):
        f = lambda lib, sym: {"blameFrame": {"library": lib, "symbol": sym}}
        self.assertEqual(c.source({}, f("Notes", "x"), ["Notes"], "ios")["kind"], "own")
        self.assertEqual(c.source({}, f("UIKitCore", "x"), ["Notes"], "ios")["kind"], "system")
        self.assertEqual(c.source({}, f("GoogleMobileAds", "x"), ["Notes"], "ios"), {"kind": "library", "label": "AdMob"})
    def test_priority(self):
        L = c.DEFAULT_LIMITS
        for want, a in [("HIGH", (3, 3, ["EARLY"], "library")), ("HIGH", (3, 3, ["REGRESSED"], "own")), ("MEDIUM", (1, 1, ["FRESH"], "own")),
                        ("LOW", (1, 1, ["FRESH"], "system")), ("HIGH", (5, 5, [], "system")), ("MEDIUM", (4, 9, [], "system")),
                        ("HIGH", (1, 10, [], "system")), ("MEDIUM", (2, 2, [], "system")), ("MEDIUM", (1, 4, [], "system")), ("LOW", (1, 3, [], "system"))]:
            self.assertEqual(c.priority(*a, L), want, a)
    def test_sort(self):
        r = lambda n, p, k, u: {"id": n, "priority": p, "kind": k, "users": u, "crashes": u}
        rows = [r(1, "LOW", "own", 1), r(2, "HIGH", "library", 9), r(3, "HIGH", "own", 5), r(4, "MEDIUM", "system", 2)]
        self.assertEqual([x["id"] for x in c.sort_rows(rows)], [3, 2, 4, 1])
