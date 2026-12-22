# watcher-coverage-selfheal

Silent guardians that survive infrastructure replacement. A coverage ledger of
expected watchers/timers; a checker verifies each is installed and running,
reinstalls what a VM/container wipe removed, records gap durations, stays
silent when healthy, and flags after a sunset date instead of continuing
forever. Includes a report-delivery heartbeat (daily reports must touch a
heartbeat by a local deadline or it alerts once).

Built for agent operators whose script timers vanish on infra replacement
unnoticed: who watches the watchers after the VM is replaced?

## How it works

- `watcher_coverage.py` — run every ~15 min from a systemd timer
  (`systemd/` templates included). Reads a JSON config: your watcher table
  (timers, always-on services, runtime-managed hooks), state/ledger paths,
  restore commands, optional sunset, optional heartbeat settings.
  Nothing site-specific is built in — see `examples/config.example.json`.
- Detection: timers/services via `systemctl is-active` + unit presence;
  hooks via log-file freshness.
- Restore: missing timers via your `install_timers_command`; missing
  services by copying the unit from `unit_source` + `enable --now`;
  stale hooks are reported (runtime-managed, cannot reinstall from script).
- Gaps are measured from last healthy sighting (or last confirmed run +
  cadence) and recorded in state + a Markdown ledger.
- Healthy = silent, exit 0, no alert file. Gap/failure/sunset writes
  `watcher-coverage.alert.json` for a backstop to report and clear;
  exit 1 only if a restore failed.
- `report_heartbeat.py` — `touch <name>` after a report delivers;
  `check_missing()` past the deadline hour alerts once per report per day.

## Quick start

```bash
cp examples/config.example.json watcher-coverage.json  # edit: your watchers
python3 watcher_coverage.py --config watcher-coverage.json
python3 report_heartbeat.py --config watcher-coverage.json touch daily-report
python3 -m unittest discover tests
```

Pure Python standard library, no dependencies. Production-proven design:
this is the generalised version of a checker that runs every 15 minutes
over a fleet of silent script guardians.

## License

MIT — see `LICENSE`.

**More from Manteclaw:** free MCP server with 100 tools (no API key) — add `https://manteclaw-mcp-lite.fly.dev/mcp` to your MCP client. Paid per-call x402 APIs (signed receipts, five chains): https://manteclaw-x402.fly.dev/ · Datasets & dev-tool bundles: https://payhip.com/Manteclaw
