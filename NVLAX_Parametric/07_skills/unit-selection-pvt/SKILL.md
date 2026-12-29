---
name: unit-selection-pvt
description: Select NVLAX units for PVT / DOE inspection versus the general population (By-Class-TP-final). Covers (1) tail-unit selection (score, coverage and extreme modes; SICC V1, Vmin, DTS, FEM per domain), (2) median / range units (5 units spanning SICC and CDYN high / typical / low), and (3) Atom-vs-Atom DTS spread selection (5 units with one Atom clearly hotter, 5 units with uniform Atoms) from the sensor-level OCC_DTS test. Trigger on "tail unit selection", "units for PVT", "DOE unit selection", "SICC CDYN range units", "median unit", "Atom DTS spread units".
---

## Quick Prompt

`Use unit-selection-pvt: <request>`

Examples:
- `Use unit-selection-pvt: extreme tail units for the 2026_51 candidate list`
- `Use unit-selection-pvt: pick 5 units spanning SICC and CDYN high / typical / low`
- `Use unit-selection-pvt: pick 5 hot-Atom-spread and 5 uniform-Atom units from the candidate list`

## Layout (repo `parametric-dashboards`, folder `unit-selection/`)

| Folder | File | Purpose |
|---|---|---|
| `tail-units/` | `build_tail_unit_selection.py` | Tail-unit report: HTML + CSVs. `--select-mode score / coverage / extreme`, `--units-file`, `--pop-days`, `--stem` |
| `tail-units/` | `units_2026_51_candidates.txt` | 766 candidate Visual IDs (units used in the 2026 WW51 selection window) |
| `median-units/` | `select_sicc_cdyn_units.py` | SICC / CDYN range selection (5 units: high / typical / low) or, with `--units`, report for user-supplied units |
| `atom-dts-spread/` | `build_atom_dts_spread_selection.py` | Atom-vs-Atom DTS spread selection (5 HOT + 5 UNIFORM) |
| `atom-dts-spread/reference/` | AQUA configs, `build_atom_dts_report.py` | FilterSet used for the sensor-level pull and the older sensor report (reference only) |

Run with Python 3.12 (`C:\Users\hmarkovi\AppData\Local\Programs\Python\Python312\python.exe`; pandas, numpy, plotly). Write temp scripts to `C:\Temp\`; inline `python -c` with quotes breaks in PowerShell.

Keep outputs of different selection bases in separate folders; never overwrite an accepted selection. Always give the user a clickable `file:///` link to a generated HTML (spaces as `%20`).

## Output folders (`R:\Products\NVL\NVL-AX\Analysis\Unit selection PVT 20261215\`)

- Tail / coverage / extreme selections: files directly in this folder (`20261215_tail_unit_selection.*`, `20261215_tail_unit_coverage_selection.*`, `20261217_tail_unit_extreme_selection.*`). Accepted as final; do not rerun with the same `--stem`.
- Atom DTS spread: subfolder `Atom DTS spread\` (`raw\` holds the AQUA export, config and logs).
- Median units (SICC / CDYN): `R:\Products\NVL\NVL-AX\Analysis\Unit selection PVT SICC CDYN\`.

## Inputs

- Candidate list: `unit-selection/tail-units/units_2026_51_candidates.txt`. With `--units-file`, selection rows come from the latest `By-Class-TP-final_ALL\Vmin_ByClassTP_ALL_*.csv` (column `Lot_CLASSHOT`).
- Population: `R:\Products\NVL\NVL-AX\Weekly data pull\By-Class-TP-final\NVLAX62A0H25*.csv`; `--pop-days N` keeps files modified within N days (the population grows as files refresh).
- CDYN exists only in the By-Class-TP-final files, not in the `_ALL` file.

## Column patterns (weekly files)

- SICC: `PP_SICC_<PU>_CLASSHOT_<tok>-V1_Value`
- Vmin: `UPSVFPASSFLOW_<PU>_CLASSHOT_<dom>_<GHz>_<core>`
- DTS: `ILAS_<dom><n>_F#_Flow#_Freq<GHz>_C#_MaxDTS_C`
- CDYN Atom / Core: `PP_CDYN_<PU>_CLASSHOT_<AT##|IA##>-V1_Value`

## Domain mapping

| Domain | Power unit | SICC token | Vmin token | DTS domain |
|---|---|---|---|---|
| Atom | U1PU5 | AT\d+ | AT | AT\d+ |
| SA-Atom | U1PU2 | SAAT | SAAT | SAAT |
| Core | U1PU5 | IA\d+ | CR | CR\d+ |
| GT | U1PU4 | GT | GT | GT\d+ |
| NPU | U1PU2 | SAVPU | SAVPU | SAVPU |
| SAQ | U1PU2 | SA (proxy) | SAQ | SAQ |

NPU uses the SAVPU tokens (SICC, Vmin, DTS). Per-unit value of a multi-instance domain (Core / Atom) = worst (max) instance.

## Tail-unit modes

- `score`: score = sum of robust z-scores (median / MAD, clipped 0..6) over SICC and DTS; flag = value at or above P90.
- `coverage`: every domain x parameter (SICC, Vmin, DTS, FEM) gets tail units.
- `extreme`: extreme-tail units (percentile set by `--extreme-p`), `--priority-domains / --priority-n / --priority-max` emphasise chosen domains (NPU, SAQ).
- Frequency per domain = highest frequency with Vmin + DTS coverage of at least 20 % of the population and 50 % of the selected rows.

## SICC / CDYN median / range units

10 metrics (SICC: Atom, SA-Atom, Core, GT, NPU, SAQ; CDYN: Atom, Core, GT, SA unit). Level = robust z versus the population: HIGH z >= +1, LOW z <= -1, TYPICAL |z| <= 0.5. Exhaustive search over 5-unit subsets toward a high target, the median and a low target. `--units <VID> ...` skips the pick and reports user-supplied units. Constants `N_PICK`, `HI_T`, `LO_T`, `LEVEL_SIGMA`, `TYP_SIGMA` sit at the top of the selection block.

## Atom DTS spread selection

Why sensor-level data: the weekly files only carry `ILAS_AT<n>_..._MaxDTS_C`, which does not show the Atom-to-Atom difference (medians ~108 C for all four Atoms). The signal is in the sensor-level test `IPC::SCN_ATOM_CX816::ATSPEED_ATOM_VMIN_K_F5XATLO_X_AT_F7_4600_OCC_DTS` (Classhot, operation 6248); TEST_RESULT is `A0S0:98.0|...|C0S3:...` (Atoms A0-A3, big cores C0-C7).

1. Pull from AQUA (server GER; cached exe `%LOCALAPPDATA%\NVLAX\AquaCmdLine\AquaCmdLine.exe`) using a `-ReportConfig` file copied from `atom-dts-spread/reference/atom_dts_candidate_lots_config.txt` with the candidate lots (`Lot_CLASSHOT` of the candidate units) in the `@@ Lot` block. The pull is slow (minutes per few lots); run it in the background and do not poll its console output.
2. Run `build_atom_dts_spread_selection.py --raw <raw csv ...> --candidates <units file> --out-dir <folder>`.
   - Per unit, T_a = mean of the Atom's sensors; ambiguous retests (same lot + unit with different strings) are dropped; only units with all four Atoms are scored.
   - `hot_excess` = hottest Atom - median of the other three; `range` = hottest - coolest Atom.
   - HOT: top `hot_excess` candidates, at or above population P97.5 when enough qualify; one unit per lot and max 2 per hot Atom first, then relaxed (A2 is systematically the hottest Atom, so the hot pool is usually all A2).
   - UNIFORM: every Atom inside that Atom's population P25-P75 band, smallest `range` first, one per lot where possible. Candidates are (unit, lot) rows; a unit is picked once.
   - Population = all non-candidate units in the raw exports (lot-mates of the candidates plus earlier pulled lots).
3. Outputs: `<stem>_selection.html` (Atom violins vs selected units, hot_excess vs range scatter, per-sensor profiles), `<stem>_selected_units.csv`, `<stem>_all_candidates.csv`, `<stem>_population_summary.csv`.

Earlier finding to cross-check against: median per-Atom DTS A2 (~99 C) > A0 (~97 C) > A3 (~96.5 C) > A1 (~94 C) in the D-lots Classhot pull.

## Known caveats

- No SAQ-specific SICC token exists; SA total (SA-V1) is used. SA-Atom, NPU and SAQ share one CDYN (SA unit, U2).
- The population has a built-in Atom spread of a few degrees, so "uniform" means the smallest spread among typical-temperature units.
- Lot-filtered AQUA pulls can stall; chunk the lots and report failures instead of shrinking the candidate set.
