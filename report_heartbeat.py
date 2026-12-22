#!/usr/bin/env python3
"""Report-delivery heartbeat.

Daily report jobs call `report_heartbeat.py touch <name>` after delivering.
watcher_coverage.py imports check_missing(): past a configured local deadline
hour, any expected report without today's heartbeat alerts once per day.

Config comes from the "report_heartbeat" section of the watcher-coverage
config: {dir, timezone, expected[], deadline_hour, start_date}.
Standalone CLI reads the same config file (--config).
"""
import argparse, json, os, sys, time
from datetime import datetime
from zoneinfo import ZoneInfo

def _tz(cfg):
    return ZoneInfo(cfg.get("timezone", "UTC"))

def today(cfg, at=None):
    return (at or datetime.now(_tz(cfg))).strftime("%Y-%m-%d")

def touch(cfg, name):
    d = os.path.expanduser(cfg["dir"])
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"{name}.json")
    data = {"report": name, "last_delivered_date": today(cfg),
            "last_delivered_epoch": int(time.time())}
    with open(path, "w") as f:
        json.dump(data, f, indent=2)
    return path

def check_missing(cfg, at=None):
    """Names of expected reports missing today's heartbeat past deadline."""
    now = at or datetime.now(_tz(cfg))
    if cfg.get("start_date") and today(cfg, now) < cfg["start_date"]:
        return []
    if now.hour < int(cfg.get("deadline_hour", 11)):
        return []
    d = os.path.expanduser(cfg["dir"])
    missing = []
    for name in cfg.get("expected", []):
        try:
            with open(os.path.join(d, f"{name}.json")) as f:
                if json.load(f).get("last_delivered_date") == today(cfg, now):
                    continue
        except Exception:
            pass
        missing.append(name)
    return missing

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.environ.get(
        "WATCHER_COVERAGE_CONFIG", "watcher-coverage.json"))
    ap.add_argument("cmd", choices=["touch", "check"])
    ap.add_argument("name", nargs="?")
    a = ap.parse_args()
    cfg = json.load(open(a.config))["report_heartbeat"]
    if a.cmd == "touch":
        if not a.name:
            sys.exit("usage: report_heartbeat.py touch <name>")
        print(touch(cfg, a.name))
    else:
        print(json.dumps(check_missing(cfg)))
