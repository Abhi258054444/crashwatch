"""The one button in Setup: runs the Google steps one after another and tells how far it is."""
import copy
import threading
import time
import traceback

from . import store, tools

TITLES = [("tool", "Google's tool"), ("signin", "Google sign-in"), ("project", "Google project"), ("api", "Crashlytics access")]
# Seconds between two looks at the sign-in, and how long to wait for it.
PAUSE, SIGNIN_LIMIT = 2, 600


class Stop(Exception):
    """A step that cannot go on: its state and what the person reads."""


class Moved(Exception):
    """An earlier step has to be done again, and says so itself."""


class Quick:
    def __init__(self, setup, install=tools.install):
        self._setup, self._install, self._lock = setup, install, threading.Lock()
        self._state = {"running": False, "projects": [], "steps": [{"key": k, "title": t, "state": "waiting", "text": "", "manual": []} for k, t in TITLES]}

    def state(self):
        with self._lock:
            return copy.deepcopy(self._state)

    def start(self, project="", again=False):
        with self._lock:
            running = self._state["running"]
            waits = running and self._state["steps"][1]["state"] == "working"
            if not running:
                self._state.update(running=True, projects=[])
                for step in self._state["steps"]:
                    step.update(state="waiting", text="", manual=[])
        if again and waits:
            self._setup.signin()
        if not running:
            threading.Thread(target=self._run, args=(project,), daemon=True).start()
        return self.state()

    def _run(self, project):
        key = "tool"
        try:
            for key, work in (("tool", self._tool), ("signin", self._signin), ("project", lambda: self._project(project)), ("api", self._api)):
                self._tell(key, "working", "")
                self._tell(key, "done", work())
        except Stop as e:
            self._tell(key, *e.args)
        except Moved:
            pass
        except Exception:
            traceback.print_exc()
            self._tell(key, "failed", "This step did not work. Try again.")
        finally:
            with self._lock:
                self._state["running"] = False

    def _tell(self, key, state, text, manual=()):
        with self._lock:
            next(s for s in self._state["steps"] if s["key"] == key).update(state=state, text=text, manual=list(manual))

    def _tool(self):
        if self._setup.works():
            return "Google Cloud CLI is installed."
        self._tell("tool", "working", "Downloading Google Cloud CLI...")
        try:
            self._install(lambda percent: self._tell("tool", "working", "Downloading Google Cloud CLI: %d%%" % percent if percent < 100 else "Unpacking..."))
        except tools.ToolsError as e:
            raise Stop("failed", str(e)) from None
        if not self._setup.works():
            raise Stop("failed", "Google Cloud CLI was installed but does not start. Try again.")
        return "Google Cloud CLI is installed."

    def _signin(self):
        missing = self._session()
        if missing:
            self._setup.signin()
            self._tell("signin", "working", "Finish the sign-in in the browser tab that opened. Use the account that can see Crashlytics.")
            end = time.monotonic() + SIGNIN_LIMIT
            # gcloud ends when the person has finished in the browser.
            while self._setup.signing_in() and time.monotonic() < end:
                time.sleep(PAUSE)
            if self._setup.signing_in():
                self._setup.cancel()
            if self._session():
                raise Stop("failed", "The sign-in was not finished. Try again.")
        return "Signed in as " + self._setup.account()

    def _session(self):
        """Whether a sign-in is missing or has expired."""
        answer = self._setup.session()
        if answer == "offline":
            raise Stop("failed", "Google cannot be reached. Check the internet connection, then try again.")
        return bool(answer)

    def _project(self, wanted):
        self._found = ""
        if wanted:
            answer = self._setup.choose(wanted)
            if answer["state"] != "done":
                self._list()
                raise Stop("choose", answer["message"])
        chosen = store.load("setup", {}).get("quotaProject", "")
        if not chosen:
            self._found = next((p["id"] for p in self._list() if p["id"].startswith("crashwatch-")), "")
            chosen = self._setup.choose(self._found)["value"] if self._found else self._create()
        return "Using " + chosen

    def _create(self):
        answer = self._setup.create()
        if answer["state"] == "done":
            return answer["value"]
        if self._list():
            raise Stop("choose", answer["message"] + " You can also choose a project that you may use.")
        raise Stop("choose", answer["message"] + " You can also make a project by hand:", answer["manual"])

    def _api(self):
        problem = self._enable()
        if problem and self._found:
            # A project with our name can belong to a colleague. Then this person needs an own one.
            self._setup.forget()
            self._tell("project", "working", "")
            self._tell("api", "waiting", "")
            try:
                self._tell("project", "done", "Using " + self._create())
            except Stop as e:
                self._tell("project", *e.args)
                raise Moved() from None
            self._tell("api", "working", "")
            problem = self._enable()
        if problem:
            self._list()
            raise Stop("choose", problem + " Try again, or choose another project.")
        return "The Firebase Crashlytics API is on. It can take a few minutes to start working."

    def _enable(self):
        """Why the API could not be turned on, or ""."""
        # A project that was just made can need a moment.
        for n in range(3):
            answer = self._setup.enable()
            if answer["state"] == "done":
                return ""
            if n < 2:
                time.sleep(PAUSE)
        return answer["message"]

    def _list(self):
        found = self._setup.projects().get("projects") or []
        with self._lock:
            self._state["projects"] = found
        return found
