"""Checks this Mac's setup and says how to fix what is missing. It changes nothing, and what it prints can be shared."""
import collections
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

from . import analyze, firebase, mirror, server, store, yok

# Seconds for each of the two rounds of checks. A program gets a little less, so that it is stopped before its round ends.
LIMIT = 30
REPORT, SOLVE = "Daily report", "Solve (optional)"
ICONS = {"ok": "✅", "bad": "❌", "warn": "⚠️ ", "unknown": "❔"}
# yok checks these in the project folder. Its check of Claude Code is the same as ours.
IN_PROJECT, OURS = ("git-repo", "yok-gitignored"), ("claude", "orchestrate-config")
CRASHLYTICS = {
    "signin": "open Setup in CrashWatch and click Set up everything",
    "access": "sign in with a Google account that can see this app in Firebase, or choose another Google project in Setup",
    "api_off": "open Setup in CrashWatch and click Turn on the API",
    "offline": "check the internet connection, then run crashwatch doctor again",
    "other": "wait a few minutes, then run crashwatch doctor again",
}
UNKNOWN_APP = "check the Firebase project and the Firebase App ID of this app in Setup"

Item = collections.namedtuple("Item", "part state text fix", defaults=("",))


class Damaged(Exception):
    pass


def main():
    items = checks()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(show(items), flush=True)
    return int(any(i.part != SOLVE and i.state in ("bad", "unknown") for i in items))


def checks():
    apps, damaged = _saved("apps", list)
    google = _round([(REPORT, "The page", _page), (REPORT, "Google sign-in", _google), (REPORT, "Claude Code", _claude)])
    signed_in = not any(i.state != "ok" for i in google if "Google" in i.text)
    if not apps:
        google.append(damaged or Item(REPORT, "bad", "No app is added yet.", "open %s and click Add an app" % _url()))

    jobs, folders = [], []
    for app in apps:
        app = app if isinstance(app, dict) else {}
        name = "%s (%s)" % (app.get("name") or "App", "iOS" if app.get("platform") == "ios" else "Android")
        if not app.get("projectId") or not app.get("appId") or not isinstance(app.get("folder") or "", str):
            google.append(Item(name, "bad", "Its saved details are not complete.", "open Setup in CrashWatch and save the app again"))
            continue
        jobs.append((name, "Crashlytics", lambda app=app, name=name: _crashlytics(app, name, signed_in)))
        jobs.append((name, "The code folder", lambda app=app, name=name: _code(app, name)))
        if app.get("folder") and os.path.isdir(app["folder"]):
            folders.append((app, name))
    if not firebase.tool("yok"):
        jobs.append((SOLVE, "yok", lambda: [Item(SOLVE, "warn", "yok is not installed. Only Solve needs it.", "see https://github.com/vertexcover-io/yok#installation")]))
    else:
        if any(app.get("platform") != "ios" for app, _ in folders):
            jobs.append((SOLVE, "The Android tools", _android))
        for app, name in folders or [({"folder": os.path.expanduser("~")}, "")]:
            jobs.append((SOLVE, "What yok needs", lambda app=app, name=name: _yok(app["folder"], name)))
    # Two apps get the same answer about this Mac. It is shown once.
    return list(dict.fromkeys(google + _round(jobs)))


def show(items):
    lines = []
    parts = [REPORT, SOLVE] + [i.part for i in items]
    for part in dict.fromkeys(parts):
        lines.append(part)
        for i in (i for i in items if i.part == part):
            lines.append("  %s %s" % (ICONS[i.state], i.text))
            if i.fix:
                lines.append("     Fix: " + i.fix)
        lines.append("")
    # An app's own problem with Solve is a warning, so the state tells which of the two it belongs to.
    solve = [i for i in items if i.part == SOLVE or i.state == "warn"]
    lines.append(_verdict("The daily report", [i for i in items if i not in solve]) + " " + _verdict("Solve", solve))
    return _shareable("\n".join(lines))


def _verdict(name, items):
    fixes = sum(i.state in ("bad", "warn") for i in items)
    if fixes:
        return "%s needs %d fix%s." % (name, fixes, "" if fixes == 1 else "es")
    return name + (" could not be fully checked." if any(i.state == "unknown" for i in items) else " is ready.")


def _shareable(text):
    text = re.sub(r"ya29\.\S+", "(token)", analyze.hide_emails(text))
    return text.replace(os.path.expanduser("~"), "~")


def _round(jobs):
    """Runs the checks at the same time. One that fails or hangs gives one line and stops no other."""
    found = [None] * len(jobs)

    def run(n, part, what, job):
        try:
            found[n] = job()
        except subprocess.TimeoutExpired:
            pass
        except Exception:  # Its words may hold private things, so they are not shown.
            found[n] = [Item(part, "unknown", what + " could not be checked.")]

    threads = [threading.Thread(target=run, args=(n,) + job, daemon=True) for n, job in enumerate(jobs)]
    for t in threads:
        t.start()
    end = time.monotonic() + LIMIT
    for t in threads:
        t.join(max(0, end - time.monotonic()))
    return [i for n, (part, what, _) in enumerate(jobs) for i in found[n] or [Item(part, "unknown", what + " could not be checked. It took too long.")]]


def _run(*command, env=None):
    return subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=LIMIT * 0.8, stdin=subprocess.DEVNULL, env=env or firebase.environment())


def _saved(name, kind):
    """Saved data without store.load, which creates the data folder and moves a damaged file."""
    try:
        with open(os.path.join(store.place(), name + ".json"), encoding="utf-8") as f:
            value = json.load(f)
    except FileNotFoundError:
        return kind(), None
    except (OSError, ValueError):
        value = None
    return (value, None) if isinstance(value, kind) else (kind(), _damaged(name))


def _damaged(name):
    return Item(REPORT, "bad", "The saved file %s.json is damaged or cannot be read." % name, "move %s away, then do the setup again" % os.path.join(store.place(), name + ".json"))


def _url():
    return "http://127.0.0.1:%d/" % server.PORT


def _button():
    return "open %s and click Set up everything in Setup" % _url()


def _page():
    other = [Item(REPORT, "bad", "Another program uses port %d." % server.PORT, "stop that program, then run crashwatch update")]
    try:
        # Without a proxy: this address is on this Mac.
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(_url(), timeout=5) as reply:
            ours = b"crashwatch-token" in reply.read(100000)
        items = [Item(REPORT, "ok", "CrashWatch is running.")] if ours else other
    except (urllib.error.HTTPError, http.client.HTTPException):
        items = other
    except OSError:
        items = [Item(REPORT, "bad", "CrashWatch is not running.", "crashwatch update")]
    if os.path.exists(os.path.expanduser("~/Library/LaunchAgents/com.crashwatch.app.plist")):
        return items + [Item(REPORT, "ok", "It starts at login.")]
    return items + [Item(REPORT, "bad", "CrashWatch does not start at login.", "crashwatch update")]


def _google():
    items, exe = [], firebase.tool("gcloud")
    if not exe:
        items.append(Item(REPORT, "bad", "Google Cloud CLI is not installed.", _button()))
    else:
        items.append(Item(REPORT, "ok", "Google Cloud CLI is installed."))
        r = _run(exe, "auth", "list", "--filter=status:ACTIVE", "--format=value(account)", "--quiet")
        token = _run(exe, "auth", "print-access-token", "--quiet") if not r.returncode and r.stdout.strip() else None
        # The list also shows a sign-in that has expired. Only whether there is a token counts, it is not kept.
        items.append(Item(REPORT, "unknown", "Google cannot be reached. Check the internet connection.") if token and token.returncode and firebase.offline(token.stderr) else
                     Item(REPORT, "bad", "The Google sign-in has expired.", _button()) if token and token.returncode else
                     Item(REPORT, "bad", "Google Cloud CLI could not start. It needs Python 3.10 or newer.", _button()) if r.returncode and ("failed to load" in r.stderr or "CLOUDSDK_PYTHON" in r.stderr) else
                     Item(REPORT, "unknown", "The Google sign-in could not be checked.", _button()) if r.returncode else
                     Item(REPORT, "ok", "Signed in to Google.") if r.stdout.strip() else Item(REPORT, "bad", "Not signed in to Google.", _button()))
    setup, damaged = _saved("setup", dict)
    return items + [damaged or (Item(REPORT, "ok", "A Google project for the API is chosen.") if setup.get("quotaProject") else
                                Item(REPORT, "bad", "No Google project for the API is chosen.", _button()))]


def _claude():
    exe = firebase.tool("claude")
    if not exe:
        return [Item(REPORT, "bad", "Claude Code is not installed. Without it, crashes have no reasons.", "install it from https://claude.com/claude-code")]
    installed = Item(REPORT, "ok", "Claude Code is installed.")
    try:
        # This asks only for the sign-in. It does not use the person's Claude plan.
        signed_in = json.loads(_run(exe, "auth", "status", "--json").stdout)["loggedIn"]
    except (ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        return [installed, Item(REPORT, "unknown", "The Claude sign-in could not be checked.")]
    return [installed, Item(REPORT, "ok", "Signed in to Claude.") if signed_in else Item(REPORT, "bad", "Not signed in to Claude.", "claude auth login")]


def _crashlytics(app, name, signed_in):
    if not signed_in:
        return [Item(name, "unknown", "Crashlytics was not checked. Fix the Google setup above first.")]
    try:
        firebase.Client(app["projectId"], app["appId"], _saved("setup", dict)[0].get("quotaProject", "")).releases()
    except firebase.FirebaseError as e:
        return [Item(name, "bad", "Crashlytics cannot be read.", UNKNOWN_APP if "HTTP 404" in str(e) else CRASHLYTICS[e.kind])]
    return [Item(name, "ok", "Crashlytics can be read.")]


def _code(app, name):
    folder, branch = app.get("folder"), app.get("branch") or "master"
    if not folder:
        return [Item(name, "ok", "No code folder. Crashes are listed, without Solve.")]
    if not os.path.isdir(folder):
        return [Item(name, "bad", "The code folder is not there any more.", "open Setup in CrashWatch and choose the folder again")]
    branches = mirror.branches(folder)
    if not branches:
        return [Item(name, "bad", "The code folder has no git branches.", "open Setup in CrashWatch and choose the project's main folder")]
    if branch not in branches:
        return [Item(name, "bad", "The code folder has no branch %s." % branch, "open Setup in CrashWatch and choose another branch, or run git fetch in the folder")]
    items = [Item(name, "ok", "The code folder and its branch %s are there." % branch)]
    if firebase.tool("yok") and yok.ready(folder):
        items.append(Item(name, "warn", "The project has no yok settings.", "run yok init in the project folder"))
    return items


def _android():
    env = yok._environment()
    missing = [n for n in ("adb", "emulator") if not shutil.which(n, path=env["PATH"])]
    items = [Item(SOLVE, "warn", "The Android tools are missing: %s." % ", ".join(missing), "install them in Android Studio > Settings > Android SDK > SDK Tools") if missing else
             Item(SOLVE, "ok", "The Android tools are installed.")]
    items.append(Item(SOLVE, "ok", "Java is installed.") if env.get("JAVA_HOME") or yok._java() else
                 Item(SOLVE, "warn", "Java 17 is not installed.", "brew install --cask temurin@17"))
    if "emulator" not in missing:
        try:
            r = _run(shutil.which("emulator", path=env["PATH"]), "-list-avds", env=env)
        except subprocess.TimeoutExpired:
            r = None
        if r is None or r.returncode:
            items.append(Item(SOLVE, "unknown", "The emulators could not be listed."))
        # The emulator also prints lines about itself. A name has no spaces.
        elif re.search(r"^[\w.-]+$", r.stdout, re.M):
            items.append(Item(SOLVE, "ok", "An Android emulator is there."))
        else:
            items.append(Item(SOLVE, "warn", "There is no Android emulator, so QA cannot run.", "make one in Android Studio > Device Manager"))
    return items


def _yok(folder, name):
    items = [Item(SOLVE, "ok", "yok is installed.")]
    try:
        found = yok.check(folder, LIMIT * 0.8)
    except yok.YokError as e:
        # Without its plugin for Claude, yok says only which command installs it.
        told = re.search(r"run: (yok plugin install[\w -]*)", str(e))
        if told:
            return items + [Item(SOLVE, "warn", "yok's plugin is not installed.", told.group(1).strip())]
        return items + [Item(SOLVE, "unknown", "What yok needs could not be checked.")]
    for r in found:
        if r.get("status") != "ok" and not r.get("optional") and r["name"] not in OURS and (name or r["name"] not in IN_PROJECT):
            fixes = [str(f) for f in r.get("fix") or [] if not re.match(r"(apt|dnf) |on Linux", str(f))]
            items.append(Item(name if r["name"] in IN_PROJECT else SOLVE, "warn", "yok needs this: %s." % r["name"], fixes[0] if fixes else "run yok doctor in the project folder"))
    return items
