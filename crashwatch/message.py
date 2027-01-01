"""Writes the "App Crash Status" message. The numbers are for one version of each app, for the last 7 days unless the user chose another period."""
import datetime

NAMES = {"mod": "mod apk", "debug": "debug build", "maybe_mod": "probably mod apk"}
LIMITS = ((99.0, "HIGH"), (99.25, "MEDIUM"), (99.5, "LOW"))
OPENING_USERS = 3  # so many users with a crash while the app opens make it High
WORDS = {"HIGH": "High impact", "MEDIUM": "Medium impact", "LOW": "Low impact"}
PERIODS = {"24h": "last 24 hours", "7d": "last 7 days", "30d": "last 30 days", "90d": "last 90 days"}
ORDER = {"ios": 0, "android": 1}


def _day(report):
    try:
        return datetime.datetime.fromisoformat(report["fetchedAt"]).astimezone().date()
    except (KeyError, TypeError, ValueError):
        return None


def is_new(row, version, reported, today):
    """New until it was in a message that was copied on an earlier day."""
    if reported is not None:
        return reported.get(row["id"], today.isoformat()) == today.isoformat()
    # Nothing was ever copied for this app, so Firebase's first version decides.
    if not version:
        return "FRESH" in (row.get("signals") or [])
    return (row.get("firstVersion") or "").split(" (")[0] == version.split(" (")[0]


def mark(report, reported, shown, today):
    """Crashes in a copied message, with the day they were first reported. "" means they were old already."""
    out = dict(reported or {})
    for row in report["rows"]:
        if row["id"] in shown and row["id"] not in out:
            out[row["id"]] = today.isoformat() if is_new(row, report.get("version"), reported, today) else ""
    return out


def _in_app(row):
    return row.get("kind") == "own" and row.get("origin") not in ("mod", "debug")


def _group(row):
    """The special name of a crash. One in app code that is only probably from a mod APK stays a normal crash."""
    origin = row.get("origin") or ""
    return "" if _in_app(row) else NAMES.get(origin, "")


def impact(rows, new, free, crashes):
    if not rows:
        return ("UNKNOWN", "The crashes are in issues that are closed or muted in Firebase") if crashes else ("NONE", "No crashes")
    origins = {r.get("origin") for r in rows}
    if origins <= {"debug", "mod"}:  # not the users of the real app
        return "LOW", "All crashes are from " + " and ".join(name for o, name in (("debug", "debug builds"), ("mod", "mod APKs")) if o in origins)
    opening = [r for r in rows if r.get("origin") == "start"]
    while_opening = "%d %s while the app is opening" % (len(opening), "crash" if len(opening) == 1 else "crashes")
    if sum(r.get("users") or 0 for r in opening) >= OPENING_USERS:  # they cannot use the app, whoever's code it is
        return "HIGH", while_opening
    found = while_opening if opening else _found(rows, new)
    if free is None:
        return "UNKNOWN", found + ", but Firebase gives no crash-free number"
    level = next((name for limit, name in LIMITS if free < limit), "OK")
    if opening and level != "HIGH":
        level = "MEDIUM"
    return level, "%s, %.2f%% crash-free users" % (found, free)


def _found(rows, new):
    """Whose code the crashes are in, in words."""
    own = [r for r in rows if _in_app(r)]
    if not own:
        kinds = {_group(r) or r.get("kind") for r in rows}
        texts = {"system": "All crashes are in the phone's system", "library": "All crashes are in libraries"}
        return texts.get(kinds.pop(), "No crash is in app code") if len(kinds) == 1 else "No crash is in app code"
    fresh, maybe = sum(r["id"] in new for r in own), sum(r.get("origin") == "maybe_mod" for r in own)
    found = "%d new %s in app code" % (fresh, "crash" if fresh == 1 else "crashes") if fresh else "Only old crashes in app code"
    return found + (", %d probably from a mod APK" % maybe if maybe else "")


def _detail(rows, new):
    parts, normal = [], [r for r in rows if not _group(r)]
    if normal:
        kinds = {"app opening" if r.get("origin") == "start" else r.get("kind") for r in normal}
        word = kinds.pop() + " " if len(kinds) == 1 and kinds <= {"system", "library", "app opening"} else ""
        count = sum(r["id"] in new for r in normal)
        counts = ["%d %s" % (n, name) for n, name in ((count, "new"), (len(normal) - count, "old")) if n]
        parts.append("%s %scrash" % (" and ".join(counts), word))
    for name in ("mod apk", "probably mod apk", "debug build"):
        n = sum(_group(r) == name for r in rows)
        if n:
            parts.append("%d %s crash" % (n, name))
    return "Have " + ", ".join(parts) if parts else ""


def line(app, report, reported, today, period="7d"):
    ios = app.get("platform") == "ios"
    name = app.get("messageName") or app.get("name") or ""
    title = "%s (%s)" % (name, "iOS" if ios else "And")
    out = {"id": app["id"], "name": name, "platform": "ios" if ios else "android", "title": title, "stale": True, "ids": [], "impact": "",
           "why": "No numbers from today", "text": title + " : Not updated today"}
    if not report or _day(report) != today:
        return out
    version, rows = report.get("version") or "", report["rows"]
    total = next((t for t in report["totals"] if t["key"] == period), {})
    free, crashes = total.get("crashFreeUsers"), total.get("crashes")
    new = {r["id"] for r in rows if is_new(r, version, reported, today)}
    level, why = impact(rows, new, free, crashes)
    short, build = (version.rstrip(")").split(" (") + [""])[:2]
    shown = "all versions" if not version else short if ios or not build else short + "." + build
    detail = ", ".join(t for t in (_detail(rows, new), WORDS.get(level), (app.get("note") or "").strip()) if t)
    if (rows or crashes) and free is not None:
        detail = (detail + " (Crash-free user %.2f %%)" % free).strip()
    text = "%s (%s) :%s" % (title, shown, "" if level == "HIGH" else " Done") + ("\n" + detail if detail else "")
    return dict(out, stale=False, ids=[r["id"] for r in rows], impact=level, why=why, text=text)


def arrange(lines):
    """Apps with the same name together, iOS first."""
    names = list(dict.fromkeys(x["name"] for x in lines))
    return sorted(lines, key=lambda x: (names.index(x["name"]), ORDER[x["platform"]]))


def compose(lines, today, period="7d"):
    lines = arrange(lines)
    blocks = ["\n".join(x["text"] for x in lines if x["name"] == n) for n in dict.fromkeys(x["name"] for x in lines)]
    return "\n\n".join(["App Crash Status\nDate : " + today.strftime("%d/%m/%Y") + ("" if period == "7d" else " (%s)" % PERIODS[period])] + blocks)
