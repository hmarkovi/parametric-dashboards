---
name: nvlax-incident-learning
description: Learn from NVLAX stale-report incidents. Use after any stale report/site incident (including past ones), when asked what usually causes staleness, or to add a new cause to the troubleshooting knowledge base.
---

# NVLAX incident learning

Knowledge base: `NVLAX_Parametric/09_stale_report_monitoring/incident_kb/`
- `incidents.jsonl`: one JSON line per incident (appended automatically by `triage_and_fix.py`; add manual incidents by hand with `"source": "manual"`).
- `signatures.json`: known causes (`id`, `codes`, `reason`, `cause`, `fix`, `count`, `status`).
- `learned_summary.md`: generated overview.

## Procedure
1. Record the incident: timestamp, finding codes, what was tried, outcome, and the confirmed cause. Use the real blocking reason code from `refresh-audit.jsonl` (`%LOCALAPPDATA%\NVLAX\SiteSnapshotRefresh`).
2. Run `python tools/learn_from_incidents.py`. It recomputes counts and adds unknown patterns as `needs_review`.
3. For each `needs_review` signature fill in `cause` and `fix` from evidence (logs, audit lines, timestamps) and set status `suspected` or `confirmed`. Do not invent causes.
4. If a cause can be detected earlier, add a probe to `tools/stale_common.py` and a test; if it has a safe automatic fix, add it to the whitelist in `triage_and_fix.py` and the flowchart.
5. Keep `skills/nvlax-stale-report-triage/SKILL.md` key facts in sync.

Rule: confirm before promoting a `suspected` cause to an automatic action.
