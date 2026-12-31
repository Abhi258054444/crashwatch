import os, subprocess, tempfile, unittest
from unittest import mock
from crashwatch import gcp, store
class GcpTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        p = mock.patch.dict(os.environ, {"CRASHWATCH_HOME": t.name}); p.start(); self.addCleanup(p.stop)
        self.calls, self.code, self.out, self.err = [], 0, "", ""
        def run(cmd, **k): self.calls.append(cmd[1:]); return subprocess.CompletedProcess(cmd, self.code, self.out, self.err)
        self.g = gcp.Setup(run=run, find=lambda n: "/bin/" + n)
    def test_missing_tool(self):
        s = gcp.Setup(run=None, find=lambda n: None).status()
        self.assertEqual(s["gcloud"]["state"], "needed"); self.assertIn("cloud.google.com/sdk", s["gcloud"]["message"])
        self.assertEqual(s["claude"]["state"], "needed")
    def test_status_changes_nothing(self):
        self.out = "me@x.com"; s = self.g.status()
        self.assertEqual((s["signin"]["state"], s["project"]["state"]), ("done", "needed"))
        self.assertFalse([c for c in self.calls if "create" in c or "enable" in c or "login" in c])
    def test_choose_turns_on_nothing_until_asked(self):
        self.assertEqual(self.g.choose("demo-reporter")["state"], "done"); self.assertEqual(self.calls, [])
        self.assertEqual(store.load("setup", {})["quotaProject"], "demo-reporter")
        self.assertEqual(self.g.choose("--evil")["state"], "blocked")
        self.assertEqual(self.g.enable()["state"], "done")
        self.assertEqual(self.calls[-1][:3], ["services", "enable", "firebasecrashlytics.googleapis.com"])
    def test_blocked_has_manual_steps(self):
        self.code, self.err = 1, "PERMISSION_DENIED"
        for r in (self.g.create(), (self.g.choose("abc-def"), self.g.enable())[1]):
            self.assertEqual(r["state"], "blocked"); self.assertIn("console.cloud.google.com/projectcreate", " ".join(r["manual"])); self.assertEqual(len(r["manual"]), 3)
    def test_session(self):
        self.out = "TOKEN"; self.assertEqual(self.g.session(), "")
        for err, want in (("Reauthentication required", "needed"), ("Failed to resolve host", "offline"), ("Connection refused", "offline")): self.code, self.out, self.err = 1, "", err; self.assertEqual(self.g.session(), want, err)
    def test_expired_sign_in_is_not_signed_in(self):
        self.g._run = lambda cmd, **k: subprocess.CompletedProcess(cmd, 1 if "print-access-token" in cmd else 0, "me@x.com", "Reauthentication required"); s = self.g.status()["signin"]; self.assertEqual(s["state"], "needed"); self.assertIn("expired", s["message"])
        self.g._run = lambda cmd, **k: subprocess.CompletedProcess(cmd, 1 if "print-access-token" in cmd else 0, "me@x.com", "Connection refused"); self.assertEqual(self.g.status()["signin"]["state"], "done", "offline says nothing about the sign-in")
    def test_terms_of_google_cloud(self):
        self.code, self.err = 1, "ERROR: Callers must accept Terms of Service"; m = self.g.create(); self.assertEqual(m["state"], "blocked"); self.assertIn("terms", m["message"]); self.assertIn("https://console.cloud.google.com", m["message"])
