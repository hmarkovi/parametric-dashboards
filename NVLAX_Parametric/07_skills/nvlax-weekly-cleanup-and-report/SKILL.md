---
name: nvlax-weekly-cleanup-and-report
description: One-shot NVLAX routine. Clean the weekly data in R:\Products\NVL\NVL-AX\Weekly data pull, sort it per Class TP into By-Class-TP-final (with validation and per-TP/lot unit-count gate), then rebuild and publish the NVLAX Parametric Tracking HTML report. Trigger on "clean and sort weekly data and run the HTML analysis", "weekly cleanup and report".
---

## Purpose

Run the complete weekly NVLAX routine in one go: cleanup + per-Class-TP sort + mandatory data-integrity validation, then the HTML report. This skill is self-contained and supersedes `nvlax-weekly-pilot-cleanup` (same engine, same validator, same rules, plus the per-(TP, lot) unit-count gate).

## Fast prompt

`Use nvlax-weekly-cleanup-and-report`

## Entry points

- Cleanup engine: `Scripts/data-pulling/weekly-aqua-pull/start_nvlax_weekly_pilot_cleanup.ps1` (wraps `start_nvlh_weekly_pilot_cleanup.ps1`)
- Validator: `Scripts/data-pulling/weekly-aqua-pull/validate_weekly_cleanup.py` (exit code 0 = ALL OK)
- Report: `Scripts/parametric-analysis/parametric-tabs/build_daily_report.py`
- Defaults: WeeklyRunsDir `R:\Products\NVL\NVL-AX\Weekly data pull`, RetainedFolderName `By-Class-TP-final`, ManifestFolderName `pilot_cleanup_manifests`.

## Rules that must never be dropped

### Merge policy (per cell, never whole row)
- Row key = `VISUAL_ID` + `LOTFROMFS` (upper-cased, trimmed). A different `LOTFROMFS` is a different row: both are kept.
- Same key: the newest non-empty cell wins; empty cells are filled from older rows. Changed cells are listed in `pilot_cleanup_manifests\WWnn_YYYY_conflicts.csv`.
- Weeks are merged oldest to newest, daily files in date order. Headers are the union of the retained file and every contributing source file.
- Rows with a blank program name, an unmapped program or a blank key are never dropped silently: they are listed under `SkippedRows` in the week manifest and fail validation.

### Validation gate (independent Python validator, run per week after the merge)
expected = pre-merge retained snapshot overlaid with the week's source files in date order; retained must match it exactly.
- no row or column missing, no duplicate keys
- no non-empty cell lost, emptied or changed; no unexplained row, column or value
- no `~` placeholder in AT_REF columns
- program -> file mapping checked independently (longest retained-file-stem prefix vs engine regex)
- no source row with a blank program or key
- **per (TP, lot) unit-count gate (`lot_count_mismatch`)**: every unique source unit (VISUAL_ID + LOT) of the lot is in the retained file, and the retained file never holds fewer units for a lot than it did before the merge. Any mismatch fails the validation.
- details: `WWnn_YYYY_validation.json` and `WWnn_YYYY_validation.lots.csv` (columns: tp, lot, baseline_units, source_units, source_units_in_retained, retained_rows_for_lot, status).

### Delete gate
- Originals (`Vmin_YYYYMMDD.csv`, `_raw_*`, `*_clean.csv`, `_ilas_weekly_*`) are deleted only with `-DeleteOriginals`, only for a week whose validation passed.
- `-SkipValidation` together with `-DeleteOriginals` is refused.
- Never pass `-DeleteOriginals` unless the user explicitly asks (destructive).

## Automation ownership (all tasks must run from `parametric-dashboards`, never from the old `NVLH_Parametric-main` copy)

| Step | Scheduled task | Script chain |
|---|---|---|
| Data pull + report | `NVLAX62A0H25 Daily Full Analysis 5AM` | `run_nvlax62a0h25_daily_full_analysis.ps1` -> `aqua_nvlax_weekly_pull.ps1` (+ `nvlax_atref_helpers.ps1`) -> `build_daily_report.py` |
| Pull watchdog | `NVLAX62A0H25 Daily Health Check 1300` | `watch_nvlax62a0h25_daily_health.ps1` (freshness only) |
| Weekly cleanup + per-TP sort | `NVLAX_Weekly_Cleanup_Thu_0500` | `run_nvlax_weekly_cleanup_scheduled.ps1` -> `start_nvlax_weekly_pilot_cleanup.ps1` -> engine + `validate_weekly_cleanup.py` (no `-DeleteOriginals`; exits 1 if any week fails validation) |
| TP characterization | `NVLAX_TP_Characterization_Daily` | `run_tp_characterization_daily.ps1` |

The tasks run with Interactive logon (S4U cannot reach network shares). After moving or editing scripts, re-run the matching `register_*.ps1` from this repo.

## All-bin daily pull (Bin 100 + Bin 14)

The daily pull no longer relies on the saved report (which also required later operations and therefore returned Bin 100 units only). It uses `config\NVLAX_6248only_AllBins_ReportConfig.txt` (AQUA `-ReportConfig`, only operation 6248) with `-KeepBin14`: units of Bin 100 (INTERFACE_BIN_CLASSHOT = 1) and Bin 14 (FUNCTIONAL_BIN_CLASSHOT = 14*) keep all data, every other bin is only counted in `<root>\Unit_counts_by_lot.csv` (Program, Lot, Facility, TotalUnits, Bin100, Bin14, OtherBins, OtherBinDetail, AsOf; an existing larger lot count is never replaced by a smaller one from a partial lookback window). `build_daily_report.py` passes that file to the builder (Overview columns: Bin 14 units, All units under TP; per-lot table). The 13:00 watchdog verifies coverage with the same config and the same keep-bin rule. `-LegacyBin100Only` on the wrapper / watchdog restores the old behaviour. Good units always mean Bin 100 units; Bin 14 units are shown as red asterisks and excluded from summary statistics. NVLAX62A0H12A0 is not a POR TP and is not tracked.

## AT_REF `~` regression

Daily files must not contain `~`-joined values in AT_REF columns (SUMMARY-RESULTS excluded); the pull collapses them to the first numeric segment (`nvlax_atref_helpers.ps1`). If the validator reports `tilde_in_at_ref_columns`, run `python normalize_daily_atref.py --root "<root>"` (idempotent, backups in `_atref_backfill_backup`), then re-run the affected weeks. Do not use `-SkipValidation`.

## Build gate

If any week fails validation, do not run the HTML build.

## Steps (run in order, report each result)

0. **Pre-flight (locks).** Test that every `By-Class-TP-final\*.csv` can be opened exclusively; a file open in JMP or Excel makes the engine stop half-way (the weeks already written are merged but not validated).
   ```powershell
   Get-ChildItem "R:\Products\NVL\NVL-AX\Weekly data pull\By-Class-TP-final" -Filter *.csv | ForEach-Object {
     try { $s=[IO.File]::Open($_.FullName,'Open','ReadWrite','None'); $s.Close() } catch { "LOCKED: $($_.Name)" } }
   ```
   If anything is locked, stop and ask the user to close it.
1. **Work weeks.** Derive from the `Vmin_YYYYMMDD.csv` files still in the root using ISO weeks (`WWnn_YYYY`), from the oldest unmerged daily file to the newest (e.g. `WW45_2026`, `WW46_2026`). Re-running a week is safe (per-cell merge is repeatable).
2. **Cleanup + per-TP sort + validation** (from `c:\Users\hmarkovi\Downloads\parametric-dashboards`). No `-DeleteOriginals`:
   ```powershell
   & ".\Scripts\data-pulling\weekly-aqua-pull\start_nvlax_weekly_pilot_cleanup.ps1" -WorkWeeks @("WW45_2026","WW46_2026") -MaxWorkWeeks 2 -PythonExe "C:\Users\hmarkovi\AppData\Local\Programs\Python\Python312\python.exe" *> C:\temp\cleanup_log.txt
   ```
   Takes several minutes: run it in the background with a log and poll the log (`exit=` line / `Validation PASSED`).
   - If the engine exits non-zero (e.g. locked file): fix the cause and re-run the same weeks. Do not delete anything.
3. **Report the validation result** for every week: `Validation PASSED/FAILED`, `RESULT: ALL OK`, conflicts count, and the per-(TP, lot) table from `WWnn_YYYY_validation.lots.csv` (baseline vs source vs retained units, status). All lots must be OK; otherwise stop and do not build.
4. **HTML report** (from `Scripts\parametric-analysis\parametric-tabs`; takes several minutes: redirect to a log and poll):
   ```powershell
   Set-Location "c:\Users\hmarkovi\Downloads\parametric-dashboards\Scripts\parametric-analysis\parametric-tabs"
   python build_daily_report.py
   ```
   Merges `By-Class-TP-final` + not-yet-organised dailies + cross-product parquet, builds the report and publishes it. `--publish-only` re-publishes the last build.
5. **Verify** with headless Edge (no `ReferenceError|TypeError|SyntaxError` in the dumped DOM).
6. **Reply** with the cleanup/validation result and the link:
   `file:///R:/Products/NVL/NVL-AX/Parametric%20tools%20automation/Published/NVLAX_Parametric_Tracking_LATEST.html`

## Optional / only on request

- **Delete originals:** re-run step 2 with `-DeleteOriginals` (validator-gated), then the full audit of the whole retained folder against a pre-merge safety backup:
  ```powershell
  python validate_weekly_cleanup.py --retained-dir "<root>\By-Class-TP-final" --baseline-dir "<root>\_organize_safety_backup_*\By-Class-TP-final" --report "<root>\audit.json" --sources <all Vmin_YYYYMMDD.csv in date order>
  ```
  Exit code 0 = ALL OK. Always report it.
- **Parquet store:** add `-UpdateParquetStore` to the engine call (runs `weekly_parquet_store.py run`: ingest, retention report, single HTML; `-ParquetMaxUnits` default 15000).
- **Rebuild / recovery:** stage the pre-merge retained files in `<staging>\By-Class-TP-final`, copy the original `Vmin_YYYYMMDD.csv` files to `<staging>`, run the engine with `-WeeklyRunsDir <staging>` (no `-DeleteOriginals`), check the validator output, then swap the staged retained files into the real folder (keep the old ones as backup).
- **Scheduling:** Thursday 05:00 cleanup via `Scripts/data-pulling/weekly-aqua-pull/register_nvlax_weekly_thursday_cleanup_task.ps1`.
