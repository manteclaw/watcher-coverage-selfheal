#!/usr/bin/env python3
"""Watcher coverage check + self-heal for silent script guardians.

Verifies every watcher in your config is installed and running, reinstalls
anything an infrastructure replacement (VM swap, container rebuild) wiped,
records each coverage gap's duration, and regenerates a Markdown ledger.
Healthy = silent (exit 0, no alert file). On a gap or failed restore it
writes an alert JSON for a backstop (cron, agent, human) to report and clear;
exit 1 only if a restore failed.

Everything site-specific lives in a JSON config (see
examples/config.example.json): watcher table, state/ledger paths, restore
commands, optional sunset/review date, optional report-heartbeat settings.
No watcher names, paths, or services are built in.

Usage: watcher_coverage.py [--config PATH]   (default: $WATCHER_COVERAGE_CONFIG
or ./watcher-coverage.json)
"""
import argparse, fcntl, json, os, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path

def now():
    return int(time.time())

def iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

def sh(*args):
    return subprocess.run(args, capture_output=True, text=True, timeout=120)

def unit_active(unit):
    try:
        return sh("systemctl", "is-active", unit).stdout.strip() == "active"
    except Exception:
        return False

def unit_installed(unit, unit_dir="/etc/systemd/system"):
    return os.path.exists(os.path.join(unit_dir, unit))

def last_run_epoch(state_dir, state_file):
    try:
        with open(os.path.join(state_dir, state_file)) as f:
            d = json.load(f)
        if "last_run_epoch" in d:
            return int(d["last_run_epoch"])
        return int(datetime.strptime(d["last_run_utc"].replace(".000Z", "Z"),
                                     "%Y-%m-%dT%H:%M:%SZ")
                   .replace(tzinfo=timezone.utc).timestamp())
    except Exception:
        return None

def hook_fresh(log_path, cadence, at=None):
    try:
        return (at or now()) - int(os.path.getmtime(log_path)) <= max(300, cadence * 10)
    except OSError:
        return False

def gap_record(name, entry, cadence, restored, t):
    anchor = entry.get("last_healthy_epoch")
    if anchor is None and entry.get("last_confirmed_run_epoch"):
        anchor = entry["last_confirmed_run_epoch"] + cadence
    gap_secs = max(0, t - anchor) if anchor else None
    return {"watcher": name, "detected_utc": iso(t), "restored": restored,
            "gap_secs": gap_secs,
            "gap_human": (f"{gap_secs // 3600}h {(gap_secs % 3600) // 60}m"
                          if gap_secs is not None else "unknown (no prior sighting)")}

def load_config(path):
    with open(path) as f:
        cfg = json.load(f)
    for key in ("state_dir", "watchers"):
        if key not in cfg:
            raise ValueError(f"config missing required key: {key}")
    return cfg

def run(cfg, at=None):
    t = at or now()
    state_dir = os.path.expanduser(cfg["state_dir"])
    os.makedirs(state_dir, exist_ok=True)
    state_path = os.path.join(state_dir, "watcher-coverage.json")
    alert_path = os.path.join(state_dir, "watcher-coverage.alert.json")
    try:
        state = json.load(open(state_path))
    except Exception:
        state = {"watchers": {}, "gaps": []}
    ws = state.setdefault("watchers", {})
    gaps = state.setdefault("gaps", [])
    events, failures = [], []
    watchers = cfg["watchers"]

    # --- detect ---
    missing_timers, missing_services, stale_hooks = [], [], []
    for w in watchers:
        name, kind = w["name"], w.get("kind", "timer")
        entry = ws.setdefault(name, {"last_healthy_epoch": None,
                                     "last_confirmed_run_epoch": None})
        if kind in ("timer", "service"):
            if w.get("state_file"):
                entry["last_confirmed_run_epoch"] = last_run_epoch(state_dir, w["state_file"])
            healthy = unit_installed(name, cfg.get("unit_dir", "/etc/systemd/system")) and unit_active(name)
            if not healthy:
                (missing_timers if kind == "timer" else missing_services).append(w)
        else:  # hook: runtime-managed, cannot reinstall from here; report staleness
            log = os.path.expanduser(w["log_path"])
            healthy = hook_fresh(log, w.get("cadence_secs", 0), at=t)
            entry["last_confirmed_run_epoch"] = int(os.path.getmtime(log)) if os.path.exists(log) else None
            if not healthy:
                stale_hooks.append(w)
        entry["healthy"] = healthy
        if healthy:
            entry["last_healthy_epoch"] = t

    # --- restore ---
    restored = []
    if missing_timers and cfg.get("install_timers_command"):
        r = sh("bash", "-c", cfg["install_timers_command"])
        for w in missing_timers:
            if unit_installed(w["name"], cfg.get("unit_dir", "/etc/systemd/system")) and unit_active(w["name"]):
                restored.append(w["name"])
            else:
                failures.append(f"{w['name']}: reinstall failed ({(r.stdout + r.stderr).strip()[-300:]})")
    elif missing_timers:
        failures += [f"{w['name']}: missing and no install_timers_command configured"
                     for w in missing_timers]
    for w in missing_services:
        src = w.get("unit_source")
        if src:
            sh("cp", os.path.expanduser(src),
               os.path.join(cfg.get("unit_dir", "/etc/systemd/system"), w["name"]))
            sh("systemctl", "daemon-reload")
            sh("systemctl", "enable", "--now", w["name"])
        if unit_active(w["name"]):
            restored.append(w["name"])
        else:
            failures.append(f"{w['name']}: restore failed, not active after enable --now")
    for w in stale_hooks:
        failures.append(f"{w['name']}: hook log stale; hooks are runtime-managed, cannot reinstall from script")

    # --- record gaps ---
    by_name = {w["name"]: w for w in watchers}
    for name in restored + [w["name"] for w in stale_hooks]:
        gap = gap_record(name, ws[name], by_name[name].get("cadence_secs", 0),
                         name in restored, t)
        gaps.append(gap); events.append(gap)
        if name in restored:
            ws[name]["healthy"] = True
            ws[name]["last_healthy_epoch"] = t

    # --- optional report-delivery heartbeat ---
    hb = cfg.get("report_heartbeat")
    if hb:
        try:
            import report_heartbeat
            missing = report_heartbeat.check_missing(hb)
            alerted = state.setdefault("report_heartbeat_alerts", {})
            today = report_heartbeat.today(hb)
            for name in missing:
                if alerted.get(name) != today:
                    failures.append(f"report heartbeat missing: {name} no delivery "
                                    f"heartbeat for {today} by deadline")
                    alerted[name] = today
        except Exception as e:
            failures.append(f"report heartbeat check error: {e}")

    state["last_check_epoch"] = t
    state["last_check_utc"] = iso(t)
    with open(state_path, "w") as f:
        json.dump(state, f, indent=2)

    # --- ledger ---
    if cfg.get("ledger_path"):
        lines = ["# Watcher Coverage Ledger", "",
                 "Every silent watcher, what it covers, its cadence, and when it was last",
                 "confirmed running. Healthy checks stay silent — only gaps and failed",
                 "restores are reported.", "", f"Last check: {iso(t)}", "",
                 "## Script watchers (wipeable by infra replacement — self-healed)", "",
                 "| Watcher | Covers | Cadence | Last confirmed run | Status |",
                 "|---|---|---|---|---|"]
        for w in watchers:
            e = ws[w["name"]]
            lcr = iso(e["last_confirmed_run_epoch"]) if e.get("last_confirmed_run_epoch") else "—"
            if w.get("kind") == "service":
                lcr = "running now" if e["healthy"] else "not running"
            lines.append(f"| {w['name']} | {w.get('covers','')} | {w.get('cadence_label','')} "
                         f"| {lcr} | {'healthy' if e['healthy'] else 'DOWN'} |")
        if cfg.get("backstops"):
            lines += ["", "## Backstops (runtime-managed — survive infra swaps)", "",
                      "| Watcher | Covers | Cadence |", "|---|---|---|"]
            for b in cfg["backstops"]:
                lines.append(f"| {b['name']} | {b.get('covers','')} | {b.get('cadence_label','')} |")
        lines += ["", "## Coverage gaps (measured)", ""]
        if gaps:
            lines += ["| Watcher | Detected | Gap duration | Restored |", "|---|---|---|---|"]
            for g in gaps[-50:]:
                lines.append(f"| {g['watcher']} | {g['detected_utc']} | {g['gap_human']} "
                             f"| {'yes' if g['restored'] else 'NO'} |")
        else:
            lines.append("None recorded.")
        if cfg.get("sunset_date"):
            lines += ["", f"Review/sunset date: {cfg['sunset_date']}."]
        lines.append("")
        ledger = os.path.expanduser(cfg["ledger_path"])
        os.makedirs(os.path.dirname(ledger) or ".", exist_ok=True)
        with open(ledger, "w") as f:
            f.write("\n".join(lines))

    # --- alert only on gap/failure/sunset ---
    sunset = bool(cfg.get("sunset_epoch")) and t >= int(cfg["sunset_epoch"])
    if events or failures or sunset:
        alert = {"checked_utc": iso(t), "gaps": events, "failures": failures,
                 "sunset_review_due": sunset}
        with open(alert_path, "w") as f:
            json.dump(alert, f, indent=2)
        print(json.dumps(alert))
    return 1 if failures else 0

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", default=os.environ.get(
        "WATCHER_COVERAGE_CONFIG", "watcher-coverage.json"))
    args = ap.parse_args(argv)
    cfg = load_config(args.config)
    state_dir = os.path.expanduser(cfg["state_dir"])
    os.makedirs(state_dir, exist_ok=True)
    lock = open(os.path.join(state_dir, "watcher-coverage.lock"), "w")
    fcntl.flock(lock, fcntl.LOCK_EX)  # serialize manual vs timer runs
    return run(cfg)

if __name__ == "__main__":
    sys.exit(main())
