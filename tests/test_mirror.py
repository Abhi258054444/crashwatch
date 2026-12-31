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
    def commit(self, folder, name, text, message="m", when=None):
        write(folder + "/" + name, text); git(folder, "add", "."); env = dict(os.environ, **({"GIT_COMMITTER_DATE": when, "GIT_AUTHOR_DATE": when} if when else {}))
        subprocess.run(["git", "-C", folder, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", message], check=True, env=env); return git(folder, "rev-parse", "HEAD").strip()
    def bump(self, n, **k):
        with open(self.remote + "/app/build.gradle") as f: text = f.read()
        import re; return self.commit(self.remote, "app/build.gradle", re.sub(r"appVersion = \d+", "appVersion = %d" % n, text, count=1), "v%d" % n, **k)
    def fixed(self):
        """A fix on its own branch, made in a worktree of the project as yok does it."""
        git(self.proj, "worktree", "add", "-q", "-b", "crash-fix-a", self.t + "/tree", "origin/master"); tree = self.t + "/tree"
        commit = self.commit(tree, "fix.txt", "fix\n", "fix"); git(tree, "push", "-q", "origin", "crash-fix-a"); return commit
    def history(self, commit, since="2020-01-01T00:00:00+00:00", **k): return mirror.history(dict(self.app, **k), commit, since)
    def names(self, h): return [v["name"] + "/" + v["code"] for v in h["versions"]]
    def test_history_not_merged(self):
        fix = self.fixed(); before = tree(self.proj); h = self.history(fix); self.assertEqual((h["merged"], h["versions"]), (False, [])); self.commit(self.remote, "o.txt", "o"); self.assertFalse(self.history(fix)["merged"])
        self.assertEqual(tree(self.proj), before, "the project is only read")
    def test_history_merge_commit_then_releases(self):
        fix = self.fixed(); self.bump(171); git(self.remote, "merge", "-q", "--no-ff", "-m", "merge", "crash-fix-a"); self.assertEqual(self.names(self.history(fix)), ["171.0/171"])
        self.commit(self.remote, "o.txt", "o"); self.bump(172); self.bump(173); h = self.history(fix); self.assertEqual((h["merged"], self.names(h)), (True, ["171.0/171", "172.0/172", "173.0/173"])); self.assertTrue(h["date"].startswith("20"))
    def test_history_fast_forward(self):
        fix = self.fixed(); git(self.remote, "merge", "-q", "--ff-only", "crash-fix-a"); self.assertEqual(self.names(self.history(fix)), ["170.0/170"]); self.bump(171); self.assertEqual(self.names(self.history(fix)), ["170.0/170", "171.0/171"])
    def test_history_same_change_in_another_commit(self):
        """Cherry-picked, rebased, or squashed with changes in other files."""
        fix = self.fixed(); self.bump(171); git(self.remote, "cherry-pick", "crash-fix-a"); self.assertEqual(self.names(self.history(fix)), ["171.0/171"])
        git(self.remote, "reset", "-q", "--hard", "HEAD~1"); write(self.remote + "/fix.txt", "fix\n"); self.commit(self.remote, "more.txt", "more", "squash"); self.assertTrue(self.history(fix)["merged"])
        git(self.remote, "reset", "-q", "--hard", "HEAD~1"); self.commit(self.remote, "fix.txt", "another fix\n"); self.assertFalse(self.history(fix)["merged"])
    def test_history_of_an_old_branch(self):
        """No commit since the run started is no error, and older ones are not needed."""
        self.commit(self.remote, "old.txt", "o", when="2021-01-01T00:00:00Z"); fix = self.fixed(); self.assertFalse(self.history("0" * 40, "2099-01-01T00:00:00+00:00")["merged"])
        git(self.remote, "merge", "-q", "--no-ff", "-m", "merge", "crash-fix-a"); self.assertTrue(self.history(fix, "2022-01-01T00:00:00+00:00")["merged"])
    def test_history_in_a_subfolder(self):
        git(self.remote, "mv", "app", "x"); os.makedirs(self.remote + "/android"); git(self.remote, "mv", "x", "android/app"); git(self.remote, "commit", "-qm", "move"); git(self.proj, "fetch", "-q"); fix = self.fixed()
        git(self.proj, "checkout", "-qf", "--detach", "origin/master"); git(self.remote, "merge", "-q", "--no-ff", "-m", "merge", "crash-fix-a"); self.assertEqual(self.names(self.history(fix, folder=self.proj + "/android")), ["170.0/170"])
    def test_history_takes_only_a_commit(self):
        """An agent wrote it, so it must not become an option of git."""
        before = tree(self.proj)
        for bad in ("--output=" + self.proj + "/a.txt", "HEAD", "", "abc", "a" * 40 + "\n", None):
            with self.assertRaises(mirror.MirrorError): self.history(bad)
        self.assertEqual(tree(self.proj), before)
    def test_history_that_cannot_be_read(self):
        for change in ({"branch": "gone"}, {"folder": self.t + "/nowhere"}, {"branch": "--upload-pack=x"}):
            with self.assertRaises(mirror.MirrorError): self.history("a" * 40, **change)
    def test_missing_branch(self):
        with self.assertRaisesRegex(mirror.MirrorError, "nope"): mirror.update(dict(self.app, branch="nope"))
    def test_option_like_branch_rejected(self):
        with self.assertRaises(mirror.MirrorError): mirror.update(dict(self.app, branch="--upload-pack=x"))

    def test_snippet(self):
        m = mirror.update(self.app)
        s = mirror.snippet(m["path"], "A.java", 10, "com.ui.A$1.onClick")
        self.assertEqual((s["path"], s["start"], s["crashLine"], s["lines"][6]), ("app/src/main/java/com/ui/A.java", 4, 10, "line10"))
        self.assertIsNone(mirror.snippet(m["path"], "A.java", 999, "com.ui.A")); self.assertIsNone(mirror.snippet(m["path"], "None.java", 1, ""))
