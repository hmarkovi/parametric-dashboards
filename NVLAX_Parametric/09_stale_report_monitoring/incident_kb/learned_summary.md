# Learned stale-report causes

88 incidents, 21 signatures.

## SIG-BUILD-CRASH-STALE-MASK (confirmed, seen 39x)
- cause: Nightly report build crashed with IndexError (boolean index did not match) in the S2T block of build_parametric_tabs.py: a boolean mask (okq) left over from the earlier SICC quadrant loop (commit b33f5695, 12-23) was applied to the differently sized prog_v array. Build exits 1 and keeps the previous report, so report, PET and site went stale (55h) while the pull itself succeeded.
- fix: Use exact_stats.group_index(prog_v) (no stale mask). Rebuild with build_daily_report.py, then refresh_snapshot.py --poll-once (never --force). Not auto-fixable: needs a code fix; triage must report build stderr (IndexError) to the owner instead of retrying.

## SIG-NO-SCHEDULED-REFRESH (confirmed, seen 8x)
- cause: Site release is only refreshed by refresh_snapshot.py; if no task runs it the site stays on the old release while R: Published is rebuilt. The default R: Parquet_store contains the NVLAX partitions only, so a plain refresh is refused by the row-shrink gate (site has cross-product partitions).
- fix: Run the scheduled refresh task; for the shrink gate use stage_complete_store.py (live release partitions + latest aggregate) into a NEW folder and publish with --store <staged>. Never --force.

## SIG-INPUT-GATE-TRANSIENT (suspected, seen 6x)
- cause: Publisher gate refused while inputs were being rewritten or report/PET pair differed by more than 2 h.
- fix: Wait for the stability window and retry the poll-once refresh; if it repeats, compare report/PET mtimes.

## SIG-AUTO-PET_STALE-SITE_BEHIND_REPORT-SITE_STALE-none (needs_review, seen 5x)
- cause: unknown - review needed
- fix: unknown

## SIG-AUTO-PET_STALE-REPORT_STALE-SITE_BEHIND_REPORT-SITE_STALE-none (needs_review, seen 5x)
- cause: unknown - review needed
- fix: unknown

## SIG-AUTO-SITE_BEHIND_REPORT-none (needs_review, seen 4x)
- cause: unknown - review needed
- fix: unknown

## SIG-AUTO-PET_STALE-REPORT_STALE-SITE_STALE-none (needs_review, seen 3x)
- cause: unknown - review needed
- fix: unknown

## SIG-AUTO-PULL_STALE-SITE_BEHIND_REPORT-SITE_STALE-daily_pull_stale (rerun needs --allow-pull and the signed-in session) (needs_review, seen 3x)
- cause: unknown - review needed
- fix: unknown

## SIG-WATCHDOG-BLIND (confirmed, seen 2x)
- cause: The 13:00 watchdog checks pull freshness only, so a stale site/report raises no alert. It also mis-picked Vmin_health.csv (no lot column) as the latest daily file, so the lot-coverage check raised CoverageCheckError every day (12-13..12-18) while reporting SUCCESS.
- fix: Use the freshness sentinel (check_freshness.py) which checks the site pointer and report age. Watchdog now only considers Vmin_YYYYMMDD.csv and runs ensure_site_current.py (stage complete store + refresh, gates on).

## SIG-AUTO-SITE_BEHIND_REPORT-publisher_input_gate_refused (needs_review, seen 2x)
- cause: unknown - review needed
- fix: unknown

## SIG-AUTO-PET_STALE-PULL_STALE-REPORT_STALE-SITE_BEHIND_REPORT-SITE_STALE-daily_pull_stale (rerun needs --allow-pull and the signed-in session) (needs_review, seen 2x)
- cause: unknown - review needed
- fix: unknown

## SIG-REPORT-NOT-REBUILT (confirmed, seen 1x)
- cause: build_daily_report.py did not run or failed, so Published report is older than the 36 h publish limit.
- fix: Check the Daily_report_logs (UTF-16) for the failing step, rerun build_daily_report.py --root <Weekly data pull>, then refresh the site.

## SIG-SESSION-LOGGED-OFF (suspected, seen 1x)
- cause: Interactive scheduled tasks run only while the user is signed in; S4U tasks cannot access R:/UNC shares.
- fix: Sign in (or keep the session), then run the daily wrapper. Long term: stored-password task or service account on an always-on host.

## SIG-DAILY-FILE-MISSING (suspected, seen 1x)
- cause: AQUA pull produced no Vmin_YYYYMMDD.csv for the day.
- fix: Check the daily log and the watchdog audit; rerun the 5AM wrapper script.

## SIG-AUTO-SITE_STALE-none (needs_review, seen 1x)
- cause: unknown - review needed
- fix: unknown

## SIG-AUTO-SITE_STALE-parquet_row_shrink_gate (needs_review, seen 1x)
- cause: unknown - review needed
- fix: unknown

## SIG-AUTO-SITE_BEHIND_REPORT-SITE_STALE-refresh_blocked (needs_review, seen 1x)
- cause: unknown - review needed
- fix: unknown

## SIG-AUTO-SITE_BEHIND_REPORT-SITE_STALE-parquet_row_shrink_gate (needs_review, seen 1x)
- cause: unknown - review needed
- fix: unknown

## SIG-AUTO-SITE_BEHIND_REPORT-parquet_row_shrink_gate (needs_review, seen 1x)
- cause: unknown - review needed
- fix: unknown

## SIG-AUTO-SITE_BEHIND_REPORT-report_size_shrink_gate (needs_review, seen 1x)
- cause: unknown - review needed
- fix: unknown

## SIG-AUTOMATION-BLIND-TO-CHILD-OUTPUT (confirmed, seen 0x)
- cause: Our own triage/ensure_site_current parsed only stdout of refresh_snapshot, whose BLOCKED json goes to stderr (exit 2). Reason read as null, so the shrink-gate staging path never ran and every run ended needs_human (2026-12-19).
- fix: Read stdout then stderr and exit code; treat missing/unparseable child output as an explicit failure. Test the real subprocess channel layout, not hand-written strings.
