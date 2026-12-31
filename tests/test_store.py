import json, os, tempfile, unittest
from unittest import mock
from crashwatch import store

class StoreTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.dir = t.name
        p = mock.patch.dict(os.environ, {"CRASHWATCH_HOME": t.name}); p.start(); self.addCleanup(p.stop)

    def test_round_trip_and_default(self):
        self.assertEqual(store.load("apps", []), [])
        store.save("apps", [{"name": "é"}])
        self.assertEqual(store.load("apps", []), [{"name": "é"}])

    def test_interrupted_save_keeps_old_data(self):
        store.save("apps", [1])
        with mock.patch("crashwatch.store.os.replace", side_effect=OSError):
            with self.assertRaises(OSError): store.save("apps", [2])
        self.assertEqual(store.load("apps", []), [1])

    def test_damaged_file_is_kept_aside(self):
        open(os.path.join(self.dir, "apps.json"), "w").write("{bad")
        self.assertEqual(store.load("apps", []), [])
        self.assertTrue(any("damaged" in f for f in os.listdir(self.dir)))
