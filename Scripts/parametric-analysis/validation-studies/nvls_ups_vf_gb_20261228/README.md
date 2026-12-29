# NVLS UPS/VF Guardband — 2026-12-28

## Current status

- Selected a deterministic random sample of 500 distinct Visual IDs from `prod=NVLS7` in `R:\Products\NVL\NVL-AX\Weekly data pull\2026_41_NVLS_NVLHX_data_comper.csv`.
- All 500 selected IDs have a source CLASSHOT lot; they span 68 unique lots. The batch pull constrains each requested Visual-ID batch to its corresponding source lots, with no date filter.
- Cohort source has 47,669 NVLS7 rows / unique Visual IDs. Selection seed: `20261228-NVLS7-500`.
- The source file does not contain CLASSHOT program `NVLS763C0H03U30S645`; its NVLS rows use other program names.
- Exact-program + selected-ID AQUA query returned “Report completed without any result.”
- AQUA's direct `dataSampling=500` request failed because this report FilterSet requires a time range when no explicit units/lots are supplied. User requested no day filter, so no time range was added.
- The user specified selected Visual IDs as the cohort filter and no test-day restriction. A focused, no-date query using only the selected IDs and UPSVF/FV_MODEL_FINAL token config did not return an output during the first run window.
- No-date AQUA pulls using the selected IDs, then their 68 source lots, remained at “Waiting for AQUA to prepare report results” without creating a CSV. A single-ID/single-lot probe behaved the same way. These client runs were stopped; no raw output or real-data GB summary is available.
- The calculator passed an end-to-end synthetic check: two selected units produced median GB values of 150 mV at 1.2 GHz and 155 mV at 2.8 GHz, with count 2 at each point. These are test values, not NVLS production results.

## Artifacts

The R: output folder contains the selected-ID CSV/TXT, argument string, and sample manifest. The local scripts are:

- `select_nvls_units.py` — deterministic SHA-256-ranked sample, stable across Python versions.
- `pull_nvls_ups_vf.ps1` — AQUA CLI pull wrapper; defaults to the exact requested program and supports visual-ID or AQUA sampling modes.
- `pull_selected_id_batches.ps1` — retries selected Visual IDs in smaller batches without date filtering.
- `pull_nvls_selected_lots.ps1` — pulls the 68 source lots without a date filter; downstream calculation restricts back to the 500 selected Visual IDs.
- `NVLS_UPSVF_FV_MODEL_FINAL_6248_ReportConfig.txt` — focused AQUA config for unit session metadata, parsed UPSVF, and all `FV_MODEL_FINAL[*]` tokens.
- `calculate_nvls_guardband.py` — calls the existing NVLAX `tracking_table.guardband()` implementation; it keeps program/domain/frequency rows separate and optionally accepts a selected-ID file.

## Guardband semantics

The canonical NVLAX method was verified with a hand-checkable synthetic example. For each UPS domain/vector core/frequency, it rejects UPS Vmin outside the open interval (0.2, 1.8) V, maps the vector position to the matching FV model core, ignores FV `-9999` sentinels, requires repeated segments at a frequency to agree, carries forward the maximum prior UPS Vmin by increasing frequency, computes `(FV_MODEL_FINAL - carried UPS Vmin) * 1000` mV, and reports the median and contributing count by program/domain/frequency.
