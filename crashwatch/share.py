"""A temporary view-only copy of the page, with a password, for showing it to someone through a tunnel.

Run `python3 -m crashwatch.share [hours]`. The tunnel reaches only this small server, never CrashWatch itself.
"""
import base64
import functools
import hmac
import http.client
import json
import re
import secrets
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .analyze import hide_emails, identifies
from .firebase import tool
from .server import PORT
from .solve import STEPS

VIEW = ("/", "/app.js", "/style.css", "/api/overview", "/api/state")
TRIES = 30
HIDE = b'\n#nav,#tracking-link,#refresh,#show-all,#fix-setup,#message-reset,[id^="x-"],.c-action,.solve-this,#run,.tracked,.add-code{display:none!important}' \
       b"#version,#period,.which-version select,.message select{pointer-events:none;opacity:.75}\n"
# What a viewer may read about a run. Any other text can hold yok's own words, paths, a branch name or the account's limit.
PLAIN = {*STEPS.values(), "Working", "Starting", "Stopping", "Ready to test", "Needs an answer", "Fixed", "No code changed", "Stopped"}
STATES = {"solving": "Solving", "question": "Needs an answer", "paused": "Paused", "ready": "Ready to test", "approved": "Finished",
          "unchanged": "No code changed", "stopped": "Stopped", "failed": "Failed"}


@functools.lru_cache(maxsize=4096)  # the same few names come thousands of times
def _private(name):
    """A field that tells who a user is, or which phone or installation."""
    return name.lower() == "user" or identifies(name)


def _private_pair(item):
    if not isinstance(item, dict) or "value" not in item:
        return False
    name = item.get("key", item.get("name"))
    return isinstance(name, str) and _private(name)


def _field(name, value):
    # What app users typed can be in any step detail or custom key, also under a name that is new, so the link gets none.
    if name == "params":
        return {}
    if name in ("keys", "customKeys"):
        return [] if isinstance(value, list) else {}
    if name in ("still", "fixes"):  # solved crashes are only for this Mac
        return 0
    if name == "off":  # can have a path of this Mac
        return ""
    if name == "solve" and isinstance(value, dict):
        return _run(value)
    return clean(value)


def _run(run):
    state, text = run.get("state"), run.get("text")
    return {"state": state, "text": text if state != "failed" and text in PLAIN else STATES.get(state, "Unknown")}


def clean(value):
    """An answer of CrashWatch without what a viewer must not see. Events and their details can be anywhere in it."""
    if isinstance(value, dict):
        return {clean(k): _field(k, v) for k, v in value.items() if not _private(k)}
    if isinstance(value, list):
        return [clean(v) for v in value if not _private_pair(v)]
    # The test for the two signs saves most of the time: hardly any text has an address.
    if isinstance(value, str) and ("@" in value or "%40" in value):
        return hide_emails(value)
    return value


def make(password, port=0, inner=PORT):
    expected = b"Basic " + base64.b64encode(b"demo:" + password.encode())
    wrong, lock, known = [0], threading.Lock(), {"token": ""}

    def ask(method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", inner, timeout=60)
        try:
            c.request(method, path, body, {"Host": "127.0.0.1:%d" % inner, "X-CrashWatch-Token": known["token"], "Content-Type": "application/json"})
            r = c.getresponse()
            return r.status, r.read(), r.getheader("Content-Type") or "text/plain", r.getheader("Content-Security-Policy") or "default-src 'self'"
        finally:
            c.close()

    def learn():
        found = re.search(rb'crashwatch-token" content="([^"]+)"', ask("GET", "/")[1])
        known["token"] = found.group(1).decode() if found else ""

    def fetch(method, path, body=None):
        if not known["token"]:
            learn()
        reply = ask(method, path, body)
        if reply[0] == 403:  # CrashWatch was restarted and has a new token
            learn()
            reply = ask(method, path, body)
        return reply

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, status, data, kind="application/json", policy="default-src 'self'", **more):
            data = data if isinstance(data, bytes) else json.dumps(data).encode()
            self.send_response(status)
            for k, v in dict({"Content-Type": kind, "Content-Length": str(len(data)), "Cache-Control": "no-store", "Content-Security-Policy": policy,
                              "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                              "X-Robots-Tag": "noindex, nofollow"}, **more).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _allowed(self):
            given = (self.headers.get("Authorization") or "").encode()
            with lock:
                if wrong[0] >= TRIES:
                    self._send(429, b"Too many wrong passwords. Ask for a new link.", "text/plain")
                    return False
                if hmac.compare_digest(given, expected):
                    return True
                wrong[0] += bool(given)
            self._send(401, b"Password needed.", "text/plain", **{"WWW-Authenticate": 'Basic realm="CrashWatch", charset="UTF-8"'})
            return False

        def _pass_on(self, method, path, body=None):
            try:
                status, data, kind, policy = fetch(method, path, body)
            except OSError:
                return self._send(502, {"error": "CrashWatch is not running on the Mac that shares it."})
            page = path.split("?")[0]  # or "/?x" would get through with the token in it
            if page == "/":
                data = data.replace(known["token"].encode() or b"\0", b"view-only")
                data = re.sub(rb'(crashwatch-token" content=")[^"]*', rb"\1view-only", data)
            elif page == "/style.css":
                data += HIDE
            elif path.startswith("/api/") and status == 200:
                value = json.loads(data)
                for app in value.get("apps") or []:
                    app.pop("folder", None)
                data = json.dumps(clean(value)).encode()
            self._send(400 if status == 403 else status, data, kind, policy)

        def do_GET(self):
            if self._allowed():
                if self.path.split("?")[0] in VIEW:
                    self._pass_on("GET", self.path)
                else:
                    self._send(404, {"error": "Not found"})

        def do_POST(self):
            if self._allowed():
                size = self.headers.get("Content-Length") or "0"
                size = int(size) if size.isdigit() else 10 ** 9
                if self.path != "/api/crash" or size > 5000:  # only reads the records of one crash
                    self.close_connection = True
                    return self._send(400, {"error": "This link is view only."})
                self._pass_on("POST", self.path, self.rfile.read(size))

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server


def main():
    hours = float(sys.argv[1]) if len(sys.argv) > 1 else 2
    exe = tool("cloudflared")
    if not exe:
        sys.exit("Install the tunnel tool first: brew install cloudflared")
    password = secrets.token_urlsafe(12)
    server = make(password)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    tunnel = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "--url", "http://127.0.0.1:%d" % server.server_address[1]],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    timer = threading.Timer(hours * 3600, tunnel.terminate)
    timer.daemon = True
    timer.start()
    shown = False
    try:
        for text in tunnel.stderr:
            found = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", text)
            if found and not shown:
                shown = True
                print("Link:     %s\nUser:     demo\nPassword: %s\nA new link can take about 5 minutes to start working. It stops by itself after %g hours. Stop it earlier with Control-C." % (found.group(0), password, hours), flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        tunnel.terminate()
        server.shutdown()
    print("The link is closed." if shown else "The tunnel could not start.", flush=True)


if __name__ == "__main__":
    main()
