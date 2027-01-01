"""Local web page and its API. Reachable only from this Mac."""
import datetime
import hmac
import json
import os
import re
import secrets
import subprocess
import threading
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import detect, mirror, store
from .solve import SolveError
from .track import TrackError
from .yok import YokError
from .report import PERIODS
from .classify import DEFAULT_LIMITS
from .firebase import Client, FirebaseError
from .gcp import Setup
from .quick import Quick

PORT = 4790
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
TYPES = {"app.js": "text/javascript", "style.css": "text/css"}


class BadRequest(Exception):
    def __init__(self, text, status=400):
        super().__init__(text)
        self.status = status


def live_check(app, quota):
    client = Client(app["projectId"], app["appId"], quota)
    now = datetime.datetime.now(datetime.timezone.utc)
    releases = client.releases()
    return {"release": releases[0] if releases else "", "users": client.summary(now - datetime.timedelta(days=7), now)["totalUsers"]}


def pick_folder():
    script = 'POSIX path of (choose folder with prompt "Choose the app\'s project folder")'
    r = subprocess.run(["/usr/bin/osascript", "-e", "activate", "-e", script], capture_output=True, text=True, timeout=300)
    return r.stdout.strip().rstrip("/")


def clean_app(body):
    app = {key: str(body.get(key) or "").strip() for key in ("name", "folder", "projectId", "appId", "identity", "platform")}
    needed = [("name", "app name"), ("projectId", "Firebase project"), ("appId", "Firebase App ID")]
    if app["folder"]:
        needed += [("identity", "package or bundle ID"), ("platform", "platform")]
    for key, label in needed:
        if not app[key]:
            raise BadRequest("Enter the %s." % label)
    if not app["folder"]:  # without the code, the App ID is the only thing that tells the platform
        found = re.fullmatch(r"\d+:\d+:(android|ios):\w+", app["appId"])
        if not found:
            raise BadRequest("This is not a Firebase App ID of an Android or iOS app. It looks like 1:1234567890:ios:abc123.")
        app["platform"] = found.group(1)
    if app["platform"] not in ("android", "ios"):
        raise BadRequest("The platform must be Android or iOS.")
    for key in ("messageName", "note"):
        app[key] = " ".join(str(body.get(key) or "").split())[:200]
    app["branch"] = str(body.get("branch") or "master").strip()
    app["variant"] = str(body.get("variant") or "")
    app["ownCode"] = [str(p).strip() for p in body.get("ownCode") or [] if str(p).strip()]
    try:
        app["limits"] = {k: max(1, int((body.get("limits") or {}).get(k, v))) for k, v in DEFAULT_LIMITS.items()}
    except (TypeError, ValueError, AttributeError):
        raise BadRequest("Priority limits must be whole numbers.") from None
    app["id"] = app["appId"]
    return app


def make(service, port=PORT, check=live_check, setup=None):
    token, setup = secrets.token_urlsafe(24), setup or Setup()
    quick = Quick(setup)

    def known(body):
        app_id = str(body.get("app") or "")
        if not any(a["id"] == app_id for a in service.apps()):
            raise BadRequest("This app is no longer added.", 404)
        return app_id

    def period_of(body):
        return body.get("period") if body.get("period") in list(PERIODS) else "7d"

    def period(body):
        app_id = known(body)
        service.view_period(app_id, period_of(body))
        return service.state(app_id)

    def refresh(body):
        app_id = known(body)
        if body.get("wait") is False:
            service.start(app_id, None, period_of(body))
        else:
            service.refresh(app_id)
        return service.state(app_id)

    def version(body):
        app_id = known(body)
        service.start(app_id, str(body.get("choice") or "latest"), period_of(body))
        return service.state(app_id)

    def explain(body):
        app_id = known(body)
        service.explain(app_id, str(body.get("issue") or ""), again=bool(body.get("again")))
        return service.state(app_id)

    def crash(body):
        return {"events": service.events(known(body), str(body.get("issue") or ""))}

    def solve_list(body):
        return service.solve_list(known(body))

    def solve_explain(body):
        app_id = known(body)
        service.solve_explain(app_id, str(body.get("issue") or ""), again=bool(body.get("again")))
        return service.solve_list(app_id)

    def solve_start(body):
        app_id, ids = known(body), body.get("issues")
        if not (isinstance(ids, list) and ids and all(isinstance(i, str) for i in ids)):
            raise BadRequest("Tick at least one crash.")
        source = body.get("source")
        shown = (body.get("choice"), body.get("period"))
        shown = shown if source == "page" and isinstance(shown[0], str) and shown[1] in ("24h", "7d", "30d", "90d") else ()
        service.solve(app_id, ids, *([source] if source in ("page", "any") else []), *shown)
        return service.solve_list(app_id)

    def solve_stop(body):
        # Not `known`: the run of an app that was removed from Setup must still be stoppable.
        app_id = str(body.get("app") or "")
        service.solve_stop(app_id)
        return service.solve_list(app_id) if service.app(app_id) else {}

    def fix_version(body):
        app_id = known(body)
        service.fix_version(app_id, str(body.get("issue") or ""), body.get("version"))
        return service.tracking()

    def find(body):
        try:
            folder = str(body.get("folder") or "")
            return dict(detect.detect(folder), branch=mirror.main_branch(folder))
        except detect.DetectError as e:
            raise BadRequest(str(e)) from None

    def save_app(body):
        app, quota = clean_app(body), store.load("setup", {}).get("quotaProject", "")
        if not quota:
            raise BadRequest("Finish Google setup first.")
        original = str(body.get("original") or "")
        if not app["folder"] and not original and any(a["id"] == app["id"] for a in service.apps()):
            raise BadRequest("This app is already in your list. Use Edit there to change it.")
        try:
            result = check(app, quota)
        except FirebaseError as e:
            raise BadRequest(str(e) + (" If you turned it on just now, wait a few minutes, then save again." if e.kind == "api_off" else "")) from None

        def put(apps):
            at = next((i for i, a in enumerate(apps) if a["id"] in (app["id"], original)), len(apps))
            apps[at:at + 1] = [app]
            apps[:] = apps[:at + 1] + [a for a in apps[at + 1:] if a["id"] not in (app["id"], original)]

        store.update("apps", [], put)
        threading.Thread(target=service.refresh, args=(app["id"],), daemon=True).start()
        return {"id": app["id"], "check": result}

    def remove_app(body):
        app_id = known(body)
        store.update("apps", [], lambda apps: apps.__setitem__(slice(None), [a for a in apps if a["id"] != app_id]))
        return {}

    def message_version(body):
        service.message_version(known(body), str(body.get("choice") or "latest"))
        return service.message()

    def message_period(body):
        service.message_period(str(body.get("period") or ""))
        return service.message()

    def message_text(body):
        text = body.get("text")
        service.edit_message(None if text is None else str(text)[:20000], str(body.get("base") or ""))
        return {}

    def message_copied(body):
        shown = body.get("shown") or {}
        if not isinstance(body.get("shown"), dict):
            raise BadRequest("Bad request")
        service.copied(shown)
        return {}

    def message_refresh(body):
        service.refresh_message()
        return {}

    posts = {"/api/message/version": message_version, "/api/message/period": message_period, "/api/message/text": message_text, "/api/message/copied": message_copied,
             "/api/message/refresh": message_refresh, "/api/refresh": refresh, "/api/period": period, "/api/version": version, "/api/explain": explain, "/api/crash": crash, "/api/detect": find,
             "/api/solve/list": solve_list, "/api/solve/explain": solve_explain, "/api/solve/start": solve_start, "/api/solve/stop": solve_stop, "/api/fix/version": fix_version,
             "/api/choose-folder": lambda b: {"folder": pick_folder()}, "/api/apps": save_app, "/api/apps/remove": remove_app,
             "/api/setup/status": lambda b: dict(setup.status(), quick=quick.state()), "/api/setup/progress": lambda b: quick.state(),
             "/api/setup/all": lambda b: quick.start(str(b.get("project") or ""), bool(b.get("again"))), "/api/setup/signin": lambda b: setup.signin(),
             "/api/setup/projects": lambda b: setup.projects(), "/api/setup/choose": lambda b: setup.choose(b.get("project")),
             "/api/setup/create": lambda b: setup.create(), "/api/setup/enable": lambda b: setup.enable()}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, status, body, kind="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            for k, v in (("Content-Type", kind + "; charset=utf-8"), ("Content-Length", str(len(data))), ("Cache-Control", "no-store"),
                         ("X-Frame-Options", "DENY"), ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
                         ("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _allowed(self, need_token):
            hosts = ["%s:%d" % (h, self.server.server_address[1]) for h in ("127.0.0.1", "localhost")]
            origin = self.headers.get("Origin")
            ok = self.headers.get("Host") in hosts and (not origin or origin in ["http://" + h for h in hosts])
            if ok and need_token:
                ok = hmac.compare_digest((self.headers.get("X-CrashWatch-Token") or "").encode(), token.encode())
            if not ok:
                self._send(403, {"error": "Reload this page."})
            return ok

        def do_GET(self):
            url = urllib.parse.urlsplit(self.path)
            if not self._allowed(url.path.startswith("/api/")):
                return
            if url.path == "/":
                with open(os.path.join(STATIC, "index.html"), "rb") as f:
                    return self._send(200, f.read().replace(b"%TOKEN%", token.encode()), "text/html")
            if url.path[1:] in TYPES:
                with open(os.path.join(STATIC, url.path[1:]), "rb") as f:
                    return self._send(200, f.read(), TYPES[url.path[1:]])
            if url.path == "/favicon.ico":
                return self._send(204, b"", "image/x-icon")
            if url.path == "/api/overview":
                return self._send(200, {"apps": service.apps(), "ready": bool(store.load("setup", {}).get("quotaProject")), "limits": DEFAULT_LIMITS,
                                        "cards": service.overview(), "message": service.message(), "still": service.still()})
            if url.path == "/api/tracking":
                return self._send(200, dict(service.tracking(), apps=service.apps(), ready=bool(store.load("setup", {}).get("quotaProject")), limits=DEFAULT_LIMITS))
            if url.path == "/api/state":
                apps = service.apps()
                wanted = urllib.parse.parse_qs(url.query).get("app", [""])[0]
                current = next((a["id"] for a in apps if a["id"] == wanted), apps[0]["id"] if apps else None)
                return self._send(200, {"apps": apps, "ready": bool(store.load("setup", {}).get("quotaProject")), "limits": DEFAULT_LIMITS,
                                        "state": service.page(current) if current else None})
            self._send(404, {"error": "Not found"})

        def do_POST(self):
            if not self._allowed(True):
                return
            try:
                action = posts.get(self.path)
                if not action:
                    raise BadRequest("Not found", 404)
                size = int(self.headers.get("Content-Length") or 0)
                if size > 100000:
                    raise BadRequest("Too large")
                body = json.loads(self.rfile.read(size) or b"{}")
                if not isinstance(body, dict):
                    raise BadRequest("Bad request")
                self._send(200, action(body))
            except BadRequest as e:
                self._send(e.status, {"error": str(e)})
            except (SolveError, TrackError, YokError) as e:
                self._send(400, {"error": str(e)})
            except ValueError:
                self._send(400, {"error": "Bad request"})
            except Exception:
                traceback.print_exc()
                self._send(500, {"error": "Something went wrong. Details are in the CrashWatch log."})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    server.token = token
    return server
