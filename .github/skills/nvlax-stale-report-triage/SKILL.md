---
name: nvlax-stale-report-triage
description: Triage and safely fix a stale NVLAX Parametric report or website. Use when the site/report looks stale, a "[NVLAX] ALERT" email arrived, refresh_snapshot is blocked (parquet_row_shrink_gate, report_stale, publisher_input_gate_refused), or the daily pull/report did not run.
---

# NVLAX stale report triage

Source of truth: `NVLAX_Parametric/09_stale_report_monitoring/` (flowchart: `triage_flowchart.mmd`).

## Procedure
1. Run the read-only check: `python tools/check_freshness.py --no-notify`. Findings: `SITE_STALE`, `SITE_BEHIND_REPORT`, `REPORT_STALE`, `PET_STALE`, `PULL_STALE`, `*_UNREACHABLE`.
2. Plan without changing anything: `python tools/triage_and_fix.py --dry-run --no-notify`.
3. Apply the safe auto-fix: `python tools/triage_and_fix.py` (max 2 attempts, verifies by re-probing, records the incident, sends the outcome email).
4. Look up the matching signature in `incident_kb/signatures.json` (and `learned_summary.md`). If the outcome is `needs_human`, follow the signature's `fix` text and report what was found.
5. After any new or surprising cause run `python tools/learn_from_incidents.py`, then edit the new `needs_review` signature with the confirmed cause and fix.

## Whitelist (only these)
rebuild report (`build_daily_report.py --root`), `refresh_snapshot.py --poll-once` (dry-run first), `stage_complete_store.py` into a NEW folder then `refresh_snapshot.py --store <staged>`, rerun the daily pull only with `--allow-pull`.

## Never
`--force` on the publisher, manual copies into the site share or `CURRENT.json` edits, deleting releases, re-registering tasks, IIS changes, S4U tasks that need R:/UNC.

## Key facts
- Site serves the release named in `CURRENT.json`; only `refresh_snapshot.py` updates it, and nothing updates it unless the scheduled refresh task exists.
- `parquet_row_shrink_gate` is a correct refusal when the R: store (NVLAX only) is smaller than the complete site store; stage a complete store instead of forcing.
- Daily report logs are UTF-16; read them with Python `encoding="utf-16"`.
- Interactive tasks need a signed-in session; S4U cannot reach R:/UNC.
