"""Runs the daily check, refreshes and Claude analysis in the background."""
import datetime
import hashlib
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor

from . import analyze, message, mirror, report, solve, store, track
from .firebase import Client, FirebaseError

START_HOUR, TICK_SECONDS, AUTOMATIC, JOIN_SECONDS = 6, 120, 15, 180
RETRY = datetime.timedelta(minutes=15)
# What the list for Solve shows of a crash. Reports saved by an older CrashWatch lack some of it.
LISTED = {"id": "", "place": "Unknown place", "title": "", "subtitle": "", "kind": "", "origin": "", "label": "", "priority": "", "uri": "",
          "version": "", "firstVersion": "", "lastVersion": "", "users": 0, "crashes": 0}


def fetch_report(app, choice, period="7d"):
    client = Client(app["projectId"], app["appId"], store.load("setup", {}).get("quotaProject", ""))
    return report.build(app, client, choice, period=period)


def fetch_short(app, choice, period):
    return report.short(app, Client(app["projectId"], app["appId"], store.load("setup", {}).get("quotaProject", "")), choice, period)


def ask_claude(app, row, info):
    return analyze.reason(app, row, row["event"], info)


def _name(choice, period):
    return choice if period == "7d" else choice + "|" + period


def _view_file(app_id):
    return "view-" + hashlib.sha256(app_id.encode()).hexdigest()[:12]


def main_choice(app):
    """The version to look at first. On iOS the newest release can have only a few users for weeks."""
    return "busiest" if (app or {}).get("platform") == "ios" else "latest"


class Service:
    def __init__(self, clock, open_page, build=fetch_report, reason=ask_claude, update_code=mirror.update, short=fetch_short,
                 solver=solve.Solver, tracker=track.Tracker):
        self._events = solve.fetch_events
        self._clock, self._open, self._build, self._reason, self._update_code = clock, open_page, build, reason, update_code
        self._short = short
        self._lock = threading.RLock()
        self._idle = threading.Condition(self._lock)
        self._running, self._errors, self._pending, self._failed, self._retry_at = {}, {}, set(), {}, {}
        self._code, self._code_locks, self._snippets, self._jobs = {}, {}, {}, 0
        self._pool, self._prepare, self._fetch = ThreadPoolExecutor(2), ThreadPoolExecutor(2), ThreadPoolExecutor(4)
        self._solving = ThreadPoolExecutor(4)  # its own, because yok may need minutes to start a run
        self._solver = solver(clock, submit=lambda job, *args: self._submit(self._solving, job, *args))
        self._following = ThreadPoolExecutor(1)  # its own, because reading a branch's history can take half a minute
        self._solver.on_end = self._ended
        self._tracker = tracker(clock, submit=lambda job, *args: self._submit(self._following, job, *args))
        self._starting = []
        self._stopped = threading.Event()

    # ---------- daily check ----------
    def run(self):
        for app in self.apps():
            self._submit(self._prepare, self._explain_report, app, self.choice(app["id"]))
        while not self._stopped.is_set():
            try:
                self.tick()
            except Exception:
                traceback.print_exc()
            self._stopped.wait(TICK_SECONDS)

    def stop(self):
        self._stopped.set()
        self._pool.shutdown(wait=False)
        self._prepare.shutdown(wait=False)
        self._fetch.shutdown(wait=False)
        self._solving.shutdown(wait=False)
        self._following.shutdown(wait=False)

    def tick(self):
        try:
            self._solver.tick()
        except Exception:  # the daily check goes on without it
            traceback.print_exc()
        now = self._clock()
        if now.hour < START_HOUR:
            return
        today = now.date().isoformat()
        days = store.load("days", {"opened": "", "done": {}})
        show = False
        for app in self.apps():
            key = app["id"]
            if days["done"].get(key) == today:
                show = True
                continue
            if self._retry_at.get(key) and now < self._retry_at[key]:
                continue
            main = main_choice(app)
            error = self.refresh(key, main, remember=False)
            if not error:
                store.update("days", {"opened": "", "done": {}}, lambda d: d["done"].__setitem__(key, today))
                show = True
                if self.choice(key) != main:
                    self.refresh(key)
                if self.message_choice(app) not in (main, self.choice(key)):
                    self.refresh(key, self.message_choice(app), remember=False)
            elif error["kind"] != "offline":
                self._retry_at[key] = now + RETRY
                show = True
        if show and days["opened"] != today:
            if self._open() is not False:
                store.update("days", {"opened": "", "done": {}}, lambda d: d.__setitem__("opened", today))
        try:
            for app in self.apps():
                self._take(app)
            self._tracker.tick(self.apps())
        except Exception:
            traceback.print_exc()

    # ---------- reports ----------
    def apps(self):
        return store.load("apps", [])

    def app(self, app_id):
        return next((a for a in self.apps() if a["id"] == app_id), None)

    def choice(self, app_id):
        return store.load("choices", {}).get(app_id) or main_choice(self.app(app_id))

    def period(self, app_id):
        """The period of the app's own page. Like in the message, another one counts for today only."""
        chosen = store.load("view", {}).get(app_id) or {}
        return chosen["name"] if chosen.get("date") == self._clock().date().isoformat() else "7d"

    def view_period(self, app_id, period):
        if period in report.PERIODS:
            store.update("view", {}, lambda v: v.__setitem__(app_id, {"date": self._clock().date().isoformat(), "name": period}))
            self.start(app_id, None, period)

    def _saved(self, app_id, choice, period="7d"):
        """The dashboard needs only 7-day reports, so the larger ones are kept in a file for each app."""
        if period == "7d":
            return store.load("reports", {}).get(app_id, {}).get(choice)
        return store.load(_view_file(app_id), {}).get(_name(choice, period))

    def _save(self, app_id, choice, period, result):
        if period == "7d":
            return store.update("reports", {}, lambda r: r.setdefault(app_id, {}).__setitem__(choice, result))

        def put(views):
            views.pop(_name(choice, period), None)
            views[_name(choice, period)] = result
            for old in list(views)[:-4]:
                del views[old]

        store.update(_view_file(app_id), {}, put)

    def start(self, app_id, choice=None, period="7d"):
        """Fetch in the background, so the page can show at once what is loading."""
        if choice:
            store.update("choices", {}, lambda c: c.__setitem__(app_id, choice))
        choice = choice or self.choice(app_id)
        self._start(app_id, choice, period)
        if period != "7d" and not self._saved(app_id, choice):
            self._start(app_id, choice)  # the dashboard shows this version too

    def _start(self, app_id, choice, period="7d", remember=True):
        key = (app_id, _name(choice, period))
        with self._lock:
            self._starting.append(key)

        def work():
            try:
                self.refresh(app_id, choice, remember=remember, choose=False, period=period)  # already saved above; the user may have switched again since
            finally:
                with self._lock:
                    self._starting.remove(key)

        self._submit(self._fetch, work)

    def refresh(self, app_id, choice=None, remember=True, choose=True, period="7d"):
        """Fetch one report. Returns an error dict or None. A second call for the same report joins the first."""
        app = self.app(app_id)
        if not app:
            return {"kind": "other", "text": "This app is no longer added."}
        if choice and remember and choose:
            store.update("choices", {}, lambda c: c.__setitem__(app_id, choice))
        wanted = choice = choice or self.choice(app_id)
        key = (app_id, _name(choice, period))
        with self._lock:
            waiting = self._running.get(key)
            if not waiting:
                self._running[key] = done = threading.Event()
        if waiting:
            if not waiting.wait(JOIN_SECONDS):
                return {"kind": "other", "text": "Firebase is taking a long time to answer."}
            return self._errors.get(key)
        error, picked = None, []
        try:
            result = self._build(app, choice) if period == "7d" else self._build(app, choice, period)
            self._save(app_id, choice, period, result)
            if result["choice"] != choice and remember:
                self._save(app_id, result["choice"], period, result)
                store.update("choices", {}, lambda c: c.get(app_id) == wanted and c.__setitem__(app_id, result["choice"]))
                choice = result["choice"]
        except FirebaseError as e:
            error = {"kind": e.kind, "text": str(e)}
        except Exception as e:
            traceback.print_exc()
            error = {"kind": "other", "text": "Something went wrong while building the report (%s)." % type(e).__name__}
        finally:
            with self._lock:
                self._errors[key] = error
                if not error and period == "7d":  # older crashes are explained when the user asks
                    picked = self._mark(app_id, self._rows(app_id, choice)[:AUTOMATIC])
                del self._running[key]
                done.set()
        if not error:
            self._submit(self._prepare, self._explain, app, picked)
        return error

    def _rows(self, app_id, choice, period="7d"):
        return (self._saved(app_id, choice, period) or {}).get("rows", [])

    # ---------- reasons ----------
    def _mark(self, app_id, rows, again=False):
        """Reserve crashes that need an answer, so each one is asked about once."""
        picked = []
        if (self.app(app_id) or {}).get("folder") == "":
            self._code[app_id] = {"none": True}  # added without its code, so there is nothing to explain from
            return picked
        with self._lock:
            for row in rows:
                key = (app_id, row["id"], row["version"])
                if key not in self._pending and (again or not analyze.cached(app_id, row["id"], row["version"])):
                    self._failed.pop(key, None)
                    self._pending.add(key)
                    picked.append(dict(row, again=True) if again else row)
        return picked

    def _explain_report(self, app, choice):
        self._explain(app, self._mark(app["id"], self._rows(app["id"], choice)[:AUTOMATIC]))

    def explain(self, app_id, issue_id, again=False):
        app = self.app(app_id)
        rows = [r for r in self._rows(app_id, self.choice(app_id), self.period(app_id)) if r["id"] == issue_id]
        if app and rows:
            self._submit(self._prepare, self._explain, app, self._mark(app_id, rows, again))

    def _explain(self, app, rows):
        """Prepare the code, then ask about rows that _mark reserved."""
        if app.get("folder") == "":
            return
        lock = self._code_locks.setdefault(app["id"], threading.Lock())
        with lock:
            try:
                info, problem = self._update_code(app), None
            except mirror.MirrorError as e:
                info, problem = None, str(e)
            except Exception as e:
                traceback.print_exc()
                info, problem = None, "The code could not be read (%s)." % type(e).__name__
            self._code[app["id"]] = info or {"error": problem}
        for row in rows:
            key = (app["id"], row["id"], row["version"])
            with self._lock:
                if problem:
                    self._failed[key] = problem
                    self._pending.discard(key)
                    continue
            self._submit(self._pool, self._ask, app, row, info, key)

    def _ask(self, app, row, info, key):
        problem = None
        try:
            self._reason(app, row, info)
        except analyze.AnalysisError as e:
            problem = str(e)
        except Exception as e:
            traceback.print_exc()
            problem = "The analysis failed (%s)." % type(e).__name__
        with self._lock:
            if problem:
                self._failed[key] = problem
            else:
                self._failed.pop(key, None)
            self._pending.discard(key)

    def _why(self, key, pending, failed):
        """What a page shows as the reason of a crash. The key is its app, issue and version."""
        reason = analyze.cached(*key)
        state = "analyzing" if key in pending else "ready" if reason else "failed" if key in failed else "none"
        return {"reason": reason, "reasonState": state, "reasonProblem": failed.get(key)}

    def _submit(self, pool, job, *args):
        def work():
            try:
                job(*args)
            except Exception:
                traceback.print_exc()
            finally:
                with self._idle:
                    self._jobs -= 1
                    self._idle.notify_all()
        with self._lock:
            self._jobs += 1
        try:
            pool.submit(work)
        except RuntimeError:
            with self._lock:
                self._jobs -= 1

    def wait_idle(self, timeout=10):
        with self._idle:
            return self._idle.wait_for(lambda: self._jobs == 0, timeout)

    # ---------- message for the manager ----------
    def message_choice(self, app):
        return store.load("message", {}).get("choices", {}).get(app["id"]) or main_choice(app)

    def message_version(self, app_id, choice):
        """Another version for the message only. The rest of the page keeps its own."""
        store.update("message", {}, lambda m: m.setdefault("choices", {}).__setitem__(app_id, choice))
        self._start_message(app_id, choice)

    def _period(self):
        """Another period counts for today only, so tomorrow's message is about the last 7 days again."""
        chosen = store.load("message", {}).get("period") or {}
        return chosen["name"] if chosen.get("date") == self._clock().date().isoformat() else "7d"

    def message_period(self, period):
        if period in message.PERIODS:
            store.update("message", {}, lambda m: m.__setitem__("period", {"date": self._clock().date().isoformat(), "name": period}))
            self.refresh_message()

    def _message_key(self, app_id, choice):
        period = self._period()
        return (app_id, choice) if period == "7d" else (app_id, choice, period)

    def _message_report(self, app):
        """The full report has the crash list of 7 days. Other periods are fetched and saved separately."""
        key = self._message_key(app["id"], self.message_choice(app))
        if len(key) == 2:
            return store.load("reports", {}).get(key[0], {}).get(key[1])
        return store.load("periods", {}).get(key[0], {}).get("%s|%s" % key[1:])

    def _start_message(self, app_id, choice):
        key = self._message_key(app_id, choice)
        with self._lock:
            if key in self._running or key in self._starting:
                return
        if len(key) == 2:
            return self._start(app_id, choice, remember=False)
        with self._lock:
            self._starting.append(key)
        self._submit(self._fetch, self._fetch_short, key)

    def _fetch_short(self, key):
        error = None
        try:
            result = self._short(self.app(key[0]), *key[1:])
            store.update("periods", {}, lambda p: p.setdefault(key[0], {}).__setitem__("%s|%s" % key[1:], result))
        except FirebaseError as e:
            error = {"kind": e.kind, "text": str(e)}
        except Exception as e:
            traceback.print_exc()
            error = {"kind": "other", "text": "Something went wrong while getting the numbers (%s)." % type(e).__name__}
        finally:
            with self._lock:
                self._errors[key] = error
                self._starting.remove(key)

    def refresh_message(self):
        for app in self.apps():
            self._start_message(app["id"], self.message_choice(app))

    def message(self):
        today, saved, reported = self._clock().date(), store.load("message", {}), store.load("reported", {})
        reports, lines, period = store.load("reports", {}), [], self._period()
        for app in self.apps():
            choice, mine, found = self.message_choice(app), reports.get(app["id"], {}), self._message_report(app)
            with self._lock:
                key = self._message_key(app["id"], choice)
                busy, error = key in self._running or key in self._starting, self._errors.get(key)
            lines.append(dict(message.line(app, found, reported.get(app["id"]), today, period), choice=choice, busy=busy, error=error,
                              versions=(mine.get(choice) or next(iter(mine.values()), {})).get("versions", []), version=(found or {}).get("version"),
                              solve=self._run_of(app["id"]), count=len((found or {}).get("rows", [])), **self._followed(app)))
        lines = message.arrange(lines)
        auto, mine = message.compose(lines, today, period), saved.get("text") or {}
        edited = mine.get("date") == today.isoformat()
        return {"date": today.isoformat(), "period": period, "text": mine["text"] if edited else auto, "auto": auto, "edited": edited,
                "changed": edited and mine.get("base") != auto, "lines": lines}

    def edit_message(self, text, base):
        """Keep the user's own wording for today. None goes back to the automatic text."""
        value = None if text is None else {"date": self._clock().date().isoformat(), "text": text, "base": base}
        store.update("message", {}, lambda m: m.__setitem__("text", value))

    def copied(self, shown):
        """The message was copied, so its crashes count as old from tomorrow."""
        today = self._clock().date()
        for app in self.apps():
            ids, found = shown.get(app["id"]), self._message_report(app)
            if isinstance(ids, list) and found:
                store.update("reported", {}, lambda r: r.__setitem__(app["id"], message.mark(found, r.get(app["id"]), ids, today)))

    # ---------- solve ----------
    def solve_list(self, app_id):
        """The crashes behind the app's row in the message, for the message's version and period."""
        app = self._known(app_id)
        found, reported, today = self._message_report(app) or {}, store.load("reported", {}).get(app_id), self._clock().date()
        key = self._message_key(app_id, self.message_choice(app))
        with self._lock:
            busy, error = key in self._running or key in self._starting, self._errors.get(key)
            pending, failed = set(self._pending), dict(self._failed)
        rows = [dict({k: row.get(k, v) for k, v in LISTED.items()}, **self._why((app_id, row["id"], row.get("version") or ""), pending, failed), blocked=solve.blocked(row), new=message.is_new(row, found.get("version"), reported, today))
                for row in found.get("rows", [])]
        return {"title": message.line(app, None, None, today)["title"], "version": found.get("version"), "period": self._period(), "rows": rows,
                "busy": busy, "error": error, "noCode": app.get("folder") == "", "off": self._solver.off(app), "solve": self._run_of(app_id), "still": self.still()}

    def solve_explain(self, app_id, issue_id, again=False):
        """Explain a crash of this list, which may be of another version or period than the app's own page."""
        app = self._known(app_id)
        found, period = self._message_report(app) or {}, self._period()
        rows = [dict(r, version=r.get("version") or "") for r in found.get("rows", []) if r["id"] == issue_id]
        self._submit(self._prepare, self._explain_listed, app, self._mark(app_id, rows, again), found, period)

    def _explain_listed(self, app, rows, found, period):
        """Only the report of 7 days keeps the record that Claude needs. For another one it is fetched first."""
        ready = []
        for row in rows:
            key, problem = (app["id"], row["id"], row["version"]), None
            try:
                event = row.get("event") or next(iter(self._events(app, found, period, [row["id"]])[row["id"]]), {})
                ready.append(dict(row, event=event, time=row.get("time") or event.get("eventTime") or ""))
            except FirebaseError as e:
                problem = str(e)
            except Exception as e:
                traceback.print_exc()
                problem = "The crash could not be fetched (%s)." % type(e).__name__
            if problem:
                with self._lock:
                    self._failed[key] = problem
                    self._pending.discard(key)
        self._explain(app, ready)

    # ---------- solved crashes ----------
    def _take(self, app):
        """Follow what the app's last run fixed. Only that run is saved, so this is asked before a new one takes its place."""
        saved = store.load("solves", {})
        self._follow(app, saved.get(app["id"]) if isinstance(saved, dict) else None)

    def _ended(self, app_id, record):
        try:
            if self.app(app_id):
                self._follow(self.app(app_id), record)
        except Exception:  # the run's own state is saved in any case
            traceback.print_exc()

    def _follow(self, app, record):
        if not isinstance(record, dict) or not isinstance(record.get("last"), dict):
            return
        if "rows" not in record:  # a run from before crashes were followed
            reports = [*store.load("reports", {}).get(app["id"], {}).values(), *store.load("periods", {}).get(app["id"], {}).values()]
            # Rows of an old saved period can lack everything but the ID, so a fuller one wins.
            record = dict(record, rows={row["id"]: row for row in sorted((row for found in reports for row in found.get("rows", [])), key=lambda row: bool(row.get("title")))})
        self._tracker.take(app, record)

    def _fixes(self, app):
        try:
            self._take(app)
            about = {"app": app["id"], "appName": app.get("name") or "", "platform": app.get("platform"), "branchName": app.get("branch") or "master",
                     "noCode": not app.get("folder"), "off": self._solver.off(app)}
            return {"fixes": [dict(entry, **about) for entry in self._tracker.list(app["id"])], "versions": self._tracker.versions(app["id"])}
        except Exception:
            traceback.print_exc()
            return {"fixes": [], "versions": []}

    def tracking(self):
        """Every solved crash of every app, for the page that follows them."""
        found, known = [], {}
        for app in self.apps():
            own = self._fixes(app)
            known[app["id"]] = own["versions"]
            found += own["fixes"]
        return {"tracking": found, "versions": known, "still": sum(e["state"] == "still" for e in found)}

    def still(self):
        """How many solved crashes happen again, in all apps. It is on every page."""
        try:
            return sum(self._tracker.still(app["id"]) for app in self.apps())
        except Exception:
            traceback.print_exc()
            return 0

    def _followed(self, app):
        fixes = self._fixes(app)["fixes"]
        return {"fixes": len(fixes), "still": sum(e["state"] == "still" for e in fixes)}

    def fix_version(self, app_id, issue, version):
        self._tracker.set_version(self._known(app_id), issue, version)

    def _run_of(self, app_id):
        """What the page shows about the app's run. A broken record must not take the Dashboard down."""
        try:
            return self._solver.state(app_id)
        except Exception:
            traceback.print_exc()
            return None

    def solve(self, app_id, ids, source="", choice="", period=""):
        """The list for Solve shows the message's report. The page of one crash tells its own version and period, and Tracking has none."""
        app = self._known(app_id)
        fixes = self._fixes(app)["fixes"]
        if source == "page":
            period = period or self.period(app_id)
            found = self._saved(app_id, choice or self.choice(app_id), period)
        elif source == "any":
            found, period = self._report_again(app_id, ids, fixes)
        else:
            found, period = self._message_report(app), self._period()
        return self._solver.start(app, found, period, ids)

    def _report_again(self, app_id, ids, fixes):
        """A report to solve a crash again from. Only a version in which it still happens tells what the fix has missed."""
        fix = next((f for f in fixes if [f["issue"]] == ids and f["state"] == "still"), None)
        seen = [s[0] for s in ((fix or {}).get("after") or {}).get("seen") or []]  # the one with the most crashes first
        if not seen:
            raise solve.SolveError("This crash is not happening any more in a version with the fix.")
        saved = [(r, "7d") for r in store.load("reports", {}).get(app_id, {}).values()]
        for views in (store.load("periods", {}).get(app_id, {}), store.load(_view_file(app_id), {})):
            saved += [(r, name.rpartition("|")[2]) for name, r in views.items()]
        rows = [(r, p, row) for r, p in saved for row in r.get("rows", []) if row["id"] == fix["issue"] and row.get("title")]
        fit = [f for f in rows if f[0].get("version") in seen and f[1] in report.PERIODS and f[0].get("fetchedAt")]
        if fit:
            return max(fit, key=lambda f: f[0]["fetchedAt"])[:2]
        # No page has shown that version yet, so its crashes are fetched for this run alone.
        row = max(rows, key=lambda f: f[0].get("fetchedAt") or "")[2] if rows else {k: fix.get(k) or "" for k in ("place", "title", "subtitle", "uri")}
        return {"version": seen[0], "fetchedAt": self._clock().isoformat(), "rows": [dict(row, id=fix["issue"])]}, "90d"

    def solve_stop(self, app_id):
        self._solver.stop(app_id)

    def _known(self, app_id):
        app = self.app(app_id)
        if not app:
            raise solve.SolveError("This app is no longer added.")
        return app

    # ---------- page data ----------
    def overview(self):
        """One short summary for every app, for the dashboard."""
        cards = []
        for app in self.apps():
            state = self.state(app["id"], "7d")
            card = {k: state[k] for k in ("id", "choice", "busy", "error", "code", "versions", "main")}
            report = state["report"]
            if report:
                priorities = [row["priority"] for row in report["rows"]]
                card["report"] = {k: report.get(k) for k in ("version", "totals", "allVersions", "fetchedAt")}
                card["report"].update(levels={p: priorities.count(p) for p in ("HIGH", "MEDIUM", "LOW")}, new=len(report["newIds"]))
            else:
                card["report"] = None
            cards.append(card)
        return cards

    def events(self, app_id, issue_id):
        """Everything recorded with the latest crashes of one issue. Too large to send with every state."""
        row = next((r for r in self._rows(app_id, self.choice(app_id), self.period(app_id)) if r["id"] == issue_id), {})
        return row.get("events") or []

    def page(self, app_id):
        """The state for the app's own page. The version may have changed on the dashboard, which loads only 7 days."""
        state = self.state(app_id)
        if state["period"] != "7d" and not state["report"] and not state["busy"] and not state["error"]:
            self.start(app_id, None, state["period"])
            state = self.state(app_id)
        app = self.app(app_id)
        if not app:
            return state
        if state["report"]:
            for row in state["report"]["rows"]:
                row["blocked"] = solve.blocked(row)
        return dict(state, solve=self._run_of(app_id), off=self._solver.off(app), fixes=self._fixes(app)["fixes"], still=self.still())

    def state(self, app_id, period=None):
        app = self.app(app_id) or {}
        choice, main, period = self.choice(app_id), main_choice(app), period or self.period(app_id)
        shown = (app_id, _name(choice, period))
        reports = store.load("reports", {}).get(app_id, {})
        result, code = self._saved(app_id, choice, period), self._code.get(app_id)
        with self._lock:
            pending, failed = set(self._pending), dict(self._failed)
            busy = shown in self._running or shown in self._starting
            error, latest_error = self._errors.get(shown), self._errors.get((app_id, main))
        if result:
            rows = []
            for row in result["rows"]:
                key = (app_id, row["id"], row["version"])
                view = {k: v for k, v in row.items() if k not in ("event", "events", "trace", "steps")}
                view.update(self._why(key, pending, failed), isNew=row["id"] in result["newIds"])
                if code and code.get("path") and row.get("kind") == "own":
                    where = (code["path"], code["commit"], row["file"], row["line"], row["symbol"])
                    if where not in self._snippets:
                        self._snippets[where] = mirror.snippet(code["path"], *where[2:])
                    view["code"] = self._snippets[where]
                    view["codeDiffers"] = bool(code["version"].get("code")) and not analyze.same_version(app.get("platform"), row["version"], code["version"])
                rows.append(view)
            result = dict(result, rows=rows)
        latest = reports.get(main) or {}
        versions = (result or reports.get(choice) or latest or next(iter(reports.values()), {})).get("versions", [])
        return {"id": app_id, "choice": choice, "period": period, "report": result, "busy": busy, "error": error, "versions": versions, "main": main,
                "latestError": latest_error if choice != main else None,
                "latestNew": len(latest.get("newIds", [])) if choice != main else 0,
                "code": {k: v for k, v in code.items() if k != "path"} if code else None}
