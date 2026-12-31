import hashlib, os, shutil, subprocess, tempfile, unittest
from unittest import mock
from crashwatch import mirror
def git(d, *a): return subprocess.run(["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@t"] + list(a), check=True, capture_output=True, text=True).stdout
def write(p, t):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f: f.write(t)
def tree(root):
    h = hashlib.sha256()
    for here, ds, fs in os.walk(root):
        ds.sort()
        for f in sorted(fs):
            p = os.path.join(here, f); h.update(p.encode())
            with open(p, "rb") as x: h.update(x.read())
    return h.hexdigest()

class MirrorTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.t = t.name
        p = mock.patch.dict(os.environ, {"CRASHWATCH_HOME": self.t + "/home"}); p.start(); self.addCleanup(p.stop)
        self.remote, self.proj = self.t + "/remote", self.t + "/my proj"
        os.makedirs(self.remote); git(self.remote, "init", "-q", "-b", "master")
        write(self.remote + "/app/build.gradle", 'def appVersion = 170\ndef code = appVersion\ndef n = "${appVersion}.0"\nandroid { productFlavors { V1 { applicationId "a.b"\n versionCode code\n versionName n } V2 { versionCode 1\n versionName "1.0" } } }')
        write(self.remote + "/app/src/main/java/com/ui/A.java", "\n".join("line%d" % i for i in range(1, 31)))
        write(self.remote + "/app/src/main/java/com/core/A.java", "other")
        git(self.remote, "add", "."); git(self.remote, "commit", "-qm", "one")
        git(self.t, "clone", "-q", self.remote, self.proj)
        git(self.proj, "checkout", "-qb", "feature"); write(self.proj + "/app/src/main/java/com/ui/A.java", "UNCOMMITTED")
        self.app = {"id": "x", "folder": self.proj, "branch": "master", "platform": "android", "variant": "V1"}

    def text(self, info):
        with open(info["path"] + "/app/src/main/java/com/ui/A.java") as f: return f.read()

    def test_master_only_and_project_untouched(self):
        write(self.remote + "/new.txt", "x"); git(self.remote, "add", "."); git(self.remote, "commit", "-qm", "two")
        before = tree(self.proj); m = mirror.update(self.app)
        self.assertEqual(tree(self.proj), before); self.assertIn("line5", self.text(m)); self.assertTrue(os.path.exists(m["path"] + "/new.txt"))
        self.assertFalse(m["stale"]); self.assertEqual(m["version"], {"name": "170.0", "code": "170"}); self.assertRegex(m["date"], r"^\d{4}-")

    def test_fallbacks(self):
        shutil.move(self.remote, self.remote + "gone")
        m = mirror.update(self.app); self.assertTrue(m["stale"]); self.assertIn("line5", self.text(m))
        shutil.move(self.proj, self.proj + "gone")
        m = mirror.update(self.app); self.assertTrue(m["stale"]); self.assertIn("line5", self.text(m))

    def test_leftover_locks_are_cleared(self):
        m = mirror.update(self.app); g = m["path"] + "/.git/"
        for n in ("index.lock", "shallow.lock"): open(g + n, "w").close()
        write(self.remote + "/n.txt", "x"); git(self.remote, "add", "."); git(self.remote, "commit", "-qm", "two")
        m = mirror.update(self.app); self.assertFalse(m["stale"]); self.assertTrue(os.path.exists(m["path"] + "/n.txt"))
    def test_main_branch(self):
        self.assertEqual(mirror.main_branch(self.proj), "master"); self.assertEqual(mirror.main_branch("/gone"), "master")
        git(self.proj, "branch", "-m", "master", "main"); git(self.proj, "remote", "remove", "origin"); self.assertEqual(mirror.main_branch(self.proj), "main")
        git(self.proj, "update-ref", "refs/remotes/origin/develop", "HEAD"); git(self.proj, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop"); self.assertEqual(mirror.main_branch(self.proj), "develop")
    def test_missing_branch(self):
        with self.assertRaisesRegex(mirror.MirrorError, "nope"): mirror.update(dict(self.app, branch="nope"))
    def test_option_like_branch_rejected(self):
        with self.assertRaises(mirror.MirrorError): mirror.update(dict(self.app, branch="--upload-pack=x"))

    def test_snippet(self):
        m = mirror.update(self.app)
        s = mirror.snippet(m["path"], "A.java", 10, "com.ui.A$1.onClick")
        self.assertEqual((s["path"], s["start"], s["crashLine"], s["lines"][6]), ("app/src/main/java/com/ui/A.java", 4, 10, "line10"))
        self.assertIsNone(mirror.snippet(m["path"], "A.java", 999, "com.ui.A")); self.assertIsNone(mirror.snippet(m["path"], "None.java", 1, ""))
