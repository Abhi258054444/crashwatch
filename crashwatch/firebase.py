"""Reads Crashlytics data. Only GET requests are made."""
import datetime
import json
import os
import shutil
import subprocess
import threading
import urllib.error
import urllib.parse
import urllib.request

from . import tools

BASE = "https://firebasecrashlytics.googleapis.com/v1alpha/projects/%s/apps/%s/"
MESSAGES = {
    "offline": "Could not reach Firebase. Check the internet connection.",
    "signin": "Google sign-in has expired or is missing. Sign in again in Setup.",
    "access": "This Google account cannot read Crashlytics for this app, or cannot use the chosen API project.",
    "api_off": "The Firebase Crashlytics API is turned off in the chosen API project.",
    "other": "CrashWatch could not get data from Firebase.",
}


class FirebaseError(Exception):
    def __init__(self, kind, detail=""):
        super().__init__((MESSAGES[kind] + " " + detail).strip())
        self.kind = kind


def environment(**more):
    """macOS starts background programs with a short PATH. Tools such as gcloud then find an old Python and fail."""
    extra = ["/opt/homebrew/bin", "/usr/local/bin", os.path.expanduser("~/google-cloud-sdk/bin"), os.path.expanduser("~/.local/bin")]
    own = tools.folder()
    if own:
        # It is there only because this Mac had no Google Cloud CLI that works.
        extra.insert(0, os.path.join(own, "google-cloud-sdk", "bin"))
        more = dict({"CLOUDSDK_PYTHON": os.path.join(own, "python", "bin", "python3"), "CLOUDSDK_COMPONENT_MANAGER_DISABLE_UPDATE_CHECK": "1"}, **more)
    now = [p for p in os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin").split(os.pathsep) if p and p not in extra]
    return dict(os.environ, PATH=os.pathsep.join(extra + now), **more)


def tool(name):
    return shutil.which(name, path=environment()["PATH"])


def offline(words):
    """gcloud's words when it could not reach Google."""
    return "onnection" in words or "resolve" in words


def gcloud_token():
    exe = tool("gcloud")
    if not exe:
        raise FirebaseError("signin", "Google Cloud CLI is not installed.")
    try:
        r = subprocess.run([exe, "auth", "print-access-token", "--quiet"], capture_output=True, text=True,
                           timeout=45, stdin=subprocess.DEVNULL, env=environment())
    except subprocess.TimeoutExpired:
        raise FirebaseError("offline") from None
    if r.returncode or not r.stdout.strip():
        if "failed to load" in r.stderr or "CLOUDSDK_PYTHON" in r.stderr:
            raise FirebaseError("other", "Google Cloud CLI could not start. It needs Python 3.10 or newer.")
        raise FirebaseError("offline" if offline(r.stderr) else "signin")
    return r.stdout.strip()


def stamp(t):
    return t.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _int(v):
    return int(v or 0)


class Client:
    def __init__(self, project_id, app_id, quota_project, token=gcloud_token, opener=urllib.request.urlopen):
        self._base = BASE % (urllib.parse.quote(project_id, safe=""), urllib.parse.quote(app_id, safe=":"))
        self._quota, self._ask_token, self._open = quota_project, token, opener
        self._token, self._lock = "", threading.Lock()

    def _get(self, path, query):
        with self._lock:
            self._token = token = self._token or self._ask_token()
        request = urllib.request.Request(self._base + path + "?" + urllib.parse.urlencode(query), headers={
            "Authorization": "Bearer " + token, "X-Goog-User-Project": self._quota})
        try:
            with self._open(request, timeout=30) as reply:
                return json.loads(reply.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            kind = "other"
            if e.code == 401:
                kind = "signin"
            elif e.code == 403:
                kind = "api_off" if "SERVICE_DISABLED" in body else "access"
            raise FirebaseError(kind, "(HTTP %d)" % e.code) from None
        except OSError:
            raise FirebaseError("offline") from None
        except ValueError:
            raise FirebaseError("other", "(unreadable reply)") from None

    @staticmethod
    def _filters(start, end, version, issue=None):
        """`version` is one version or a list of them. Of a list, every user counts once."""
        q = [("filter.interval.startTime", stamp(start)), ("filter.interval.endTime", stamp(end)),
             ("filter.issue.errorTypes", "FATAL")]
        names = [version] if isinstance(version, str) else version or []
        return q + [("filter.version.displayNames", name) for name in names if name] + ([("filter.issue.id", issue)] if issue else [])

    def summary(self, start, end, version=None, issue=None):
        groups = self._get("reports/appSummary", self._filters(start, end, version, issue)).get("groups") or [{}]
        m = (groups[0].get("metrics") or [{}])[0]
        return {"crashes": _int(m.get("eventsCount")), "users": _int(m.get("impactedUsersCount")),
                "totalUsers": _int(m.get("totalUsersCount")), "crashFreeUsers": m.get("crashFreeUsersPercentage"),
                "crashFreeSessions": m.get("crashFreeSessionsPercentage")}

    def console_users(self, start, end, version, total):
        """Affected users as the Firebase console counts them: once for each Android phone model.

        The report lists the 100 models with the most crashes. When the last of them has one crash, every model
        after it has one crash too, and so one user. If that is not known, Firebase's own estimate is kept.
        """
        try:
            groups = self._get("reports/topAndroidDevices", self._filters(start, end, version) + [("pageSize", "100")]).get("groups") or []
        except FirebaseError:
            return total["users"]
        counts = [(_int(m.get("eventsCount")), _int(m.get("impactedUsersCount"))) for m in ((g.get("metrics") or [{}])[0] for g in groups)]
        users, rest = sum(u for _, u in counts), total["crashes"] - sum(c for c, _ in counts)
        if not counts or rest < 0 or rest and min(c for c, _ in counts) > 1:
            return total["users"]
        return users + rest

    def releases(self, days=7):
        end = datetime.datetime.now(datetime.timezone.utc)
        more = [("pageSize", "100")] if days != 7 else []
        reply = self._get("reports/releaseVersions", self._filters(end - datetime.timedelta(days=days), end, None) + more)
        return [g["version"]["displayName"] for g in reply.get("groups", []) if g.get("version", {}).get("displayName")]

    def busiest(self):
        """The released version with the most users in the last 7 days. On iOS the newest one can have very few."""
        end = datetime.datetime.now(datetime.timezone.utc)
        reply = self._get("reports/releaseVersions", self._filters(end - datetime.timedelta(days=7), end, None))
        found = [(_int((g.get("metrics") or [{}])[0].get("totalUsersCount")), g.get("version", {}).get("displayName") or "") for g in reply.get("groups", [])]
        return max((f for f in found if f[1] and ".debug" not in f[1]), key=lambda f: f[0], default=(0, ""))[1]

    def crashing_versions(self, start, end):
        """Every version with a crash, also old ones that are no longer listed as a release."""
        reply = self._get("reports/topVersions", self._filters(start, end, None) + [("pageSize", "100")])
        return [g["version"]["displayName"] for g in reply.get("groups", [])
                if g.get("version", {}).get("displayName") and _int((g.get("metrics") or [{}])[0].get("eventsCount"))]

    def versions(self, start, end, issue):
        """The versions in which this crash happened, with the number of crashes."""
        reply = self._get("reports/topVersions", self._filters(start, end, None, issue) + [("pageSize", "100")])
        found = {g.get("version", {}).get("displayName"): _int((g.get("metrics") or [{}])[0].get("eventsCount")) for g in reply.get("groups", [])}
        return {name: crashes for name, crashes in found.items() if name and crashes}

    def issues(self, start, end, version=None):
        reply = self._get("reports/topIssues", self._filters(start, end, version) + [("pageSize", "100")])
        out = []
        for g in reply.get("groups", []):
            issue, m = g.get("issue", {}), (g.get("metrics") or [{}])[0]
            out.append({"id": issue.get("id", ""), "title": issue.get("title", ""), "subtitle": issue.get("subtitle", ""),
                        "uri": issue.get("uri", ""), "firstVersion": issue.get("firstSeenVersion", ""),
                        "lastVersion": issue.get("lastSeenVersion", ""),
                        "signals": [s.get("signal", "").replace("SIGNAL_", "") for s in issue.get("signals", [])],
                        "users": _int(m.get("impactedUsersCount")), "crashes": _int(m.get("eventsCount"))})
        return [i for i in out if i["id"]]

    def events(self, issue_id, version=None, start=None, end=None, count=10):
        """The latest crashes of one issue, newest first. Without dates Firebase looks at the last 7 days only."""
        q = [("filter.issue.id", issue_id), ("pageSize", str(count))]
        if start:
            q += self._filters(start, end, version)
        elif version:
            q.append(("filter.version.displayNames", version))
        return self._get("events", q).get("events") or []
