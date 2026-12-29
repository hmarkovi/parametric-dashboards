---
name: vf-curve-optimization
description: Pick the best subset of test frequencies (testing points) from a high-resolution VF (Vmin-vs-Frequency) sweep CSV to minimize interpolation penalty, and render an interactive self-contained HTML tool. Trigger on "VF curve optimization", "testing point selection", "VF optimization tool".
---

## Purpose

Replicates (in a dependency-free HTML/JS tool instead of JMP) the analysis
described in `VF Optimization Tool.docx` (Amit Menth, Tamar Segal
Rosenthal): given a high-resolution Vmin-vs-Frequency sweep (every data
point measured per unit), choose which frequencies to keep as daily
production "testing points" and estimate the rest by linear interpolation,
while minimizing the interpolation error ("penalty") at the dropped
frequencies.

Implemented in `Scripts/parametric-analysis/vf-curve-optimization/` (path
relative to the `parametric-dashboards` folder, which is its own root with
its own `Scripts/` and `.github/skills/`).

## Scope

Includes:
- Parsing a high-res Vmin sweep CSV (`Visual_ID`, `Test_Name`,
  `Frequency_GHz`, `Vmin_V`, `At_Sweep_Floor`, optional `Core` columns)
  grouped by `Test_Name` (domain).
- Pulling fresh per-unit, per-core VMIN data directly from TRACE
  (`get_vmin` Final mode) across one or more CLASS jobs and merging it
  into the tool's CSV schema via `merge_trace_vmin_to_vf_csv.py` (see
  "TRACE Data Pull Workflow" below).
- Generating one self-contained HTML tool (no external JS/CSS, no
  third-party Python packages) with:
  - A domain selector (if the CSV has more than one `Test_Name`).
  - Checkboxes per frequency to mark "testing" (0 penalty) vs
    "interpolated" points. The lowest and highest frequency are always
    forced on (no extrapolation).
  - Live Actual-vs-Interpolated Vmin and Penalty box-plot charts (full
    whiskers, mean line), rendered in plain SVG.
  - **Optimal Testing-Point Recommendation (exact Dynamic Programming)**:
    solves the classic optimal piecewise-linear segmentation problem
    exactly (not approximate) for every K in one pass, for both an
    L1-style (sum of |mean penalty|) and an L-infinity-style (worst-case
    |mean penalty|) objective, and recommends a K via knee/elbow detection
    on the error-vs-K curve. Defaults to sweeping every K up to the
    domain's full point count (not a capped preview) so the complete
    achievable-error curve is visible. Optional **range constraint**: a
    From/To GHz window plus a max allowed |penalty| (V) that the DP
    enforces as a hard constraint - any breakpoint pair that leaves a
    constrained frequency under-resolved is excluded from the search
    entirely, forcing points to concentrate in that window; K values with
    no feasible arrangement are reported as "infeasible" and the minimum
    feasible K is called out. See "Mathematical Background" below.
  - An "Auto" (exhaustive combinatorial search, capped at 50,000
    combinations) and "Semi-Auto" (greedy, fast) search for the best
    testing-point set of a user-chosen size K, ranked by **magnitude** of
    General Mean and General Max penalty (both shown side by side) - kept
    for comparison/cross-validation against the exact DP analysis.
  - A "Details" button that snapshots the current selection's stats.
- Persisting the source CSV in-repo under `vf-curve-optimization/data/`
  for reruns without depending on the network share/TRACE staying
  available.

Does not include: non-linear interpolation. **Per-core handling**: when
the CSV has a `Core` column, each `(Visual_ID, Core)` pair is treated as
its own independent sample ("unit" in the JS) sharing the domain's
frequency axis - cores are NOT reduced/merged into one value per unit.
This is deliberate (user-confirmed 2026-10-29): Vmin can differ
meaningfully core-to-core, and treating each core as an extra independent
data point increases statistical assurance of the box-plot/penalty stats
without turning cores into separate domains. CSVs without a `Core` column
(e.g. the original GT dataset) still work unchanged (core defaults to `""`).

## Inputs

- `csv_path`: path to the high-resolution Vmin sweep CSV. Reference copies
  of datasets used so far are saved under `vf-curve-optimization/data/`:
  - `ACM_Vmin_All_Units.csv` - GT domain, single program, true per-unit
    dense sweep (source: `\\ger\ec\proj\ha\mmgbd\MMGBD_PSA\Products\NVL\NVL-AX\Analysis\2026_45_GT_High resultion MAV\ACM_Vmin_All_Units.csv`).
  - `HX28C_DenseVF_validation_2lots_percore.csv` - CR/CCF/AT domains, same
    physical units re-tested across 13 staggered-frequency DOE lots
    (VPOs), pulled from TRACE and merged with `Core` column preserved
    (see TRACE Data Pull Workflow below). Validation subset (2 of 13
    lots) as of 2026-10-29.
- `-o` / `--output`: output HTML path (default: `<csv-stem>_vf_curve_optimizer.html` next to the CSV).

## Mathematical Background (Optimal DP Recommendation)

Choosing K testing points to minimize piecewise-linear interpolation error
is the classic **optimal breakpoint/knot selection** problem from curve
simplification and segmented regression:

- **Exact DP** (what this tool implements): Bellman-style dynamic
  programming over breakpoint pairs - `dp[k][j] = best(dp[k-1][i] + cost(i,j))`
  for an additive (L1/mean) objective, or `dp[k][j] = best(max(dp[k-1][i],
  cost(i,j)))` for a minimax (L-infinity/worst-case) objective, where
  `cost(i,j)` is the per-frequency mean-penalty contribution of treating
  `i,j` as adjacent selected points. Both objectives are additively
  decomposable across segments, which is what makes an exact polynomial-time
  solution possible (`O(n^2 * K)` after an `O(n^3 * samples)` cost-matrix
  build) - no combination-count cap needed, unlike brute force. Directly
  descended from Hamann & Chen (1994), "Data point selection for piecewise
  linear curve approximation", *Computer Aided Geometric Design* 11(3):289
  (cited from the `Piecewise_linear_function` Wikipedia article's "Fitting
  to a curve" section), and the same family as segmented-regression
  breakpoint estimation (Muggeo 2003).
- **Ramer-Douglas-Peucker (RDP)**: a related but different framing -
  greedy/recursive, given an error tolerance finds the minimal point set
  (inverse of "given K, minimize error"). Not implemented here, but the
  knee/elbow detector below literally reuses RDP's core idea (perpendicular
  distance from a chord) applied to the error-vs-K curve instead of a
  spatial curve.
- **Knee/elbow K recommendation**: among the DP's exact error(K) values for
  K = 2..maxK, the recommended K is the point of maximum perpendicular
  distance from the straight chord joining the first and last (K, error)
  points - i.e. where adding more testing points stops meaningfully
  reducing the worst-case penalty relative to the added test-time cost.
  This is the same geometric construction as RDP/the "Kneedle" algorithm,
  just applied to a 1-D error curve.
- **Equidistribution principle** (de Boor & Rice): classical spline theory
  says the asymptotically optimal knot density is proportional to a power
  of the local curvature `|f''(x)|` - i.e. place more testing points where
  the VF curve bends most (usually the lower/knee-region frequencies for a
  convex Vmin-vs-Frequency curve). The DP's exact solution already achieves
  this implicitly; it's noted here only as the theoretical justification
  for why testing points cluster where they do.
- The DP's objectives operate on the **population per-frequency mean
  penalty** (`Mean_Penalty_by_Freq`), matching the tool's existing
  "General Mean"/"General Max" definitions exactly - so DP results should
  numerically match the exhaustive-search "Auto" results for the same K
  when both are computable (verified 2026-10-29).
- **Range constraint as a hard feasibility filter**: a common real request
  is "the interpolation error between F1 and F2 must stay below X" (a
  local accuracy requirement, not just a global one). Implemented by
  marking any segment `(i,j)` infeasible (cost = null, excluded from the
  DP exactly like an unreachable state) if it would leave a frequency
  inside the constrained window above the allowed `|penalty|` - this is a
  hard constraint, not a penalty/soft term, so the DP is forced to add
  breakpoints inside the window rather than trade off against it. If no
  arrangement satisfies the constraint for a given K, that K has no
  table row (reported as "infeasible"); the smallest K with a feasible
  row is surfaced directly. Verified 2026-10-29: CCF domain, constraint
  ≤ 0.01V for 1.4-2.0 GHz → minimum feasible K = 4, and the chosen
  breakpoints' actual per-frequency penalty in that window (independently
  recomputed via the trusted `computePenaltyMatrix` pipeline) was ≤
  0.0098V at every point - confirms correctness, not just a plausible
  answer.

## TRACE Data Pull Workflow (e.g. HX28C Dense VF DOE)

When the source data comes from a Dense-VF-style DOE where the SAME
physical units are re-tested across multiple CLASS jobs/lots (each lot
reprogramming the VF-corner frequencies to different GHz values):

1. `find_jobs` on the VPO/lot list to resolve CLASS job names.
2. `get_vmin` `ListDomains` on one job to discover domain names (e.g.
   `CR`, `CCF`, `AT` for Core/CCF/Atom).
3. For **each (job, domain) pair separately**, call `get_vmin` mode
   `Final` (no `visualIds` filter -> all units). **Important**: passing
   multiple jobs in one `get_vmin` call does NOT union a unit's data
   across jobs - it only returns one job's result per unit. You must
   pull one job at a time and merge the raw CSVs yourself.
4. Run `merge_trace_vmin_to_vf_csv.py <raw_csv_1> <raw_csv_2> ... -o <output.csv>`
   on all the raw `get_vmin` CSVs (one per job x domain). It:
   - Keeps each `(Domain, VisualId, CoreNumber)` as an independent row
     (no cross-core reduction - see Per-core handling above).
   - Averages duplicate `(Domain, VisualId, Core, Frequency)` points that
     recur across overlapping DOE lots (deliberate QA cross-check
     frequencies) - confirmed with user 2026-10-29.
   - Skips blank `Value` rows (untested/bypassed corner-core).
   - Writes the tool's standard schema with a `Core` column.
5. Run `build_vf_curve_optimizer.py` on the merged CSV as usual.

Raw `get_vmin` Final-mode CSV columns (for reference): `DomainName,
VisualId,FlowIndex,FinalFlowIndex,ValueType,CornerName,CoreNumber,
CoreName,Value,Frequency,SetterInstancePath,Pattern,IsFinalValueForCorner,
BaseValue,Ticks`. `Frequency` is in Hz - divide by 1e9 for GHz. This mode
has no sweep-floor/censoring field (unlike the GT CSV's `At_Sweep_Floor`)
- acceptable to leave blank/False for TRACE-sourced datasets unless a
future need requires pulling per-instance floor/status data separately.

## GT Shmoo HTML Workflow (100 MHz DOE)

Input: `R:\Products\NVL\NVL-AX\Analysis\100MHZ DOE` - three
`SCN_GT_Shmoo_*.html` files plus `read_me_please.xlsx`. Run
`parse_gt_shmoo_html.py -o data/GT_100MHz_DOE_all_units.csv`, then
`build_vf_curve_optimizer.py` on that CSV.

- Frequency map comes from `read_me_please.xlsx` (index 0..9 -> 0.1..1.0,
  1.1..2.0 GHz; 0..8 -> 2.1..2.9 GHz) and is cross-checked against the file
  name; any mismatch or unexpected strip length aborts the parse.
- Vmin per point = value of the summary-strip cell: `#83FF33` (Good VMin) is
  the Vmin; `green` (All pass) is kept as a floor-censored point
  (`At_Sweep_Floor=True`, 0.50 V); yellow / pink / red cells are dropped
  (leaves that sample incomplete at that frequency).
- The VID `(n)` suffix is not a core and differs per file for the same unit;
  units are keyed by base VID. A base VID repeated inside a file becomes
  repeat samples `Core=1..K`; files with fewer runs re-use their last run.
- Flagged, not fixed: non-monotonic strips, incomplete samples, repeats.

## HUB / SA-Atom DOE Workflow (100 MHz DOEs, per-domain dropdown)

Input: the `BAKE Combined DOE Report ... .msg` mail. `msg_extract.py "<file.msg>" -o <dir>`
(stdlib OLE reader) writes `body.txt` and the 4 per-DOE CSV attachments
(DOE1A SCN_HUB, DOE1B ARR_HUB, DOE2 ARR_ATOM, DOE3 FUN_ATOM) plus the
`..._ALL_DOEs_Combined_By_VID_Master.csv`. The parser reads the MASTER (columns
`<DOE>|<BLOCK>|<f>MHz`); it is a superset of the per-DOE files (verified: identical where both
have a value; the per-DOE FUN summary lacks 2 units that the master has). `--per-doe-files`
falls back to the 4 attachments. Then
`parse_doe_vmin_csv.py --input-dir <dir> --gt-csv data/GT_100MHz_DOE_all_units.csv
-o data/HUB_ATOM_GT_100MHz_DOE_all_domains.csv` and `build_vf_curve_optimizer.py`
on that CSV. The domain dropdown is the builder's `Test_Name` selector (GT included).

- Domains: SACD_CDCLK, SAC_CCLK, SAPS_PSCLK, SAM_MEDIA, DPU, SAQ_QCLK
  (block-name prefix; scan + array blocks of the same domain are merged), NCLK as
  separate SAN_NCLK_SCN and SAN_NCLK_ARR (`SPLIT_SCAN_ARRAY` in the parser), SA_ATOM
  (ARR_ATOM ALL_RAW/COMBINED/ECCON_L2_DATA/L2_TAG, FMIN+F2 joined, plus FUN
  SAAT_E_COMBINED/TAPCOMBINED), and the GT shmoo domain.
- Rule: Vmin per (unit, domain, frequency) = MAX over all modules that have a
  valid value there; missing modules are simply not used. `Notes` records the
  module(s) that set the max. Baseline F1/F2 columns of the FUN CSV are not used.
- Sentinels (blank, `-9999`, `-9999_-9999`, non-numeric) = no data. Sweep floor
  0.45 V; `At_Sweep_Floor=True` where the max is at/below it.
- Frequencies measured on fewer than 50 % of a domain's units are dropped and
  reported (`--min-freq-coverage`). Per-DOE CSVs have one row per VID, so there
  are no repeats to keep (`Core` blank).
- Flagged, not fixed (all data stays in the statistics): CSV columns `Outlier` /
  `Outlier_Detail` mark (a) module outliers - the max module exceeds the next-highest
  module by > 0.10 V - and (b) population outliers - > 0.20 V from the domain median
  at that frequency. The builder computes non-monotonic dips (Vmin falls as frequency
  rises) itself. In the HTML: red dots / orange triangles on the top graph, `*` / `†`
  on the frequency axis, asterisk notes under the graph, a "Data-Quality Review" card
  with the full lists, and flag counts in the domain dropdown. Incomplete samples
  (units present in only some DOEs) are also reported.
- POR comparison table: `python build_por_vs_doe_table.py` compares the DOE median
  Vmin per domain with the POR normalized VF (Vmin at UPM target, `vmin_fits.csv` of
  `build_parametric_tabs.py`, Selection containing `25H00`) at every POR corner F1..Fn
  (F1 = LFM, highest = TFM, below it = HFM). DOE value = exact frequency, else linear
  interpolation between neighbours, else `Missing` (DOE does not reach the POR
  frequency). Delta = DOE - POR in mV. Writes `NVL_100MHz_DOE_vs_POR_VF_table.html/.csv`
  to `R:\Products\NVL\NVL-AX\Analysis\100MHZ DOE\`. SAIOC / SAVPU have no DOE data.

## How to Run

```powershell
python "Scripts/parametric-analysis/vf-curve-optimization/build_vf_curve_optimizer.py" `
  "Scripts/parametric-analysis/vf-curve-optimization/data/ACM_Vmin_All_Units.csv"
```

Open the resulting `*_vf_curve_optimizer.html` directly in a browser - all
computation (interpolation, brute-force search) runs client-side in JS.

## Algorithm Notes (ported from the JMP tool doc)

- `Penalty = Interpolated - Actual` at every frequency (0 by construction
  at checked/testing frequencies). Linear interpolation only, between the
  two nearest checked frequencies.
- `Mean_Penalty_by_Freq[f]` = mean of `Penalty` across units at frequency
  `f` (includes the trivial zeros at testing frequencies, by design -
  matches the JMP "Col Mean" formula column).
- `General Mean` / `General Max` = mean / max of `Mean_Penalty_by_Freq`
  across all frequencies for the current selection.
- **Ranking deviation from a literal transcription**: the JMP doc text
  didn't specify the Auto/Semi-Auto ranking direction. A large *negative*
  General Mean/Max (interpolation underestimates true Vmin - the unsafe
  direction) is not "better" than a small negative one, so results are
  ranked by **absolute value**, not raw ascending value. The signed value
  is still shown for transparency.
- "Exclude sweep-floor-capped points" toggle (default on): `Vmin_V` rows
  flagged `At_Sweep_Floor = True` are censored (true Vmin may be lower
  than recorded) and are excluded from penalty stats by default - this is
  a reasonable approximation of the JMP "Clean" button since its exact
  logic wasn't present in the extracted doc text (image-only section).

## Core Rules

1. Zero third-party dependencies - CSV parsing/JSON embedding in Python
   stdlib only; all interactivity/search/rendering in plain JS/SVG in the
   generated HTML (see `/memories/python-environment.md` for why: no
   internet access to pypi for numpy/pandas on this machine).
2. Endpoints (min/max frequency) are always forced as testing points -
   never let the search drop them (avoids extrapolation).
3. Whiskers on box plots are full observed min/max, consistent with the
   `dts-analysis` skill's convention elsewhere in this repo - never 1.5*IQR.
4. Auto search is exhaustive only up to 50,000 combinations; above that it
   falls back to the greedy Semi-Auto search and says so in the UI.
5. Keep the input CSV copy in `vf-curve-optimization/data/` in sync if the
   user supplies a newer/different high-res sweep for the same study.
