"""Channel test runs: each channel is collected, deduplicated across channels and measured."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from leadgen import config, testrun
from leadgen.sources import overture

PLACES = {
    "juice": [{"name": "Zest Juice", "company": "Zest Juice", "email": "hi@zest.test", "phone": "1",
               "website": "https://zest.test", "location": "Austin", "signal": "juice bar"},
              {"name": "Pulp", "company": "Pulp", "phone": "2", "location": "Austin", "signal": "juice bar"}],
    "cafe": [{"name": "Zest Juice", "company": "Zest Juice", "email": "hi@zest.test", "location": "Austin"},
             {"name": "Bean", "company": "Bean", "location": "Austin", "signal": "cafe"}],
}


def fake_collect(cfg, sc, log=print):
    for cat in sc["categories"]:
        yield from (dict(p) for p in PLACES[cat])


class TestRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        shutil.copy(os.path.join(config.ROOT, "fruits", "business.json"), self.tmp)
        chans = [{"name": "juice", "categories": ["juice"], "around": [30, -97, 5000], "leverage": 2},
                 {"name": "cafes", "categories": ["cafe"], "around": [30, -97, 5000]},
                 {"name": "events", "kind": "manual", "how": "Visit trade fairs"}]
        with open(os.path.join(self.tmp, "channels.json"), "w") as f:
            json.dump({"channels": chans}, f)
        for p in (mock.patch.object(config, "business_dir", return_value=self.tmp),
                  mock.patch.object(config, "db_path", return_value=os.path.join(self.tmp, "l.db")),
                  mock.patch.object(overture, "collect", fake_collect)):
            p.start()
            self.addCleanup(p.stop)

    def test_channels_are_measured_and_ranked(self):
        out = testrun.run("fruits", log=lambda m: None)
        ch = {c["channel"]: c for c in out["channels"]}
        self.assertEqual((ch["juice"]["found"], ch["juice"]["email"], ch["juice"]["contactable"]), (2, 1, 2))
        # Zest Juice was found by both channels: it counts for cafes too, but is stored once
        self.assertEqual((ch["cafes"]["found"], ch["cafes"]["new"]), (2, 1))
        self.assertEqual(ch["juice"]["value"], ch["juice"]["hot"] * 2)
        self.assertEqual(out["ranking"][0], "juice")
        self.assertNotIn("events", out["ranking"])
        md = testrun.report(out)
        self.assertIn("## events (manual)", md)
        self.assertIn("How to test: Visit trade fairs", md)
        self.assertIn("| juice |", testrun.table(out))

    def test_only_and_bad_spec(self):
        out = testrun.run("fruits", only=["cafes"], log=lambda m: None)
        self.assertEqual([c["channel"] for c in out["channels"]], ["cafes"])
        with open(os.path.join(self.tmp, "channels.json"), "w") as f:
            json.dump({"channels": [{"name": "a"}, {"name": "a"}]}, f)
        with self.assertRaises(config.ConfigError):
            testrun.run("fruits", log=lambda m: None)


if __name__ == "__main__":
    unittest.main()
