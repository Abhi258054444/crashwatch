"""Builds one app's report from Crashlytics."""
import datetime
import re
from concurrent.futures import ThreadPoolExecutor

from . import analyze, classify, store
from .analyze import steps, trace_lines


PERIODS = {"24h": 1, "7d": 7, "30d": 30, "90d": 90}
# Google answers one bar per request, so longer periods get wider bars instead of more of them.
BARS = {"24h": (8, datetime.timedelta(hours=3)), "7d": (7, datetime.timedelta(days=1)), "30d": (10, datetime.timedelta(days=3)), "90d": (15, datetime.timedelta(days=6))}


def begin(period, now):
    """The Firebase console counts whole UTC days, and the last 24 hours to the minute."""
    if period == "24h":
        return now - datetime.timedelta(days=1)
    return now.replace(hour=0, minute=0, second=0, microsecond=0) - datetime.timedelta(days=PERIODS[period] - 1)


def build(app, client, choice="latest", now=None, period="7d"):
    now = (now or datetime.datetime.now(datetime.timezone.utc)).astimezone(datetime.timezone.utc)
    day = datetime.timedelta(days=1)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    notices = []
    week, start = midnight - 6 * day, begin(period, now)
    number = lambda v: [int(n) for n in re.findall(r"\d+", v)]
    # Google needs one to two seconds for each answer, so everything that can be asked at once is.
    with ThreadPoolExecutor(12) as pool:
        listed, crashed = pool.submit(client.releases), pool.submit(client.crashing_versions, start, now)
        version = None if choice == "all" else choice
        if choice in ("latest", "busiest"):
            version = client.busiest() or None if choice == "busiest" else next(iter(listed.result()), None)
            if not version:
                notices.append({"kind": "version", "text": "Firebase lists no release version for this app, so this shows all versions."})
        ask = lambda a, b: pool.submit(client.summary, a, b, version)

        def counted(a, b):
            total = client.summary(a, b, version)
            if app.get("platform") != "ios" and total["crashes"]:
                total["users"] = client.console_users(a, b, version, total)
            return total

        whole = lambda a, b: pool.submit(counted, a, b)
        # The Firebase console compares with the 7 full days before, so this does too.
        jobs = [("24h", "Last 24 hours", whole(now - day, now), whole(now - 2 * day, now - day)),
                ("7d", "Last 7 days", whole(week, now), whole(week - 7 * day, week)),
                ("30d", "Last 30 days", whole(midnight - 29 * day, now), whole(midnight - 59 * day, midnight - 29 * day) if period == "30d" else None),
                ("90d", "Last 90 days", whole(midnight - 89 * day, now), None)]
        # The same UTC days that the Firebase console shows, so both charts agree.
        count, step = BARS[period]
        days = [(start + n * step, min(start + (n + 1) * step, now)) for n in range(count)]
        daily = [ask(a, b) for a, b in days]
        by_day = [pool.submit(client.issues, a, b, version) for a, b in days]
        everywhere = pool.submit(client.summary, start, now, None) if version else None
        issues = client.issues(start, now, version)
        events = list(pool.map(lambda i: client.events(i["id"], version, start, now), issues))
        totals = [dict(cur.result(), key=k, label=label, previous=prev.result() if prev else None) for k, label, cur, prev in jobs]
        daily = [dict(f.result(), **{"date": a.date().isoformat(), "from": a.isoformat(), "to": b.isoformat()}) for (a, b), f in zip(days, daily)]
        by_day = [{i["id"]: i["crashes"] for i in f.result()} for f in by_day]
    versions = listed.result() + sorted(set(crashed.result()) - set(listed.result()), key=number, reverse=True)
    if choice not in ("latest", "busiest", "all") and choice not in versions:
        latest = build(app, client, "latest", now, period)
        latest["notices"].insert(0, {"kind": "version", "text": "Version %s is no longer listed, so this shows the latest release." % choice})
        return latest
    if not issues and not totals[-1]["totalUsers"]:
        notices.append({"kind": "wrong_app", "text": "Firebase shows no users at all for this app in 90 days. It may be the wrong app. Check it in Setup."})
    own = _own_code(app, events)
    rows = classify.sort_rows([dict(_row(app, i, e, version, own), days=[d.get(i["id"], 0) for d in by_day]) for i, e in zip(issues, events)])
    if app.get("platform") == "ios" and any(e and _unreadable(e[0]) for e in events):
        notices.append({"kind": "dsym", "text": "Some iOS stack traces are not readable. Upload this version's dSYM files to Firebase."})
    return {"choice": choice, "period": period, "version": version, "versions": versions, "totals": totals, "daily": daily, "allVersions": everywhere and everywhere.result(), "rows": rows, "notices": notices,
            "newIds": _new(app["id"], choice if period == "7d" else choice + "|" + period, [r["id"] for r in rows], now), "fetchedAt": now.isoformat()}


def short(app, client, choice, period, now=None):
    """Only what the status message and Solve need, for a period that the full report has no crash list for."""
    now = (now or datetime.datetime.now(datetime.timezone.utc)).astimezone(datetime.timezone.utc)
    start = begin(period, now)
    version = {"latest": lambda: next(iter(client.releases()), None), "busiest": lambda: client.busiest() or None, "all": lambda: None}.get(choice, lambda: choice)()
    with ThreadPoolExecutor(8) as pool:
        total, issues = pool.submit(client.summary, start, now, version), client.issues(start, now, version)
        events = list(pool.map(lambda i: client.events(i["id"], version, start, now), issues))
        total = total.result()
    own = _own_code(app, events)
    # The message needs only a few of these; Solve lists the rows and writes them into the crash file.
    keep = ("id", "kind", "origin", "firstVersion", "signals", "label", "place", "title", "subtitle", "users", "crashes", "priority", "version",
            "lastVersion", "uri", "file", "line")
    rows = [{k: v for k, v in _row(app, i, e, version, own).items() if k in keep} for i, e in zip(issues, events)]
    return {"version": version, "totals": [dict(total, key=period)], "rows": rows, "fetchedAt": now.isoformat()}


def _own_code(app, events):
    """The app's packages or modules. An app that was added without its code may not have named them."""
    if app.get("ownCode"):
        return app["ownCode"]
    if app.get("platform") == "ios":
        return classify.own_modules([e for found in events for e in found])
    return None if app.get("folder") == "" else []


def _unreadable(event):
    frame = event.get("blameFrame") or {}
    return not frame.get("file") and (frame.get("symbol") or "0x").startswith(("0x", "(Missing)", "<"))


def _row(app, issue, events, version, own):
    event = events[0] if events else {}
    source = classify.source(issue, event or None, own, app.get("platform"))
    frame = event.get("blameFrame") or {}
    limits = dict(classify.DEFAULT_LIMITS, **(app.get("limits") or {}))
    line = int(frame.get("line") or 0)
    file = frame.get("file") or ""
    title = re.sub(r"^\[[^\]]*\] (?=.)", "", issue["title"]).split(" - ")[-1].strip()  # iOS puts the library first: [libobjc.A.dylib] name
    place = "%s:%d" % (file, line) if file and line and "@@" not in file else title if "::" in title or title.startswith(("[", "-", "+")) else ".".join(title.split(".")[-2:])
    keep = ("exceptions", "breadcrumbs", "device", "operatingSystem", "version", "processState")
    return dict(issue, origin=classify.origin(issue, events, app.get("platform")), kind=source["kind"], label=source["label"], place=place, file=file, line=line, symbol=frame.get("symbol") or "",
                library="" if file else frame.get("library") or "",
                priority=classify.priority(issue["users"], issue["crashes"], issue["signals"], source["kind"], limits),
                version=_name(event, "version") or version or "", device=_name(event, "device"), time=event.get("eventTime") or "",
                events=[_event(e) for e in events],
                event=dict({k: event[k] for k in keep if k in event}, **({"threads": [analyze.crashed_thread(event)]} if event.get("threads") and not any((ex or {}).get("frames") for ex in event.get("exceptions") or []) else {})))


def _name(event, part):
    return (event.get(part) or {}).get("displayName") or ""


def _event(event):
    """What the page shows about one crash. IDs of the installation and the user are left out."""
    lines = trace_lines(event)
    own, line = [], 0  # the numbers of the lines in the app's own code; a message can have several lines
    for text, mine in lines:
        own += [line] if mine else []
        line += text.count("\n") + 1
    return {"time": event.get("eventTime") or "", "device": _name(event, "device"), "version": _name(event, "version"),
            "system": (event.get("operatingSystem") or {}).get("displayVersion") or "", "trace": "\n".join(text for text, _ in lines),
            "own": own, "steps": steps(event, 200),
            "logs": [{"time": g.get("logTime") or "", "text": str(g.get("message") or "")[:1000]} for g in (event.get("logs") or [])[-200:]],
            "keys": {str(k)[:100]: str(v)[:1000] for k, v in (event.get("customKeys") or {}).items()}, "facts": _facts(event)}


def _facts(event):
    def space(name):
        amount = event.get(name) or {}
        return {k: int(amount.get(k) or 0) for k in ("used", "free")} if amount else None

    device, system = event.get("device") or {}, event.get("operatingSystem") or {}
    return {"memory": space("memory"), "storage": space("storage"), "state": event.get("processState") or "",
            "orientation": event.get("appOrientation") or "", "modified": system.get("modificationState") or "",
            "processor": device.get("architecture") or "", "sdk": event.get("crashlyticsSdkVersion") or ""}


def _new(app_id, choice, ids, now):
    today = now.astimezone().date().isoformat()
    result = []

    def change(seen):
        days = seen.setdefault(app_id, {}).setdefault(choice, {})
        older = [d for d in sorted(days) if d < today]
        if older:
            result.extend(i for i in ids if i not in days[older[-1]])
        days[today] = sorted(set(days.get(today, [])) | set(ids))
        for old in older[:-7]:
            del days[old]

    store.update("seen", {}, change)
    return result
