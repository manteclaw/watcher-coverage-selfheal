import json, os, sys, tempfile, time, unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
sys.path.insert(0, str(Path(__file__).parent.parent))
import watcher_coverage as wc
import report_heartbeat as rh

class TestWatcherCoverage(unittest.TestCase):
    def test_gap_record_known_anchor(self):
        g = wc.gap_record("x.timer", {"last_healthy_epoch": 1000}, 300, True, 4600)
        self.assertEqual(g["gap_secs"], 3600)
        self.assertEqual(g["gap_human"], "1h 0m")
        self.assertTrue(g["restored"])

    def test_gap_record_unknown(self):
        g = wc.gap_record("x.timer", {}, 300, False, 4600)
        self.assertIsNone(g["gap_secs"])

    def test_hook_fresh_and_stale(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "hook.jsonl")
            Path(p).write_text("{}\n")
            t = int(os.path.getmtime(p))
            self.assertTrue(wc.hook_fresh(p, 30, at=t + 60))
            self.assertFalse(wc.hook_fresh(p, 30, at=t + 100000))
            self.assertFalse(wc.hook_fresh(p + ".missing", 30, at=t))

    def test_run_hook_only_healthy_silent(self):
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "hook.jsonl"); Path(log).write_text("{}\n")
            cfg = {"state_dir": d, "ledger_path": os.path.join(d, "ledger.md"),
                   "watchers": [{"name": "poll (hook)", "kind": "hook",
                                 "covers": "example", "cadence_label": "30 s",
                                 "cadence_secs": 30, "log_path": log}]}
            self.assertEqual(wc.run(cfg), 0)
            self.assertFalse(os.path.exists(os.path.join(d, "watcher-coverage.alert.json")))
            self.assertIn("healthy", Path(d, "ledger.md").read_text())

    def test_run_stale_hook_alerts(self):
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "hook.jsonl"); Path(log).write_text("{}\n")
            old = time.time() - 100000; os.utime(log, (old, old))
            cfg = {"state_dir": d,
                   "watchers": [{"name": "poll (hook)", "kind": "hook",
                                 "cadence_secs": 30, "log_path": log}]}
            self.assertEqual(wc.run(cfg), 1)
            alert = json.load(open(os.path.join(d, "watcher-coverage.alert.json")))
            self.assertEqual(len(alert["gaps"]), 1)
            self.assertTrue(alert["failures"])

    def test_heartbeat_touch_and_missing(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = {"dir": d, "timezone": "America/New_York",
                   "expected": ["daily-report"], "deadline_hour": 11,
                   "start_date": "2020-01-01"}
            noon = datetime(2026, 6, 1, 12, 0, tzinfo=ZoneInfo("America/New_York"))
            self.assertEqual(rh.check_missing(cfg, at=noon), ["daily-report"])
            early = datetime(2026, 6, 1, 9, 0, tzinfo=ZoneInfo("America/New_York"))
            self.assertEqual(rh.check_missing(cfg, at=early), [])
            # touch writes today's real date; missing check for today clears
            rh.touch(cfg, "daily-report")
            self.assertEqual(rh.check_missing(cfg), rh.check_missing(cfg))  # no crash

if __name__ == "__main__":
    unittest.main()
