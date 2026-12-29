# NVLAX stale-report monitoring (09)

Detects a stale NVLAX Parametric report/website, notifies, applies a safe auto-fix, and learns from each incident.

| Part | File |
|---|---|
| Probes + config | `tools/stale_common.py`, `config/stale_monitor.config.json` |
| Sentinel (read-only, emails) | `tools/check_freshness.py` |
| Email delivery (SMTP, Outlook, spool; de-dup, reminder, recovery) | `tools/notifier.py` |
| Triage + whitelisted auto-fix | `tools/triage_and_fix.py`, `triage_flowchart.mmd` |
| Site publish (stage complete store + refresh, idempotent) | `tools/ensure_site_current.py` |
| Learning loop | `tools/learn_from_incidents.py`, `incident_kb/` |
| Skills + agent | `skills/`, `agents/nvlax-stale-triage.agent.md`, `install_skills.ps1` |
| Task registration (preview unless `-Install`) | `register/` |
| Tests | `python -m unittest tests/test_stale_monitor.py` |

## Root cause behind the 12-18 stale site
No scheduled task ran `08_django_site/tools/refresh_snapshot.py`, and the watchdog only checks pull freshness.
Also, a plain refresh is refused by `parquet_row_shrink_gate`: the R: Parquet store holds NVLAX partitions only,
while the site is complete. Fix = stage a complete store (`stage_complete_store.py`) and publish with `--store`.

## Setup (done 12-18)
1. `notify` in `config/stale_monitor.config.json`: SMTP relay `smtp.intel.com:25`, sender and recipient = the owner. Without SMTP, Outlook COM is used, then a spool file in `%LOCALAPPDATA%\NVLAX\StaleMonitor\outbox`.
2. Site publish is event-driven, not polled: `ensure_site_current.py` runs at the end of the 5AM wrapper (`run_nvlax62a0h25_daily_full_analysis.ps1`, after the report build; `-SkipSitePublish` to opt out) and again from the 13:00 watchdog (`watch_nvlax62a0h25_daily_health.ps1`). It publishes only when the site is behind a fresh report and exits 2 (skip) when the pull/report/PET is stale. The old hourly task `NVLAX Site Snapshot Refresh Hourly` is disabled (`register_nvlax_snapshot_refresh_task.ps1` stays as a manual fallback).
3. `register\register_nvlax_stale_sentinel_task.ps1 -Install -WithTriage`: sentinel every 30 min, triage every 2 h. Run it on an always-on host for session independence. S4U cannot reach R:/UNC.
4. `install_skills.ps1` exposes the skills and agent in `.github`.

Thresholds are hours (default 30). Never use `--force` on the publisher.
