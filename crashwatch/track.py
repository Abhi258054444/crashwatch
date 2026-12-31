"""Follows each crash that Solve fixed until it is clear whether it is gone, in the version that holds the fix."""
import copy
import datetime
import math
import re
import threading
import traceback

from . import mirror, store
from .analyze import build_of, hide_emails
from .firebase import Client, FirebaseError
from .solve import ENDED, FIXED

RELEASED_USERS = 20  # fewer are testers
FEWEST_USERS = 300  # people who just updated have hardly used the app
SURE_DAYS, WATCH_DAYS = 7, 90
HISTORY = datetime.timedelta(days=89)  # Firebase answers for 90 days
AGAIN = datetime.timedelta(hours=1)
INTERNAL = ("runs", "source", "typed", "absent", "where", "asked", "known", "turn", "early")  # not for the page
UTC = datetime.timezone.utc


class TrackError(Exception):
    pass


def _client(app):
    return Client(app["projectId"], app["appId"], store.load("setup", {}).get("quotaProject", ""))


def _time(text):
    return datetime.datetime.fromisoformat(text)


def _name(version):
    return version.split(" (")[0]


def _numbers(text):
    """2.23 and 2.23.0 are the same."""
    found = [int(n) for n in re.findall(r"\d+", text)]
    while found and not found[-1]:
        found.pop()
    return found


def is_release(version):
    """Test builds have letters in their name, like 171.0.debug or 171.0.qarelease."""
    return bool(re.fullmatch(r"[\d.]+( \([\d.]+\))?", version or ""))


def _from(platform, version, first):
    """True when `version` is `first` or a later one. Without both build numbers only the names are compared."""
    if "(" not in first or "(" not in version:
        return _numbers(_name(version)) >= _numbers(_name(first))
    return _place(platform, version) >= _place(platform, first)


def _place(platform, version):
    """Android build numbers always rise. iOS ones may restart, so the version name counts first there."""
    name, build = _numbers(_name(version)), _numbers(version[len(_name(version)):])
    return (name, build) if platform == "ios" or not build else (build, name)


def _same_name(platform, version, known):
    """The released builds of a version that was read from the code. The build number there can be lower than the store's, or missing."""
    return [v for v in known if _numbers(_name(v)) == _numbers(_name(version)) and (not build_of(version) and "(" not in version or _place(platform, v) >= _place(platform, version))]


def _full(platform, text, known):
    """The name that Firebase uses for a version that a person typed, or the text itself while it is not live."""
    same = [v for v in known if text in (v, _name(v), _name(v) + v[len(_name(v)):].strip()) or _name(v) == text + ".0"
            or platform != "ios" and v.endswith(" (%s)" % text)]
    return min(same, key=lambda v: _place(platform, v), default=text)


def _sound(entry):
    return isinstance(entry, dict) and all(isinstance(entry.get(k), str) for k in ("issue", "run", "commit", "state", "startedAt", "version"))


class Tracker:
    def __init__(self, clock, submit, client=_client, history=mirror.history):
        self._clock, self._submit, self._client, self._history = clock, submit, client, history
        self._lock, self._busy = threading.RLock(), set()

    # ---------- saved entries ----------
    def _saved(self):
        saved = store.load("fixes", {})
        return {app: {i: e for i, e in found.items() if _sound(e)} for app, found in saved.items() if isinstance(found, dict)} \
            if isinstance(saved, dict) else {}

    def _entry(self, app_id, issue):
        return self._saved().get(app_id, {}).get(issue)

    def _put(self, app_id, entry):
        saved = self._saved()
        saved.setdefault(app_id, {})[entry["issue"]] = entry
        store.save("fixes", saved)

    def take(self, app, record):
        """Follow the crashes that an ended run fixed. The same run is taken once, and an older one never comes back."""
        last = record.get("last") or {}
        if last.get("state") not in ENDED:
            return
        with self._lock:
            for result in last.get("results") or []:
                if result.get("result") not in FIXED or not result.get("commit"):
                    continue
                issue, old = result["issue"], self._entry(app["id"], result["issue"]) or {}
                if old.get("run") == record["name"] and old["commit"] != result["commit"]:  # the run was brought back and fixed it anew
                    self._put(app["id"], dict(old, commit=result["commit"], turn=old["turn"] + 1))
                if record["name"] in old.get("runs", []):
                    continue
                row = (record.get("rows") or {}).get(issue) or {}
                shown = {k: hide_emails(str(row.get(k) or "")) for k in ("place", "title", "subtitle", "uri")}
                self._put(app["id"], dict(
                    shown, issue=issue, run=record["name"], runs=old.get("runs", []) + [record["name"]], commit=result["commit"],
                    startedAt=record["startedAt"], source=record.get("from") or "", branch=last.get("branch") or record["name"],
                    state="not_found", version="", by="auto", typed="", mergedAt="", absent="", early=[], where="", unreadable=False,
                    before=None, asked=False, need=None, after=None, known=[], liveAt="", checkedAt="", triedAt="", problem="", done=False, turn=0))

    def versions(self, app_id):
        """The released versions of the app that are known from the checks, newest first."""
        with self._lock:
            lists = [e["known"][::-1] for e in self._saved().get(app_id, {}).values()]
        return max(lists, key=len, default=[])

    def list(self, app_id):
        with self._lock:
            found = sorted(self._saved().get(app_id, {}).values(), key=lambda e: e["startedAt"], reverse=True)
            return [dict({k: copy.deepcopy(v) for k, v in e.items() if k not in INTERNAL}, busy=(app_id, e["issue"]) in self._busy) for e in sorted(found, key=lambda e: e["state"] != "still")]

    def still(self, app_id):
        return sum(e["state"] == "still" for e in self.list(app_id))

    def set_version(self, app, issue, version):
        """A version typed by a person is never overwritten. An empty one goes back to finding it."""
        text = version.strip() if isinstance(version, str) else "x"
        if text and (len(text) > 40 or not is_release(text) or not _numbers(text)):
            raise TrackError("Type a version like 171.0.")
        with self._lock:
            entry = self._entry(app["id"], issue)
            if not entry:
                raise TrackError("This crash is not in the list any more. Reload the page.")
            entry.update(by="hand" if text else "auto", typed=text, version=text, state="waiting" if text or entry["mergedAt"] else "not_found",
                         after=None, liveAt="", checkedAt="", done=False, unreadable=False, problem="", turn=entry["turn"] + 1)
            self._put(app["id"], entry)
            self._busy.add((app["id"], issue))
        self._submit(self._check_all, app, [issue])

    # ---------- the daily check ----------
    def tick(self, apps):
        for app in apps:
            with self._lock:
                due = [e["issue"] for e in self._saved().get(app["id"], {}).values() if self._due(e) and (app["id"], e["issue"]) not in self._busy]
                self._busy.update((app["id"], issue) for issue in due)
            if due:
                self._submit(self._check_all, app, due)

    def _due(self, entry):
        now = self._clock()
        if entry["done"]:
            return False
        if entry["problem"]:
            return abs(now - _time(entry["triedAt"])) >= AGAIN
        return not entry["checkedAt"] or _time(entry["checkedAt"]).astimezone(now.tzinfo).date() != now.date()

    def _check_all(self, app, issues):
        for issue in issues:
            try:
                self._check(app, issue)
            except Exception:  # it could not be saved. The others go on, and this one is tried again.
                traceback.print_exc()
            finally:
                with self._lock:
                    self._busy.discard((app["id"], issue))

    def _check(self, app, issue):
        with self._lock:
            entry = self._entry(app["id"], issue)
        if not entry:
            return
        run, turn, now, problem = entry["run"], entry["turn"], self._clock(), ""
        new = copy.deepcopy(entry)
        try:
            self._look(app, new, now)
        except (FirebaseError, mirror.MirrorError) as e:
            problem = str(e)
        except Exception as e:
            traceback.print_exc()
            problem = "The check failed (%s)." % type(e).__name__
        if problem:  # what was known stays
            new = dict(entry, problem=problem, triedAt=now.isoformat())
        else:
            new.update(problem="", triedAt=now.isoformat(), checkedAt=now.isoformat())
        with self._lock:
            current = self._entry(app["id"], issue)
            if current and (current["run"], current["turn"]) == (run, turn):  # not solved again, and no other version typed meanwhile
                self._put(app["id"], new)

    def _look(self, app, entry, now):
        client, platform = self._client(app), app.get("platform")
        if not entry["asked"]:
            self._before(client, platform, entry, now)
        start, issue = now - HISTORY, entry["issue"]
        # Firebase's list of releases is not complete, so versions with any crash are added.
        known = {v for v in [*entry["known"], *client.releases(89), *client.crashing_versions(start, now)] if is_release(v)}
        entry["known"] = sorted(known, key=lambda v: _place(platform, v))[-50:]
        if entry["by"] == "auto" and not entry["liveAt"]:
            self._find_version(client, app, entry, known, now)
            if not entry["version"]:
                return
        if entry["by"] == "auto" and entry["mergedAt"]:  # testers can have had the version before the merge
            start = max(start, _time(entry["mergedAt"]))
            if start >= now:
                return
        crashes = client.versions(start, now, issue)
        known |= {v for v in crashes if is_release(v)}
        if entry["typed"]:
            entry["version"] = _full(platform, entry["typed"], known)
        elif entry["version"] not in known:
            entry["version"] = min(_same_name(platform, entry["version"], known), key=lambda v: _place(platform, v), default=entry["version"])
        # A build number that no user has can be wrong in the code, so then other names are compared without it.
        version, same = entry["version"], _same_name(platform, entry["version"], known)
        first = version if version in known else _name(version)
        later = [v for v in known | {version} if v == version or v in same or _numbers(_name(v)) != _numbers(_name(version)) and _from(platform, v, first)]
        counted = (entry["after"] or {}).get("versions", [])
        live = sorted((v for v in later if v in counted or self._users(client, start, now, v) >= RELEASED_USERS), key=lambda v: _place(platform, v))
        if not live:
            entry["state"] = "waiting"
            return
        entry["liveAt"] = entry["liveAt"] or now.isoformat()
        total, old = client.summary(start, now, live, issue), entry["after"] or {"crashes": 0, "users": 0, "all": 0, "seen": []}
        # Firebase forgets after 90 days, and a crash that was counted once has happened. So no number goes down.
        seen = dict(old["seen"])
        seen.update({v: max(crashes[v], seen.get(v, 0)) for v in live if crashes.get(v)})
        entry["after"] = {"versions": live, "crashes": max(total["crashes"], old["crashes"]), "users": max(total["users"], old["users"]),
                          "all": max(client.summary(start, now, live)["totalUsers"], old["all"]), "seen": sorted(map(list, seen.items()), key=lambda s: -s[1])}
        days = (now - _time(entry["liveAt"])).total_seconds() / 86400
        enough = entry["need"] and entry["after"]["all"] >= entry["need"]
        entry["state"] = "still" if entry["after"]["crashes"] else "gone" if enough and days >= SURE_DAYS else "so_far"
        entry["done"] = days >= WATCH_DAYS

    @staticmethod
    def _users(client, start, end, version):
        return client.summary(start, end, version)["totalUsers"] or 0

    def _before(self, client, platform, entry, now):
        """How often the crash was there before: in the version it was solved in, or else in the newest release that had it."""
        start, end = now - HISTORY, _time(entry["startedAt"])
        names = []
        if start < end:
            found = client.versions(start, end, entry["issue"])
            names = sorted((v for v in found if is_release(v)), key=lambda v: _place(platform, v), reverse=True)
            names.sort(key=lambda v: v != entry["source"])
        for name in names:
            everyone, mine = self._users(client, start, end, name), client.summary(start, end, name, entry["issue"])
            if everyone >= RELEASED_USERS and mine["users"]:
                entry["before"] = {"version": name, "crashes": mine["crashes"], "users": mine["users"], "all": everyone}
                entry["need"] = max(FEWEST_USERS, math.ceil(3 * everyone / mine["users"]))
                break
        entry["asked"] = True

    def _find_version(self, client, app, entry, known, now):
        if not app.get("folder"):
            return
        where = app["folder"] + "\n" + (app.get("branch") or "master")
        if entry["where"] != where:  # what another branch had says nothing about this one
            entry.update(where=where, absent="", mergedAt="", early=[])
        found = self._history(app, entry["commit"], entry["startedAt"])
        if not found["merged"]:
            entry.update(state="not_found", version="", mergedAt="", early=[], unreadable=False)
            if found["fresh"]:
                entry["absent"] = now.astimezone(UTC).isoformat()
            return
        # A fast-forward keeps the date of the commit, so the last look without the fix can be the better one.
        entry["mergedAt"] = entry["mergedAt"] or max(filter(None, (found["date"], entry["absent"])), key=_time)
        names = [v["name"] + (" (%s)" % v["code"] if v["code"] else "") for v in found["versions"] if v["name"]]
        entry.update(state="waiting", unreadable=not names)
        if entry["version"] not in names:  # one that was found stays, also when Firebase corrects the users of that day
            entry["version"] = next((v for v in names if not self._was_live(client, app, entry, v, known, now)), "")

    def _was_live(self, client, app, entry, version, known, now):
        """Whether app users had this version already when the fix was merged. Then it cannot hold the fix, also not later on."""
        platform, start, end = app.get("platform"), now - HISTORY, _time(entry["mergedAt"])
        builds = [version] + [v for v in _same_name(platform, version, known) if v != version]
        before = entry["before"] and entry["before"]["version"]
        if version in entry["early"] or before and (before in builds or _from(platform, before, version) and _from(platform, before, _name(version))):
            return True
        # Merged longer ago than Firebase remembers: what is live now may have been live then.
        if any(self._users(client, start, end if start < end else now, v) >= RELEASED_USERS for v in builds):
            entry["early"].append(version)
            return True
        return False
