---
name: nvlax-site-snapshot-refresh
description: Check for and publish a stable, newly generated NVLAX Parametric Tracking dashboard snapshot to the Django website; manually poll once or wait for a report build to finish.
---

# NVLAX site snapshot refresh

Use this skill when the user asks to refresh/poll the NVLAX website snapshot, publish the newly generated dashboard, or wait for a manual report build to finish.

## Architecture

- Source production remains the existing daily report workflow in the canonical `parametric-dashboards` repository.
- The IIS app reads an immutable local snapshot from `\\HAGWWW1306.ger.corp.intel.com\binsplit-parametric$\data-selfservice-20261215`; the workstation performs refreshes because the IIS identity is denied access to source shares.
- Use only `NVLAX_Parametric/08_django_site/tools/refresh_snapshot.py`. It delegates the release write, checksum verification, row/size gates, and final `CURRENT.json` switch to `publish_to_site.py`.
- Do not rebuild report inputs, run AQUA, modify the published folder, copy files manually, or use `--force`.

## Modes

- **Poll once** (default for manual refresh): invoke `refresh_snapshot.py --poll-once`. It waits for the report, optional PPT report, and all Parquet partitions to remain stable for two minutes; publishes only if the stable hashes differ from the active release.
- **Wait for a manual build**: invoke `refresh_snapshot.py --wait-for-change --timeout-minutes 120`. It waits until the published report timestamp advances, then applies the same stability and freshness gates.
- **Dry run**: add `--dry-run`; it runs stability and publisher gates but writes no release.
- **Hourly task setup** is separate and never automatic. The user must explicitly request installation of `Scripts/utility/register_nvlax_snapshot_refresh_task.ps1` with `-Install`. The task uses the user's interactive Windows identity and only runs while that user is signed in; do not replace an existing task without explicit approval and `-ReplaceExisting`.

## Guardrails

1. Run from `C:\Users\hmarkovi\Downloads\parametric-dashboards`, the canonical dashboard project—not the older `NVLH_Parametric-main` automation copy.
2. Default source locations and site data path come from the script. Do not silently substitute mapped drives or other report variants.
3. The report must be no more than 36 hours old. If stale, missing, changing, unreadable, or not checksum-stable, stop and report the blocked status; never force through.
4. Parquet and report freshness are separate. Report the report build timestamp and newest Parquet source timestamp from the selected snapshot manifest/audit; do not describe an old Parquet partition as fresh because the report is new.
5. The publisher preserves immutable prior releases (10 by default) and changes the active pointer last. Do not delete old releases manually.
6. No report rows, source data, credentials, cookies, or user lists in the audit. Do not display exception messages that could disclose paths; use the sanitized status and error type.
7. Do not register/re-register a scheduled task, change task identity, or make IIS changes unless specifically requested.

## Procedure

1. If waiting for a manual run, ask whether the report builder has started if it is unclear. Do not start it.
2. From the canonical project, run the poll-once or wait-for-change mode. For the first setup, run `--dry-run` first and inspect the sanitized gate output.
3. A `published` result means a release was created; `unchanged` means source hashes already match; `blocked` means no pointer switch occurred. Never interpret a nonzero exit as a successful refresh.
4. Verify owner-authenticated `/health/` reports `mode=release`, `published_found=true`, `checks.published.ok=true`, and `checks.parquet.ok=true`. Verify `/report/latest/` returns HTTP 200 and anonymous requests remain HTTP 401. Do not fetch or print report contents.
5. Report active release ID, report build time, newest Parquet partition time, status, and any gate failure. Link the dashboard with `https://binsplit-parametric.intel.com/`.
