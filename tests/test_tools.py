import hashlib, http.server, io, os, shutil, tarfile, tempfile, threading, unittest
from unittest import mock
from crashwatch import firebase, tools

def pack(name, text="#!/bin/sh\necho $CLOUDSDK_PYTHON\n"):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as t: i = tarfile.TarInfo(name); i.size, i.mode = len(text), 0o755; t.addfile(i, io.BytesIO(text.encode()))
    return out.getvalue()
GOOD = {"/g": pack("google-cloud-sdk/bin/gcloud"), "/p": pack("python/bin/python3")}

class ToolsTest(unittest.TestCase):
    def setUp(self):
        self.data = tempfile.mkdtemp() + "/my data"; self.addCleanup(shutil.rmtree, os.path.dirname(self.data), True)
        p = mock.patch.dict(os.environ, {"CRASHWATCH_HOME": self.data}); p.start(); self.addCleanup(p.stop); served = self.served = dict(GOOD)
        class Files(http.server.BaseHTTPRequestHandler):
            def do_GET(s):
                body = None if "Python-urllib" in s.headers.get("User-Agent", "") else served.get(s.path); s.send_response(200 if body else 404); s.send_header("Content-Length", str(len(GOOD.get(s.path, b"")))); s.end_headers(); s.wfile.write(body or b"")
            def log_message(s, *a): pass
        web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Files); threading.Thread(target=web.serve_forever, daemon=True).start(); self.addCleanup(web.server_close); self.addCleanup(web.shutdown)
        self.files = [("http://127.0.0.1:%d%s" % (web.server_address[1], path), hashlib.sha256(body).hexdigest(), len(body)) for path, body in GOOD.items()]; self.told = []
    def install(self): tools.install(self.told.append, self.files)
    def test_install(self):
        self.assertEqual(tools.folder(), ""); self.assertNotIn("CLOUDSDK_PYTHON", firebase.environment()); self.assertFalse(os.path.exists(self.data), "asking changes nothing")
        self.install(); self.assertEqual(tools.folder(), self.data + "/tools"); self.assertEqual(self.told[-1], 100); self.assertEqual(self.told, sorted(self.told)); self.assertEqual(os.listdir(self.data), ["tools"])
        self.assertEqual(firebase.tool("gcloud"), self.data + "/tools/google-cloud-sdk/bin/gcloud"); self.assertEqual(firebase.environment()["CLOUDSDK_PYTHON"], self.data + "/tools/python/bin/python3")
    def test_bad_downloads_leave_nothing(self):
        for path, body in (("/g", None), ("/p", GOOD["/p"][:50]), ("/p", GOOD["/g"][:len(GOOD["/p"])]), ("/g", b"x" * len(GOOD["/g"]))):
            with self.subTest(path=path):
                self.served.update(GOOD); self.served[path] = body
                with self.assertRaises(tools.ToolsError) as e: self.install()
                self.assertIn("again", str(e.exception)); self.assertEqual((tools.folder(), os.listdir(self.data)), ("", []))
        self.served.update(GOOD); self.install(); self.served["/g"] = None
        with self.assertRaises(tools.ToolsError): self.install()
        self.assertTrue(tools.folder(), "the older copy stays")
    def test_leftovers_of_a_stopped_install_go_away(self):
        os.makedirs(self.data + "/tools-new-x/python"); self.install(); self.assertEqual(os.listdir(self.data), ["tools"])
    def test_no_connection(self):
        self.files = [("http://127.0.0.1:1/g", "0", 1)]
        with self.assertRaises(tools.ToolsError) as e: self.install()
        self.assertIn("internet", str(e.exception))
    def test_full_disk(self):
        with mock.patch.object(tools.shutil, "disk_usage", return_value=mock.Mock(free=10 ** 8)), self.assertRaises(tools.ToolsError) as e: self.install()
        self.assertIn("space", str(e.exception)); self.assertEqual(self.told, [])
    def test_the_real_files(self):
        for arch in ("arm64", "x86_64"):
            for url, digest, size in tools.FILES[arch]: self.assertRegex(url, r"^https://(dl\.google\.com|releases\.astral\.sh)/"); self.assertRegex(digest, "^[0-9a-f]{64}$"); self.assertGreater(size, 2 * 10 ** 7)
