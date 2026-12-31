"""One-time Google setup. Nothing is created or turned on until the user clicks that step."""
import json
import re
import secrets
import subprocess
import threading

from . import store
from .firebase import environment, offline, tool

API = "firebasecrashlytics.googleapis.com"
MANUAL = ["Open https://console.cloud.google.com/projectcreate and create a project.",
          "Search for Firebase Crashlytics API in that project and click Enable.",
          "Copy the Project ID, paste it here and click Use this project."]


def _step(state, message, **more):
    return dict(state=state, message=message, **more)


class Setup:
    def __init__(self, run=subprocess.run, find=tool):
        self._run, self._find, self._login, self._lock = run, find, None, threading.Lock()

    def _gcloud(self, *args, timeout=90):
        exe = self._find("gcloud")
        if not exe:
            return None
        try:
            return self._run([exe] + list(args) + ["--quiet"], capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL, env=environment())
        except (OSError, subprocess.TimeoutExpired):
            return None

    def works(self):
        """An installed Google Cloud CLI can still fail to start, for example with an old Python."""
        r = self._gcloud("version")
        return bool(r and not r.returncode)

    def account(self):
        r = self._gcloud("auth", "list", "--filter=status:ACTIVE", "--format=value(account)")
        return r.stdout.strip() if r and not r.returncode else ""

    def session(self):
        """"" when Google accepts the sign-in now, else "needed" or "offline". The list of accounts also shows a sign-in that has expired."""
        r = self._gcloud("auth", "print-access-token", timeout=45)
        if r and not r.returncode and r.stdout.strip():
            return ""
        return "offline" if not r or offline(r.stderr) else "needed"

    def cancel(self):
        with self._lock:
            if self._login and self._login.poll() is None:
                self._login.terminate()

    def forget(self):
        store.update("setup", {}, lambda s: s.pop("quotaProject", None))

    def signing_in(self):
        with self._lock:
            return bool(self._login and self._login.poll() is None)

    def status(self):
        out = {"gcloud": _step("done", "Google Cloud CLI is installed.") if self._find("gcloud") else
               _step("needed", "Install Google Cloud CLI from https://cloud.google.com/sdk/docs/install, then check again."),
               "claude": _step("done", "Claude Code is installed.") if self._find("claude") else
               _step("needed", "Install Claude Code from https://claude.com/claude-code and sign in. Without it, crashes have no reasons.")}
        account = self.account()
        expired = bool(account) and self.session() == "needed"
        out["signin"] = _step("needed", "The Google sign-in of %s has expired. Sign in again." % account) if expired else \
            _step("done", "Signed in as " + account) if account else _step("needed", "Sign in with the Google account that can see Crashlytics.")
        project = store.load("setup", {}).get("quotaProject", "")
        out["project"] = _step("done", "Using " + project, value=project) if project else _step("needed", "Choose a Google project for API access.")
        return out

    def signin(self):
        exe = self._find("gcloud")
        if not exe:
            return self.status()["gcloud"]
        with self._lock:
            if self._login and self._login.poll() is None:
                self._login.terminate()
            self._login = subprocess.Popen([exe, "auth", "login", "--quiet"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=environment())
        return _step("needed", "Finish signing in in the browser tab that opened, then check again.")

    def projects(self):
        r = self._gcloud("projects", "list", "--format=json(projectId,name)", "--limit=200")
        try:
            return _step("done", "", projects=[{"id": p["projectId"], "name": p.get("name", "")} for p in json.loads(r.stdout)])
        except (AttributeError, ValueError, KeyError, TypeError):
            return self._blocked("Google did not list your projects.")

    def choose(self, project):
        project = str(project or "").strip()
        if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]|\d{6,20}", project):
            return self._blocked("That is not a valid Project ID.")
        store.update("setup", {}, lambda s: s.__setitem__("quotaProject", project))
        return _step("done", "Using " + project, value=project)

    def create(self):
        project = "crashwatch-" + secrets.token_hex(4)
        r = self._gcloud("projects", "create", project, "--name=CrashWatch", timeout=180)
        if not r or r.returncode:
            if r and "terms of service" in r.stderr.lower():
                return self._blocked("Google needs you to accept its cloud terms once. Open https://console.cloud.google.com with this account, accept them, then try again.")
            return self._blocked("Google did not allow a new project for this account.")
        return self.choose(project)

    def enable(self):
        project = store.load("setup", {}).get("quotaProject", "")
        if not project:
            return _step("needed", "Choose a Google project first.")
        r = self._gcloud("services", "enable", API, "--project=" + project, timeout=180)
        if not r or r.returncode:
            return self._blocked("Google did not allow this account to turn on the API in " + project + ".")
        return _step("done", "The Firebase Crashlytics API is on in %s. It can take a few minutes to start working." % project)

    @staticmethod
    def _blocked(message):
        return _step("blocked", message, manual=MANUAL)
