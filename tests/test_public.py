"""Everything here is published. These tests keep private names and real data out of it."""
import json, os, re, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PUBLIC = ["crashwatch", "tests", "install.sh", "uninstall.sh", "get.sh", "README.md", "LICENSE", ".gitignore"]
# The list itself is private, so it is not in the public copy.
NAMES = os.path.join(ROOT, "docs", "private-names.txt")
# Made-up addresses that the tests for removing addresses need.
SAMPLES = {"a.b+c@sub.domain.co.in", "x@be.com", "1@163.com", "me@x.com", "1@4f2a.run", "com.x.Foo@9f.on", "Ünicode@exämple.de"}
RESERVED = r"@example\.|\.(example|invalid)$"
IDS = ("installationUuid", "crashlyticsSessionId", "eventId")

def files():
    for name in PUBLIC:
        path = os.path.join(ROOT, name)
        if os.path.isfile(path): yield path
        for folder, _, names in os.walk(path):
            if "__pycache__" not in folder: yield from (os.path.join(folder, n) for n in names if n != ".DS_Store")

def texts():
    for path in files():
        with open(path, encoding="utf-8") as f: yield os.path.relpath(path, ROOT), f.read()

def values(node, key=""):
    if isinstance(node, dict):
        for k, v in node.items(): yield from values(v, k)
    elif isinstance(node, list):
        for v in node: yield from values(v, key)
    else: yield key, node

class PublicTest(unittest.TestCase):
    @unittest.skipUnless(os.path.exists(NAMES), "the list of private names is not published")
    def test_no_private_names(self):
        with open(NAMES, encoding="utf-8") as f: names = [n.strip().lower() for n in f if n.strip()]
        self.assertEqual(sorted({(path, n) for path, text in texts() for n in names if n in text.lower()}), [])
    def test_no_real_addresses(self):
        found = {(path, a) for path, text in texts() for a in re.findall(r"[\w.+-]+@[\w-]+(?:\.[a-z]{2,})+", text)}
        self.assertEqual(sorted((p, a) for p, a in found if not re.search(RESERVED, a) and a not in SAMPLES), [])
    def test_ids_in_the_samples_are_made_up(self):
        for name in os.listdir(os.path.join(ROOT, "tests", "fixtures")):
            with open(os.path.join(ROOT, "tests", "fixtures", name), encoding="utf-8") as f: text = f.read()
            ids = [v for k, v in values(json.loads(text)) if k in IDS] + re.findall(r"/events/(\w+)", text) + re.findall(r"\b[0-9a-f]{16,40}\b", text)
            self.assertEqual([i for i in ids if not re.fullmatch(r"0{8,}\d{1,8}", i)], [], name)
    def test_people_and_numbers_in_the_samples_are_made_up(self):
        for name in os.listdir(os.path.join(ROOT, "tests", "fixtures")):
            with open(os.path.join(ROOT, "tests", "fixtures", name), encoding="utf-8") as f: found = list(values(json.load(f)))
            for key, want in (("nextPageToken", "demo-token"), ("manufacturer|companyName|model|marketingName|displayName", r"Demo.*|Unknown.*|[\d. ()]+|Top Issues|App Summary|Release Versions"), ("totalUsersCount", "4000"), ("totalSessionsCount", "5000"), ("used|free", "1000000000"), ("eventTime|receivedTime", r"2026-12-2\d.*:00Z")):
                self.assertEqual([(k, v) for k, v in found if re.fullmatch(key, k) and not re.fullmatch(want, str(v))], [], name)
        with open(os.path.join(ROOT, "tests", "fixtures", "events.json"), encoding="utf-8") as f: events = [e for r in json.load(f) for e in r["events"]]
        self.assertEqual([b for e in events for b in e.get("breadcrumbs", []) if not re.fullmatch(r"step\d+", b["title"]) or b.get("params", {"screen": "demo"}) != {"screen": "demo"}], [])
