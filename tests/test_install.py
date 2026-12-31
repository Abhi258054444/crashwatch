import os, plistlib, shutil, subprocess, tarfile, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Stand-ins: the real ones would stop or start the CrashWatch of the person who runs the tests.
STUBS = {"launchctl": 'echo "$@" >> "$HOME/launchctl.log"', "open": 'echo "$@" >> "$HOME/open.log"', "lsof": "exit 1",
         "curl": 'while [ $# -gt 0 ]; do if [ "$1" = -o ]; then echo asked >> "$HOME/curl.log"; [ -f "$HOME/archive" ] || exit 22; cp "$HOME/archive" "$2"; fi; shift; done'}

class InstallTest(unittest.TestCase):
    def setUp(self):
        base = os.path.realpath(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, base, True)
        self.home, self.stubs, self.local = base + "/my home", base + "/stubs", base + "/my home/.local/bin"
        self.data = self.home + "/Library/Application Support/CrashWatch"; self.program = self.data + "/program"; os.makedirs(self.home); os.mkdir(self.stubs)
        for name, script in STUBS.items(): self.write(self.stubs + "/" + name, "#!/bin/bash\n" + script + "\n", 0o755)
        self.env = {"HOME": self.home, "PATH": self.stubs + ":/usr/bin:/bin:/usr/sbin:/sbin", "TMPDIR": base}
    def write(self, path, text, mode=0o644):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f: f.write(text)
        os.chmod(path, mode)
    def text(self, path):
        with open(path) as f: return f.read()
    def run_(self, *command, answer="", **env): return subprocess.run(command, env=dict(self.env, **env), input=answer, capture_output=True, text=True, timeout=100, cwd=self.home)
    def install(self, *args, **env): return self.run_("/bin/bash", ROOT + "/install.sh", *args, **env)
    def get(self, script=None, **env): return self.run_("/bin/bash", answer=script or self.text(ROOT + "/get.sh"), **env)
    def archive(self):
        with tarfile.open(self.home + "/archive", "w:gz") as t:
            for n in ("crashwatch", "install.sh", "uninstall.sh", "get.sh"): t.add(ROOT + "/" + n, "crashwatch-main/" + n, filter=lambda i: None if "__pycache__" in i.name else i)
    def crashwatch(self, *args, **more): return self.run_(self.local + "/crashwatch", *args, **more)

    def test_first_install_then_uninstall(self):
        self.archive(); r = self.get(); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(self.home + "/Library/LaunchAgents/com.crashwatch.app.plist", "rb") as f: self.assertEqual(plistlib.load(f)["WorkingDirectory"], self.program)
        self.assertIn("CrashWatch is running", r.stdout); self.assertIn("No app is added yet", r.stdout, "the doctor's answer is shown"); self.assertIn("127.0.0.1:4790", self.text(self.home + "/open.log"))
        self.assertIn('export PATH="$HOME/.local/bin:$PATH"', r.stdout); self.assertFalse(os.path.exists(self.home + "/.zshrc")); self.assertFalse([n for n in os.listdir(self.env["TMPDIR"]) if n not in ("my home", "stubs")], "the download is removed")
        self.write(self.data + "/apps.json", "[]"); self.write(self.data + "/tools/x", "x"); self.write(self.data + "/tools-new-1/x", "x"); self.write(self.data + "/workflow/x", "x"); r = self.crashwatch("uninstall", answer="no\n"); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([n for n in os.listdir(self.data) if n.startswith("tools") or n == "workflow"], []); self.assertEqual([os.path.exists(p) for p in (self.local + "/crashwatch", self.program, self.home + "/Library/LaunchAgents/com.crashwatch.app.plist", self.data + "/apps.json")], [False, False, False, True])
    def test_update_keeps_data(self):
        self.write(self.data + "/apps.json", '[{"name": "Demo"}]'); self.write(self.program + "/crashwatch/old.py", "x"); self.archive(); self.assertEqual(self.install("--quiet").returncode, 0); os.remove(self.program + "/crashwatch/store.py")
        r = self.crashwatch("update"); self.assertEqual(r.returncode, 0, r.stdout + r.stderr); self.assertIn("asked", self.text(self.home + "/curl.log"))
        self.assertEqual(self.text(self.data + "/apps.json"), '[{"name": "Demo"}]'); self.assertTrue(os.path.exists(self.program + "/crashwatch/store.py")); self.assertFalse(os.path.exists(self.program + "/crashwatch/old.py"))
    def test_failed_download_changes_nothing(self):
        self.archive()
        with open(self.home + "/archive", "rb") as f: half = f.read()[:20000]
        with tarfile.open(self.home + "/other", "w:gz") as t: t.add(ROOT + "/get.sh", "x/get.sh")
        with open(self.home + "/other", "rb") as f: other = f.read()
        for bad in (None, half, b"<html>not found</html>", b"", other):
            os.path.exists(self.home + "/archive") and os.remove(self.home + "/archive")
            if bad is not None:
                with open(self.home + "/archive", "wb") as f: f.write(bad)
            r = self.get(); self.assertEqual(r.returncode, 1, r.stdout + r.stderr); self.assertIn("Nothing was changed", r.stderr); self.assertFalse(os.path.exists(self.home + "/Library")); self.assertFalse(os.path.exists(self.home + "/launchctl.log"))
    def test_half_a_script_does_nothing(self):
        self.archive(); lines = self.text(ROOT + "/get.sh").rstrip().splitlines()
        for n in (len(lines) - 1, len(lines) // 2): self.get("\n".join(lines[:n]) + "\n"); self.assertFalse(os.path.exists(self.home + "/curl.log")); self.assertFalse(os.path.exists(self.home + "/Library"))
    def test_foreign_command_is_kept(self):
        self.write(self.local + "/crashwatch", "mine", 0o755); r = self.install("--quiet"); self.assertEqual(r.returncode, 0); self.assertIn(".local/bin/crashwatch", r.stdout); self.assertIn("not from CrashWatch", r.stdout); self.assertEqual(self.text(self.local + "/crashwatch"), "mine")
        self.run_("/bin/bash", self.program + "/uninstall.sh", answer="yes\n"); self.assertEqual(self.text(self.local + "/crashwatch"), "mine"); self.assertFalse(os.path.exists(self.data))
    def test_commands(self):
        r = self.install("--quiet", PATH=self.env["PATH"] + ":" + self.local); self.assertNotIn("export PATH", r.stdout); self.assertFalse(os.path.exists(self.home + "/open.log"))
        self.assertEqual(self.crashwatch().returncode, 0); self.assertIn("127.0.0.1:4790", self.text(self.home + "/open.log"))
        r = self.crashwatch("doctor"); self.assertEqual(r.returncode, 1); self.assertIn("The daily report needs", r.stdout)
        r = self.crashwatch("wat"); self.assertEqual(r.returncode, 2)
        for word in ("open", "doctor", "update", "uninstall"): self.assertIn("crashwatch " + word, r.stderr)
    def test_update_from_a_longer_script(self):
        """bash reads a script while it runs it, and an update replaces that script."""
        self.archive(); self.assertEqual(self.install("--quiet").returncode, 0); os.makedirs(self.home + "/n"); longer = self.text(ROOT + "/get.sh") + "echo LEFTOVER\n" * 200
        with tarfile.open(self.home + "/archive") as t: t.extractall(self.home + "/n")
        self.write(self.home + "/n/crashwatch-main/get.sh", longer)
        with tarfile.open(self.home + "/archive", "w:gz") as t: t.add(self.home + "/n/crashwatch-main", "crashwatch-main")
        r = self.crashwatch("update"); self.assertEqual((r.returncode, r.stderr), (0, "")); self.assertNotIn("LEFTOVER", r.stdout); self.assertEqual(self.text(self.program + "/get.sh"), longer)
    def test_failed_copy_leaves_the_old_one_running(self):
        self.write(self.program + "/crashwatch/__main__.py", "old"); self.write(self.stubs + "/rsync", "#!/bin/bash\nexit 11\n", 0o755); self.write(self.stubs + "/cp", "#!/bin/bash\nexit 1\n", 0o755)
        r = self.install("--quiet"); self.assertNotEqual(r.returncode, 0); self.assertFalse(os.path.exists(self.home + "/launchctl.log")); self.assertEqual(self.text(self.program + "/crashwatch/__main__.py"), "old"); self.assertIn("still works", r.stdout + r.stderr)
    def test_a_browser_that_does_not_open_is_no_failure(self):
        self.write(self.stubs + "/open", "#!/bin/bash\nexit 1\n", 0o755); r = self.install(); self.assertEqual(r.returncode, 0); self.assertIn("The daily report", r.stdout)
