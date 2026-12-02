---
name: unit-selection-pvt
description: Select NVLAX units for PVT / DOE inspection from a unit-selection CSV versus the general population (By-Class-TP-final). Builds (1) a tail-unit HTML report (SICC V1, Vmin and DTS per domain vs UPM, 15 suggested tail units, Passed/Failed reference rows, Vmin fallback frequency) and (2) a 5-unit SICC/CDYN range selection (high / typical / low across all domains). Trigger on "tail unit selection", "units for PVT", "DOE unit selection", "SICC CDYN range units".
---

## Quick Prompt

`Use unit-selection-pvt: <request>`

Examples:
- `Use unit-selection-pvt: rebuild the tail unit report for the 2026_46 selection list`
- `Use unit-selection-pvt: pick 5 more units spanning SICC and CDYN high / typical / low, excluding the suggested tail units`

## Contents

| File | Purpose |
|---|---|
| `scripts/build_tail_unit_selection.py` | Tail-unit report: HTML + 3 CSVs |
| `scripts/select_sicc_cdyn_units.py` | SICC / CDYN range selection (5 units) or, with `--units`, report for user-supplied units: HTML + CSVs |

Run with Python 3.12 (`C:\Users\hmarkovi\AppData\Local\Programs\Python\Python312\python.exe`; needs pandas, numpy, plotly). Both scripts take no required arguments; paths are constants at the top of each file. Run order: tail report first (the SICC/CDYN script reads its `_suggested.csv` to exclude those units).

```powershell
python scripts\build_tail_unit_selection.py
python scripts\select_sicc_cdyn_units.py
```

Keep the two outputs separate: never write the SICC/CDYN selection into the tail-unit report folder or overwrite its HTML.

## Inputs

- Selection CSV: `R:\Products\NVL\NVL-AX\Analysis\Unit selection PVT\2026_46_units for selection raw data.csv` (column `Group` = To choose from / Passed / Failed; one unit can have several rows).
- Population: `R:\Products\NVL\NVL-AX\Weekly data pull\By-Class-TP-final\NVLAX62A0H25H00S6.csv` and `NVLAX62A0H25G0.csv`.
- Tail report only: latest `By-Class-TP-final_ALL\Vmin_ByClassTP_ALL_*.csv` (selected units' Vmin plus matching 25H00/25G00 rows added to the population; deduped on VID + Lot, selected units excluded).
- CDYN exists only in the two population CSVs and the selection CSV, not in the `_ALL` file.

## Outputs

- Tail report, in `R:\Products\NVL\NVL-AX\Analysis\Unit selection PVT\`: `2026_46_tail_unit_selection.html`, `_suggested.csv`, `_all_selected_units.csv`, `_population_stats.csv`.
- SICC / CDYN selection, in `R:\Products\NVL\NVL-AX\Analysis\Unit selection PVT SICC CDYN\`: `sicc_cdyn_range_5_units.html`, `sicc_cdyn_range_5_units.csv`, `sicc_cdyn_candidate_pool.csv`, `sicc_cdyn_population_stats.csv`.
- Always give the user a clickable `file:///` link to the generated HTML (spaces as `%20`).

## Column patterns

Column names differ between files: the population CSVs carry a `.U1` sort-level prefix on the UPM / SORT columns (`..._SORT_U1.U5`), the selection CSV does not (`..._SORT_U5`). The SICC/CDYN script matches both; the `GSDS` prefix (`VA-IN-NA-GSDS_D_S::`) is also present and the regexes are search-based.

- SICC: `PP_SICC_<PU>_CLASSHOT_<tok>-V1_Value`
- Vmin: `UPSVFPASSFLOW_<PU>_CLASSHOT_<dom>_<GHz>_<core>`
- DTS: `ILAS_<dom><n>_F#_Flow#_Freq<GHz>_C#_MaxDTS_C`
- CDYN Atom / Core: `PP_CDYN_<PU>_CLASSHOT_<AT##|IA##>-V1_Value` (selection CSV spells it `PP_CDYNPU5_...`)
- CDYN GT: `..._GT_ICC_CALCPP_CDYN_GT_V1_SORT_U4`
- CDYN SA unit (shared by SA-Atom / NPU / SAQ): `..._GT_ICC_CALCPP_ARW_V1_CDYN_SORT_U2`

## Domain mapping

| Domain | Power unit | SICC token | Vmin token | DTS domain |
|---|---|---|---|---|
| Atom | U1PU5 | AT\d+ | AT | AT\d+ |
| SA-Atom | U1PU2 | SAAT | SAAT | SAAT |
| Core | U1PU5 | IA\d+ | CR | CR\d+ |
| GT | U1PU4 | GT | GT | GT\d+ |
| NPU | U1PU2 | SANPU | none | none |
| SAQ | U1PU2 | SA (proxy) | SAQ | SAQ |

Per-unit value of a multi-instance domain (Core / Atom) = worst (max) instance.

UPM columns (x axis of the tail report; completeness check only in the SICC/CDYN script):

| Power unit | UPM column | Divisor |
|---|---|---|
| U1PU5 | `UPM_0107_DPMH156P48ULVTINVD4_FULLDIE_0950_MED_SORT_U1.U5` | 9154 |
| U1PU2 | `TPI_UPM::UPM_X_SCREEN_K_START_X_X_X_X_FEM_CALC_UPM_FEM_LVT_ATOMALL_PDK0P9_0950MV_SORT_U1.U2` | none |
| U1PU4 | `UPM_2007_DPMH130P48ULVTINVD4_FULLDIE_0950_MED_SORT_U1.U4` | 7694 |

## Tail-unit report logic

- Frequency per domain = highest frequency with Vmin + DTS coverage of at least 20 % of the population and 50 % of the selected rows (Atom 4.6, SA-Atom 3.6, Core 5.3, GT 2.6, SAQ 3.6 GHz).
- Score = sum of robust z-scores (median / MAD, clipped 0..6) over SICC and DTS. Vmin is not scored. Metrics with under 30 % population coverage are not scored (SA-Atom DTS). DTS sigma floored at 2.0 C. A flag is a value at or above P90; units with at least one flag rank first.
- Hover on every point shows the Visual ID, lot, program, UPM and value.
- Passed / Failed units sit directly under the "Population sigma (robust)" row. If a unit has no Vmin at a domain's target frequency, the cell is blue and shows the highest passing frequency and its Vmin; a percentile is shown only if the population has at least 30 points at that frequency.

## SICC / CDYN range selection logic

- Candidates = `Group == "To choose from"` units not in the suggested tail list (Passed / Failed excluded).
- A unit missing any SICC, CDYN or UPM token is omitted (listed at the bottom of the HTML).
- Metrics (10): SICC for Atom, SA-Atom, Core, GT, NPU, SAQ; CDYN for Atom, Core, GT, SA unit.
- Level = robust z versus the population: HIGH z >= +1, LOW z <= -1, TYPICAL |z| <= 0.5. Typical = population median.
- The 5 units come from an exhaustive search over all 5-unit subsets, minimising the distance to a high target (up to +2 sigma, clipped to what the pool offers), the median, and a low target (down to -2 sigma) for every metric.
- To change the number of units or the thresholds, edit `N_PICK`, `HI_T`, `LO_T`, `LEVEL_SIGMA`, `TYP_SIGMA` at the top of the selection block in `select_sicc_cdyn_units.py`. With many candidates the exhaustive search grows fast (about 200k subsets at 32 candidates); switch to a greedy search if the pool is much larger.

## SICC / CDYN user-supplied units mode

`python scripts\select_sicc_cdyn_units.py --units <VID> <VID> ...` skips the algorithmic pick. The units are taken from the population CSVs (not the selection CSV), a unit with several runs shows the mean of its valid rows (`Runs` column), the units are excluded from the population statistics, and units with a missing token are kept and shown as n/a (listed at the bottom). Outputs in the SICC CDYN folder: `sicc_cdyn_requested_units.html`, `sicc_cdyn_requested_units.csv`, `sicc_cdyn_population_stats.csv`. Units not found in the population files are printed as NOT FOUND.

## Known caveats

- No SAQ-specific SICC token exists; SA total (SA-V1) is used. NPU has SICC only.
- SA-Atom, NPU and SAQ share one CDYN (SA unit, U2).
- The candidate pool is shifted high on GT CDYN versus the population (median about +2.6 sigma); not yet checked whether that is real or a flow difference.
- PowerShell: inline `python -c` with quotes breaks; write a temp script file instead.
