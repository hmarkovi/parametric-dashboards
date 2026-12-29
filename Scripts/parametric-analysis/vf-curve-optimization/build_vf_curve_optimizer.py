#!/usr/bin/env python3
"""Build a self-contained HTML VF-curve testing-point optimizer from a
high-resolution Vmin-vs-Frequency sweep CSV (one row per Visual_ID x Core x
Frequency_GHz, columns: Visual_ID, Test_Name, Frequency_GHz, Vmin_V,
At_Sweep_Floor, optional Core).

All interpolation / brute-force search / rendering logic lives in the
generated HTML's inline JavaScript - this script only parses the CSV and
embeds the data as JSON. Standard library only (csv, json, argparse).
"""

import argparse
import csv
import json
import sys
from pathlib import Path

TRUE_STRINGS = {"true", "1", "yes"}


def parse_bool(value):
    return str(value).strip().lower() in TRUE_STRINGS


def load_domains(csv_path):
    """Group rows by Test_Name (domain). Each (Visual_ID, Core) pair is kept
    as its own independent sample ("unit") - cores are NOT reduced/merged,
    they're additional independent data points sharing the domain's
    frequency axis (increases statistical assurance rather than acting as
    separate domains). The optional Core column defaults to "" (single
    implicit core) for CSVs that don't have per-core data."""

    raw = {}  # domain -> {(visual_id, core) -> {freq -> (vmin, at_floor)}}
    freqs_by_domain = {}  # domain -> set of frequencies seen
    has_core_col = False

    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        required = {"Visual_ID", "Test_Name", "Frequency_GHz", "Vmin_V"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"CSV is missing required column(s): {sorted(missing)}")
        has_core_col = "Core" in (reader.fieldnames or [])

        for row in reader:
            domain = row["Test_Name"].strip()
            vid = row["Visual_ID"].strip()
            core = row["Core"].strip() if has_core_col else ""
            try:
                freq = float(row["Frequency_GHz"])
                vmin = float(row["Vmin_V"])
            except ValueError:
                continue  # skip unparseable rows rather than aborting the whole build
            at_floor = parse_bool(row.get("At_Sweep_Floor", ""))
            is_outlier = parse_bool(row.get("Outlier", ""))
            detail = (row.get("Outlier_Detail") or "").strip()

            raw.setdefault(domain, {}).setdefault((vid, core), {})[freq] = (vmin, at_floor, is_outlier, detail)
            freqs_by_domain.setdefault(domain, set()).add(freq)

    domains = []
    for domain, units in raw.items():
        freqs = sorted(freqs_by_domain[domain])
        unit_list = []
        n_outlier_pts = 0
        for (vid, core), by_freq in sorted(units.items()):
            vmin_arr = []
            at_floor_arr = []
            outlier_arr = []
            complete = True
            for f in freqs:
                if f in by_freq:
                    v, af, out, detail = by_freq[f]
                    vmin_arr.append(v)
                    at_floor_arr.append(af)
                    outlier_arr.append((detail or "flagged outlier") if out else None)
                    n_outlier_pts += 1 if out else 0
                else:
                    vmin_arr.append(None)
                    at_floor_arr.append(False)
                    outlier_arr.append(None)
                    complete = False
            # non-monotonic: Vmin falls although frequency rises (adjacent available points)
            dips = []
            prev = None
            for i, v in enumerate(vmin_arr):
                if v is None:
                    continue
                if prev is not None and v < vmin_arr[prev] - 1e-9:
                    dips.append({"from": prev, "to": i, "drop": round(vmin_arr[prev] - v, 4),
                                 "toAtFloor": bool(at_floor_arr[i])})
                prev = i
            sample_id = vid if core == "" else f"{vid}#C{core}"
            unit_list.append({
                "id": sample_id,
                "visualId": vid,
                "core": core,
                "vmin": vmin_arr,
                "atFloor": at_floor_arr,
                "outlier": outlier_arr,
                "dips": dips,
                "complete": complete,
            })
        domains.append({
            "name": domain,
            "frequencies": freqs,
            "units": unit_list,
            "outlierPoints": n_outlier_pts,
            "nonMonoSamples": sum(1 for u in unit_list if u["dips"]),
        })

    domains.sort(key=lambda d: d["name"])
    return domains


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>VF Curve Testing-Point Optimizer</title>
<style>
  :root { color-scheme: light; }
  body { font-family: Segoe UI, Arial, sans-serif; margin: 0; padding: 24px; background: #f5f6f8; color: #1f2430; }
  h1 { font-size: 20px; margin: 0 0 4px 0; }
  .subtitle { color: #5a6270; font-size: 13px; margin-bottom: 18px; }
  .card { background: #fff; border: 1px solid #e0e3e8; border-radius: 8px; padding: 16px 18px; margin-bottom: 16px; }
  .row { display: flex; flex-wrap: wrap; gap: 20px; align-items: flex-start; }
  label { font-size: 13px; }
  select, input[type=number] { font-size: 13px; padding: 3px 6px; }
  .freq-grid { display: flex; flex-wrap: wrap; gap: 8px; }
  .freq-chip { border: 1px solid #c7cbd4; border-radius: 6px; padding: 5px 9px; font-size: 12px; cursor: pointer; user-select: none; background: #fafbfc; }
  .freq-chip.selected { background: #2563eb; color: #fff; border-color: #2563eb; }
  .freq-chip.forced { background: #93a3b8; color: #fff; border-color: #93a3b8; cursor: not-allowed; }
  .freq-chip input { display: none; }
  .btn { border: 1px solid #c7cbd4; background: #fff; border-radius: 6px; padding: 6px 12px; font-size: 13px; cursor: pointer; }
  .btn:hover { background: #f0f2f5; }
  .btn.primary { background: #2563eb; color: #fff; border-color: #2563eb; }
  .btn.primary:hover { background: #1d4ed8; }
  table { border-collapse: collapse; font-size: 12px; width: 100%; }
  th, td { border: 1px solid #e0e3e8; padding: 4px 8px; text-align: right; }
  th { background: #f0f2f5; }
  td:first-child, th:first-child { text-align: left; }
  .stat-pill { display: inline-block; background: #eef1f6; border-radius: 6px; padding: 4px 10px; font-size: 12px; margin-right: 8px; }
  .warn { color: #b45309; font-size: 12px; }
  .muted { color: #6b7280; font-size: 12px; }
  svg { background: #fff; }
  .legend-item { display: inline-flex; align-items: center; gap: 4px; font-size: 12px; margin-right: 14px; }
  .legend-swatch { width: 12px; height: 12px; display: inline-block; border-radius: 2px; }
  .legend-item.toggle { cursor: pointer; user-select: none; padding: 1px 4px; border-radius: 3px; }
  .legend-item.toggle:hover { background: #eef2f7; }
  .legend-item.off { opacity: 0.45; text-decoration: line-through; }
  .combo-table td.use-cell { text-align: center; }
  .snapshot { border-top: 1px dashed #c7cbd4; margin-top: 12px; padding-top: 12px; }
  .issue-line { font-size: 13px; margin: 6px 0; padding: 6px 10px; border-radius: 6px; border-left: 4px solid #9ca3af; background: #f3f4f6; }
  .issue-line.out { border-left-color: #dc2626; background: #fef2f2; }
  .issue-line.dip { border-left-color: #ea580c; background: #fff7ed; }
  .issue-line.ok { border-left-color: #16a34a; background: #f0fdf4; }
  .scroll-box { max-height: 300px; overflow: auto; border: 1px solid #e0e3e8; margin-bottom: 12px; }
  .scroll-box th { position: sticky; top: 0; }
  .scroll-box td.txt { text-align: left; }
  .flag-out { color: #dc2626; font-weight: bold; }
  .flag-dip { color: #ea580c; font-weight: bold; }
</style>
</head>
<body>

<h1>VF Curve Testing-Point Optimizer</h1>
<div class="subtitle" id="subtitle"></div>

<div class="card">
  <div class="row">
    <div>
      <label for="domainSelect"><b>Domain / Test</b></label><br>
      <select id="domainSelect"></select>
    </div>
    <div>
      <label><b>Exclude sweep-floor-capped points from penalty stats</b></label><br>
      <label><input type="checkbox" id="excludeFloor" checked> exclude (recommended - Actual is censored at the floor)</label>
    </div>
  </div>
</div>

<div class="card">
  <b>Select Points</b> - checked = &quot;testing&quot; point (penalty forced to 0). Endpoints are always forced on to avoid extrapolation.
  <div class="freq-grid" id="freqGrid" style="margin-top:10px;"></div>
  <div style="margin-top:12px;">
    <button class="btn" id="clearBtn">Clear (endpoints only)</button>
    <span class="muted">Currently selected: <span id="selectedCount"></span> of <span id="totalCount"></span> frequencies</span>
  </div>
</div>

<div class="card">
  <b>Optimal Testing-Point Recommendation (exact Dynamic Programming)</b>
  <div class="muted" style="margin-top:4px;">
    Solves for the mathematically <b>optimal</b> breakpoint set for every K
    from 2 up to the chosen max in one pass (classic optimal
    piecewise-linear segmentation DP - see SKILL.md for references), and
    suggests a recommended K via the knee/elbow of the error-vs-K curve -
    the point where adding more testing points stops meaningfully reducing
    penalty. Strictly better than the Auto/Semi-Auto search below for a
    single domain: exact (not approximate) and scales to any K. Defaults to
    sweeping every K up to the domain's full point count so you can see the
    complete achievable-error curve, not just a capped preview.
  </div>
  <div class="row" style="margin-top:8px;">
    <div>
      <label for="dpMaxK">Sweep K up to</label><br>
      <input type="number" id="dpMaxK" min="3" value="12" style="width:70px;">
    </div>
    <div style="align-self:flex-end;">
      <button class="btn primary" id="dpRunBtn">Run DP Analysis</button>
    </div>
  </div>
  <div class="row" style="margin-top:10px; align-items:flex-end;">
    <div>
      <label><input type="checkbox" id="rangeConstraintEnabled"> <b>Require tighter accuracy in a specific frequency range</b></label>
    </div>
  </div>
  <div class="row" style="margin-top:6px;">
    <div>
      <label for="rangeFrom">From (GHz)</label><br>
      <input type="number" id="rangeFrom" step="any" style="width:90px;">
    </div>
    <div>
      <label for="rangeTo">To (GHz)</label><br>
      <input type="number" id="rangeTo" step="any" style="width:90px;">
    </div>
    <div>
      <label for="rangeMaxError">Max allowed |interpolation penalty| in range (V)</label><br>
      <input type="number" id="rangeMaxError" step="any" value="0.01" style="width:110px;">
    </div>
  </div>
  <div class="muted" style="margin-top:4px;">
    When enabled, the DP search only accepts testing-point sets that keep
    the interpolation penalty below this threshold for every frequency
    inside [From, To] - it will spread points more densely there even if
    that's not globally optimal elsewhere. K values where no arrangement
    can satisfy the constraint are marked infeasible.
  </div>
  <div class="warn" id="dpWarning" style="margin-top:6px;"></div>
  <div id="dpRecommendation" style="margin:10px 0;"></div>
  <div id="dpSweepTable"></div>
</div>

<div class="card">
  <b>Auto-Search Testing Set</b>
  <div class="muted" style="margin-top:4px;">
    Exhaustive/greedy approximations - kept for comparison/cross-validation
    against the exact DP analysis above (results should match for the same
    K when the exhaustive branch runs).
  </div>
  <div class="row" style="margin-top:8px;">
    <div>
      <label for="targetK">Target number of testing points (K)</label><br>
      <input type="number" id="targetK" min="2" value="5" style="width:70px;">
    </div>
    <div style="align-self:flex-end;">
      <button class="btn primary" id="autoBtn">Auto (exhaustive search)</button>
      <button class="btn" id="semiAutoBtn">Semi-Auto (greedy, fast)</button>
      <button class="btn" id="detailsBtn">Details (snapshot current selection)</button>
    </div>
  </div>
  <div class="warn" id="autoWarning" style="margin-top:6px;"></div>
  <div class="row" style="margin-top:12px;">
    <div style="flex:1; min-width:320px;">
      <b>Top 10 by |General Mean Penalty| (smaller magnitude = better)</b>
      <div id="topByMean"></div>
    </div>
    <div style="flex:1; min-width:320px;">
      <b>Top 10 by |General Max Penalty| (smaller magnitude = better)</b>
      <div id="topByMax"></div>
    </div>
  </div>
</div>

<div class="card">
  <b>Graph Builder</b>
  <div class="muted" style="margin-bottom:6px;">Top: Actual vs Interpolated Vmin by frequency (full-range box whiskers). Bottom: Penalty by frequency.</div>
  <label style="display:inline-block; margin-bottom:6px;"><input type="checkbox" id="cursorToggle" checked> <b>Cursor readout</b> - hover over a graph to see the frequency (X), the cursor Y value and the Vmin / penalty statistics at that frequency</label>
  <div id="legendTop" style="margin-bottom:4px;"></div>
  <svg id="chartTop" width="900" height="260"></svg>
  <div id="issueNotes" style="margin:6px 0 10px 0;"></div>
  <div id="legendBottom" style="margin:10px 0 4px 0;"></div>
  <svg id="chartBottom" width="900" height="260"></svg>
</div>

<div class="card">
  <b>Data-Quality Review (outliers &amp; non-monotonic curves)</b>
  <div class="muted" style="margin:4px 0 8px 0;">Flagged points are KEPT in all statistics and the optimization - nothing is removed. Use this list to decide whether a DOE re-run is needed.</div>
  <div id="issueTables"></div>
</div>

<div class="card">
  <b>Details</b>
  <div id="generalStats" style="margin:8px 0;"></div>
  <div id="freqStatsTable"></div>
  <div id="snapshots"></div>
</div>

<script id="vf-data" type="application/json">__VF_DATA_JSON__</script>
<script>
const VF_DATA = JSON.parse(document.getElementById('vf-data').textContent);

function fmt(x, d) {
  if (x === null || x === undefined || Number.isNaN(x)) return '-';
  return x.toFixed(d === undefined ? 4 : d);
}

function percentile(sorted, p) {
  if (sorted.length === 0) return null;
  if (sorted.length === 1) return sorted[0];
  const idx = p / 100 * (sorted.length - 1);
  const lo = Math.floor(idx), hi = Math.ceil(idx);
  if (lo === hi) return sorted[lo];
  const frac = idx - lo;
  return sorted[lo] * (1 - frac) + sorted[hi] * frac;
}

function boxStats(values) {
  const v = values.filter(x => x !== null && x !== undefined && !Number.isNaN(x)).slice().sort((a, b) => a - b);
  if (v.length === 0) return null;
  return {
    n: v.length,
    min: v[0],
    q1: percentile(v, 25),
    median: percentile(v, 50),
    q3: percentile(v, 75),
    max: v[v.length - 1],
    mean: v.reduce((a, b) => a + b, 0) / v.length,
  };
}

// ---- Interpolation / penalty core ----

// Bracket (lo,hi) only depends on the selection and the frequency index,
// not on any unit's values - precompute once per selection instead of
// rescanning the selected set for every (unit, frequency) cell.
function computeBrackets(freqs, selectedIdx) {
  const n = freqs.length;
  const sorted = Array.from(selectedIdx).sort((a, b) => a - b);
  const brackets = new Array(n).fill(null);
  for (let i = 0; i < n; i++) {
    if (selectedIdx.has(i)) continue;
    let lo = -1, hi = -1;
    for (const s of sorted) {
      if (s < i) lo = s;
      if (s > i && hi === -1) hi = s;
    }
    brackets[i] = [lo, hi];
  }
  return brackets;
}

function computePenaltyMatrix(domain, selectedIdx) {
  const n = domain.frequencies.length;
  const freqs = domain.frequencies;
  const brackets = computeBrackets(freqs, selectedIdx);
  return domain.units.map(u => {
    const interp = new Array(n);
    const penalty = new Array(n);
    for (let i = 0; i < n; i++) {
      if (u.vmin[i] === null) { interp[i] = null; penalty[i] = null; continue; }
      if (selectedIdx.has(i)) { interp[i] = u.vmin[i]; penalty[i] = 0; continue; }
      const [lo, hi] = brackets[i];
      if (lo === -1 || hi === -1 || u.vmin[lo] === null || u.vmin[hi] === null) { interp[i] = null; penalty[i] = null; continue; }
      const frac = (freqs[i] - freqs[lo]) / (freqs[hi] - freqs[lo]);
      const it = u.vmin[lo] + frac * (u.vmin[hi] - u.vmin[lo]);
      interp[i] = it;
      penalty[i] = it - u.vmin[i];
    }
    return { id: u.id, interp, penalty, atFloor: u.atFloor, vmin: u.vmin };
  });
}

function freqPenaltyStats(unitResults, domain, excludeFloor) {
  const n = domain.frequencies.length;
  const stats = [];
  for (let i = 0; i < n; i++) {
    const vals = [];
    for (const u of unitResults) {
      if (u.penalty[i] === null) continue;
      if (excludeFloor && u.atFloor[i]) continue;
      vals.push(u.penalty[i]);
    }
    stats.push(boxStats(vals));
  }
  return stats;
}

function generalStats(freqStats) {
  const means = freqStats.filter(s => s !== null).map(s => s.mean);
  if (means.length === 0) return { generalMean: null, generalMax: null };
  return {
    generalMean: means.reduce((a, b) => a + b, 0) / means.length,
    // Magnitude, not raw signed max - a strongly NEGATIVE per-frequency mean
    // (interpolation underestimating true Vmin - the unsafe direction) is at
    // least as bad as a positive one of the same size, and a literal
    // Math.max() on signed values can silently hide it behind an unrelated
    // positive segment elsewhere on the curve.
    generalMax: Math.max(...means.map(m => Math.abs(m))),
  };
}

// ---- Combination search ----

function combinations(arr, k) {
  const results = [];
  const combo = [];
  function rec(start) {
    if (combo.length === k) { results.push(combo.slice()); return; }
    for (let i = start; i < arr.length; i++) {
      combo.push(arr[i]);
      rec(i + 1);
      combo.pop();
    }
  }
  rec(0);
  return results;
}

function nChooseK(n, k) {
  if (k < 0 || k > n) return 0;
  k = Math.min(k, n - k);
  let r = 1;
  for (let i = 0; i < k; i++) r = r * (n - i) / (i + 1);
  return Math.round(r);
}

const EXHAUSTIVE_CAP = 50000;
// Combo count alone isn't a good proxy for runtime once sample counts get
// large (per-core datasets can have 500-800 samples) - bound the estimated
// total work (combos x samples) too, and run in yielding chunks either way
// so the tab never looks frozen.
const MAX_EXHAUSTIVE_WORK = 20000000;
const SEARCH_CHUNK_SIZE = 150;

function yieldToUI() {
  return new Promise(resolve => setTimeout(resolve, 0));
}

function evalCombo(domain, interiorCombo, excludeFloor) {
  const n = domain.frequencies.length;
  const selected = new Set(interiorCombo);
  selected.add(0);
  selected.add(n - 1);
  const unitResults = computePenaltyMatrix(domain, selected);
  const fStats = freqPenaltyStats(unitResults, domain, excludeFloor);
  const g = generalStats(fStats);
  return { combo: Array.from(selected).sort((a, b) => a - b), generalMean: g.generalMean, generalMax: g.generalMax };
}

async function autoSearchExhaustiveAsync(domain, k, excludeFloor, progressEl) {
  const n = domain.frequencies.length;
  const interior = [];
  for (let i = 1; i < n - 1; i++) interior.push(i);
  const kInterior = k - 2;
  const allCombos = combinations(interior, kInterior);
  const results = [];
  for (let idx = 0; idx < allCombos.length; idx++) {
    results.push(evalCombo(domain, allCombos[idx], excludeFloor));
    if (idx % SEARCH_CHUNK_SIZE === 0) {
      progressEl.textContent = `Computing exhaustive search... ${idx}/${allCombos.length} combinations`;
      await yieldToUI();
    }
  }
  return results;
}

async function autoSearchGreedyAsync(domain, k, excludeFloor, progressEl) {
  const n = domain.frequencies.length;
  let selected = new Set([0, n - 1]);
  while (selected.size < k) {
    let best = null, bestScore = Infinity;
    progressEl.textContent = `Computing greedy search... ${selected.size}/${k} points chosen`;
    for (let i = 0; i < n; i++) {
      if (selected.has(i)) continue;
      const trial = new Set(selected); trial.add(i);
      const unitResults = computePenaltyMatrix(domain, trial);
      const fStats = freqPenaltyStats(unitResults, domain, excludeFloor);
      const g = generalStats(fStats);
      const score = g.generalMean === null ? null : Math.abs(g.generalMean);
      if (score !== null && score < bestScore) { bestScore = score; best = i; }
    }
    if (best === null) break;
    selected.add(best);
    await yieldToUI();
  }
  const unitResults = computePenaltyMatrix(domain, selected);
  const fStats = freqPenaltyStats(unitResults, domain, excludeFloor);
  const g = generalStats(fStats);
  return { combo: Array.from(selected).sort((a, b) => a - b), generalMean: g.generalMean, generalMax: g.generalMax };
}

// ---- Exact Dynamic Programming optimal breakpoint search ----
//
// Classic optimal piecewise-linear segmentation (Bellman-style DP; see
// Hamann & Chen 1994 "Data point selection for piecewise linear curve
// approximation", and segmented-regression literature). Unlike exhaustive
// combinatorial search, this finds the PROVABLY OPTIMAL breakpoint set for
// a given K in polynomial time - no combination-count cap needed, works
// for any K.
//
// cost(i,j) = the per-frequency MEAN penalty (across units/cores, signed,
// matching the tool's existing "Mean_Penalty_by_Freq" definition) at every
// interior frequency between breakpoints i and j if those two were
// adjacent selected points - then reduced to a single scalar either by
// summing |.| (mean/L1-style objective) or taking max |.| (max/Linf-style
// objective, matching "General Max"). Both objectives are additively
// decomposable across segments, which is what makes the DP exact.

async function buildCostMatrices(domain, excludeFloor, progressEl, rangeConstraint) {
  const n = domain.frequencies.length;
  const freqs = domain.frequencies;
  const units = domain.units;
  const costMean = Array.from({ length: n }, () => new Array(n).fill(null));
  const costMax = Array.from({ length: n }, () => new Array(n).fill(null));

  for (let i = 0; i < n - 1; i++) {
    for (let j = i + 1; j < n; j++) {
      let sumAbs = 0, maxAbs = 0, violatesRange = false;
      for (let m = i + 1; m < j; m++) {
        let sum = 0, cnt = 0;
        for (const u of units) {
          if (excludeFloor && u.atFloor[m]) continue;
          if (u.vmin[i] === null || u.vmin[j] === null || u.vmin[m] === null) continue;
          const frac = (freqs[m] - freqs[i]) / (freqs[j] - freqs[i]);
          const interp = u.vmin[i] + frac * (u.vmin[j] - u.vmin[i]);
          sum += (interp - u.vmin[m]);
          cnt++;
        }
        if (cnt > 0) {
          const meanPenaltyAtM = Math.abs(sum / cnt);
          sumAbs += meanPenaltyAtM;
          if (meanPenaltyAtM > maxAbs) maxAbs = meanPenaltyAtM;
          if (rangeConstraint && freqs[m] >= rangeConstraint.from && freqs[m] <= rangeConstraint.to
              && meanPenaltyAtM > rangeConstraint.maxError) {
            violatesRange = true;
          }
        }
      }
      // A segment that leaves a user-constrained frequency under-resolved is
      // not a valid building block at all - excluding it here (cost = null)
      // reuses the DP's existing "unreachable" handling, so the optimizer
      // is forced to add more breakpoints inside the constrained range.
      if (!violatesRange) {
        costMean[i][j] = sumAbs;
        costMax[i][j] = maxAbs;
      }
    }
    if (i % 4 === 0) {
      progressEl.textContent = `Building cost matrix... row ${i}/${n}`;
      await yieldToUI();
    }
  }
  return { costMean, costMax, n };
}

// Additive-sum DP (minimizes total |mean penalty| summed across all
// interior frequencies - an L1-style objective on the population curve).
// Computes the optimum for EVERY k from 2..maxK in one pass (dp table is
// built up layer by layer, reusing smaller-k results).
function dpSweepAdditive(cost, n, maxK) {
  const NEG = Infinity;
  const dp = Array.from({ length: maxK + 1 }, () => new Array(n).fill(NEG));
  const back = Array.from({ length: maxK + 1 }, () => new Array(n).fill(-1));
  dp[1][0] = 0;
  const results = [];
  for (let k = 2; k <= maxK; k++) {
    for (let j = k - 1; j < n; j++) {
      let best = NEG, bestI = -1;
      for (let i = k - 2; i < j; i++) {
        if (dp[k - 1][i] === NEG || cost[i][j] === null) continue;
        const val = dp[k - 1][i] + cost[i][j];
        if (val < best) { best = val; bestI = i; }
      }
      dp[k][j] = best;
      back[k][j] = bestI;
    }
    if (dp[k][n - 1] !== NEG) {
      results.push({ k, value: dp[k][n - 1], breakpoints: reconstructBreakpoints(back, k, n - 1) });
    }
  }
  return results;
}

// Min-max DP (minimizes the WORST |mean penalty| among all interior
// frequencies - an L-infinity/worst-case objective, matching "General Max").
function dpSweepMinMax(cost, n, maxK) {
  const INF = Infinity;
  const dp = Array.from({ length: maxK + 1 }, () => new Array(n).fill(INF));
  const back = Array.from({ length: maxK + 1 }, () => new Array(n).fill(-1));
  dp[1][0] = 0;
  const results = [];
  for (let k = 2; k <= maxK; k++) {
    for (let j = k - 1; j < n; j++) {
      let best = INF, bestI = -1;
      for (let i = k - 2; i < j; i++) {
        if (dp[k - 1][i] === INF || cost[i][j] === null) continue;
        const val = Math.max(dp[k - 1][i], cost[i][j]);
        if (val < best) { best = val; bestI = i; }
      }
      dp[k][j] = best;
      back[k][j] = bestI;
    }
    if (dp[k][n - 1] !== INF) {
      results.push({ k, value: dp[k][n - 1], breakpoints: reconstructBreakpoints(back, k, n - 1) });
    }
  }
  return results;
}

function reconstructBreakpoints(back, k, j) {
  const pts = [j];
  let cur = j, level = k;
  while (level > 1) {
    cur = back[level][cur];
    pts.push(cur);
    level--;
  }
  return pts.reverse();
}

// Knee/elbow detection on the (K, error) curve: the K that is farthest
// (perpendicular distance) from the straight chord joining the first and
// last points - same geometric idea as the Ramer-Douglas-Peucker algorithm,
// applied here to the error-vs-K curve instead of a spatial curve.
function findElbowK(points) {
  if (points.length < 3) return points.length ? points[0].k : null;
  const first = points[0], last = points[points.length - 1];
  const dx = last.k - first.k, dy = last.value - first.value;
  const norm = Math.sqrt(dx * dx + dy * dy) || 1;
  let bestIdx = 0, bestDist = -1;
  for (let idx = 1; idx < points.length - 1; idx++) {
    const p = points[idx];
    const dist = Math.abs(dy * (p.k - first.k) - dx * (p.value - first.value)) / norm;
    if (dist > bestDist) { bestDist = dist; bestIdx = idx; }
  }
  return points[bestIdx].k;
}

async function runDpAnalysis() {
  const warnEl = document.getElementById('dpWarning');
  const excludeFloor = document.getElementById('excludeFloor').checked;
  const n = currentDomain.frequencies.length;
  const maxK = Math.min(parseInt(document.getElementById('dpMaxK').value, 10) || n, n);
  if (maxK < 3) { warnEl.textContent = 'Sweep K up to must be at least 3.'; return; }

  let rangeConstraint = null;
  if (document.getElementById('rangeConstraintEnabled').checked) {
    const from = parseFloat(document.getElementById('rangeFrom').value);
    const to = parseFloat(document.getElementById('rangeTo').value);
    const maxError = parseFloat(document.getElementById('rangeMaxError').value);
    if (Number.isNaN(from) || Number.isNaN(to) || Number.isNaN(maxError) || from >= to || maxError <= 0) {
      warnEl.textContent = 'Range constraint needs a valid From < To and a positive max error.';
      return;
    }
    rangeConstraint = { from, to, maxError };
  }

  setSearchBusy(true);
  warnEl.textContent = '';
  try {
    const { costMean, costMax } = await buildCostMatrices(currentDomain, excludeFloor, warnEl, rangeConstraint);
    warnEl.textContent = '';
    const meanResults = dpSweepAdditive(costMean, n, maxK);
    const maxResults = dpSweepMinMax(costMax, n, maxK);
    renderDpResults(meanResults, maxResults, currentDomain, maxK, rangeConstraint);
  } finally {
    setSearchBusy(false);
  }
}

function renderDpResults(meanResults, maxResults, domain, maxK, rangeConstraint) {
  // "value" from the additive DP is a SUM across interior frequencies, not
  // directly the "General Mean" (which divides by the TOTAL frequency
  // count including the always-0 selected points) - rescale for an
  // apples-to-apples comparison with the Auto-search table above.
  const n = domain.frequencies.length;
  const meanByK = new Map(meanResults.map(r => [r.k, { ...r, generalMean: r.value / n }]));
  const maxByK = new Map(maxResults.map(r => [r.k, r]));

  const elbowK = findElbowK(maxResults.map(r => ({ k: r.k, value: r.value })));

  let rec = '';
  if (rangeConstraint) {
    const firstFeasibleK = Array.from({ length: maxK - 1 }, (_, idx) => idx + 2).find(k => maxByK.has(k));
    rec += `<div class="stat-pill">Constraint: |penalty| &le; ${fmt(rangeConstraint.maxError)} V for ${rangeConstraint.from}-${rangeConstraint.to} GHz</div>`;
    rec += firstFeasibleK
      ? `<div class="stat-pill">Minimum K that satisfies this constraint: <b>${firstFeasibleK}</b></div>`
      : `<div class="warn">No K up to ${maxK} can satisfy this constraint - raise "Sweep K up to", widen the range, or loosen the max error.</div>`;
  }
  rec += `<div class="stat-pill">Recommended K (knee of max-penalty-vs-K curve): <b>${elbowK ?? '-'}</b></div>`;
  rec += `<div class="muted" style="margin-top:4px;">Beyond this K, additional testing points reduce the worst-case penalty only marginally relative to the test-time cost of another point - see the sweep table below.</div>`;
  document.getElementById('dpRecommendation').innerHTML = rec;

  let h = '<table><tr><th>K</th><th>Optimal |General Mean|</th><th>Optimal |General Max|</th><th>Frequencies (mean-optimal)</th><th>Use</th><th>Frequencies (max-optimal)</th><th>Use</th></tr>';
  for (let k = 2; k <= maxK; k++) {
    const mr = meanByK.get(k), xr = maxByK.get(k);
    const isElbow = k === elbowK;
    const infeasible = rangeConstraint && !mr && !xr;
    const meanFreqStr = mr ? mr.breakpoints.map(idx => domain.frequencies[idx]).join(', ') : (infeasible ? 'infeasible' : '-');
    const maxFreqStr = xr ? xr.breakpoints.map(idx => domain.frequencies[idx]).join(', ') : (infeasible ? 'infeasible' : '-');
    h += `<tr${isElbow ? ' style="background:#fef3c7"' : ''}><td>${k}${isElbow ? ' <b>(recommended)</b>' : ''}</td>` +
      `<td>${mr ? fmt(mr.generalMean) : '-'}</td><td>${xr ? fmt(xr.value) : '-'}</td>` +
      `<td style="text-align:left">${meanFreqStr}</td>` +
      `<td class="use-cell">${mr ? `<button class="btn" onclick='applyCombo(${JSON.stringify(mr.breakpoints)})'>Apply</button>` : ''}</td>` +
      `<td style="text-align:left">${maxFreqStr}</td>` +
      `<td class="use-cell">${xr ? `<button class="btn" onclick='applyCombo(${JSON.stringify(xr.breakpoints)})'>Apply</button>` : ''}</td></tr>`;
  }
  h += '</table>';
  document.getElementById('dpSweepTable').innerHTML = h;
}

// ---- Rendering ----

function renderComboTable(container, results, sortKey, domain) {
  // Rank by magnitude (not raw signed value) - a large negative penalty (interpolation
  // underestimates true Vmin) is just as bad as a large positive one, not "better".
  const top = results.slice().sort((a, b) => Math.abs(a[sortKey]) - Math.abs(b[sortKey])).slice(0, 10);
  let h = '<table class="combo-table"><tr><th>#</th><th>Frequencies (GHz)</th><th>General Mean</th><th>General Max</th><th>Use</th></tr>';
  top.forEach((r, i) => {
    const freqStr = r.combo.map(idx => domain.frequencies[idx]).join(', ');
    h += `<tr><td>${i + 1}</td><td style="text-align:left">${freqStr}</td><td>${fmt(r.generalMean)}</td><td>${fmt(r.generalMax)}</td>` +
      `<td class="use-cell"><button class="btn" onclick='applyCombo(${JSON.stringify(r.combo)})'>Apply</button></td></tr>`;
  });
  h += '</table>';
  container.innerHTML = h;
}

// Display-only visibility: legend items toggle series / markers in the charts. Statistics, tables, the
// optimization and the data-quality review always use every data point regardless of this set.
const hiddenSeries = new Set();
const isHidden = (key) => !!key && hiddenSeries.has(key);
function toggleSeries(key) {
  if (hiddenSeries.has(key)) hiddenSeries.delete(key); else hiddenSeries.add(key);
  recompute();
}

function drawBoxChart(svgEl, freqs, series, options) {
  const svg = svgEl;
  while (svg.firstChild) svg.removeChild(svg.firstChild);
  const W = +svg.getAttribute('width'), H = +svg.getAttribute('height');
  const padL = 55, padR = 20, padT = 15, padB = 50;
  const plotW = W - padL - padR, plotH = H - padT - padB;

  let allVals = [];
  series.forEach(s => { if (!isHidden(s.key)) s.stats.forEach(st => { if (st) allVals.push(st.min, st.max); }); });
  options.extraLines && options.extraLines.forEach(l => { if (!isHidden(l.key)) l.values.forEach(v => { if (v !== null) allVals.push(v); }); });
  (options.markers || []).forEach(m => { if (!isHidden(m.kind)) allVals.push(m.v); });
  if (allVals.length === 0) allVals = [0, 1];
  let yMin = Math.min(...allVals), yMax = Math.max(...allVals);
  if (yMin === yMax) { yMin -= 0.1; yMax += 0.1; }
  const pad = (yMax - yMin) * 0.08;
  yMin -= pad; yMax += pad;

  function ns(tag) { return document.createElementNS('http://www.w3.org/2000/svg', tag); }
  function yPix(v) { return padT + plotH - (v - yMin) / (yMax - yMin) * plotH; }
  // Linear X axis: position proportional to the frequency value (the sweeps are not evenly spaced).
  const fNum = freqs.map(Number);
  const fLo = Math.min(...fNum), fHi = Math.max(...fNum);
  const xMargin = 28;
  function xCluster(i) {
    if (!(fHi > fLo)) return padL + plotW / 2;
    return padL + xMargin + (fNum[i] - fLo) / (fHi - fLo) * (plotW - 2 * xMargin);
  }
  let minGapPx = plotW;
  for (let i = 1; i < fNum.length; i++) {
    const g = Math.abs(xCluster(i) - xCluster(i - 1));
    if (g > 0.5 && g < minGapPx) minGapPx = g;
  }

  // axes
  const axis = ns('g');
  const yAxisLine = ns('line');
  yAxisLine.setAttribute('x1', padL); yAxisLine.setAttribute('x2', padL);
  yAxisLine.setAttribute('y1', padT); yAxisLine.setAttribute('y2', padT + plotH);
  yAxisLine.setAttribute('stroke', '#999');
  axis.appendChild(yAxisLine);
  const xAxisLine = ns('line');
  xAxisLine.setAttribute('x1', padL); xAxisLine.setAttribute('x2', padL + plotW);
  xAxisLine.setAttribute('y1', padT + plotH); xAxisLine.setAttribute('y2', padT + plotH);
  xAxisLine.setAttribute('stroke', '#999');
  axis.appendChild(xAxisLine);
  for (let t = 0; t <= 4; t++) {
    const v = yMin + t / 4 * (yMax - yMin);
    const txt = ns('text');
    txt.setAttribute('x', padL - 6); txt.setAttribute('y', yPix(v) + 3);
    txt.setAttribute('text-anchor', 'end'); txt.setAttribute('font-size', '10');
    txt.textContent = v.toFixed(3);
    axis.appendChild(txt);
  }
  const rowEnd = [-1e9, -1e9, -1e9];  // tick labels use up to three rows when they would overlap
  freqs.forEach((f, i) => {
    const txt = ns('text');
    const lx = xCluster(i), lw = String(f).length * 6 + 8;
    let row = rowEnd.findIndex(e => lx - lw / 2 >= e);
    if (row < 0) row = rowEnd.indexOf(Math.min(...rowEnd));
    rowEnd[row] = lx + lw / 2;
    txt.setAttribute('x', lx); txt.setAttribute('y', padT + plotH + 14 + row * 12);
    txt.setAttribute('text-anchor', 'middle'); txt.setAttribute('font-size', '10');
    const tick = ns('line');
    tick.setAttribute('x1', lx); tick.setAttribute('x2', lx);
    tick.setAttribute('y1', padT + plotH); tick.setAttribute('y2', padT + plotH + 4);
    tick.setAttribute('stroke', '#999');
    axis.appendChild(tick);
    txt.textContent = f;
    const xm = options.xMarks && options.xMarks[i];
    if (xm) {
      const ts = ns('tspan');
      ts.setAttribute('fill', xm.color); ts.setAttribute('font-weight', 'bold'); ts.setAttribute('font-size', '13');
      ts.textContent = xm.text;
      txt.appendChild(ts);
    }
    axis.appendChild(txt);
  });
  svg.appendChild(axis);

  const nSeries = series.length;
  const boxW = Math.max(3, Math.min(18, minGapPx / (nSeries + 1) - 1));

  series.forEach((s, si) => {
    if (isHidden(s.key)) return;
    const offset = (si - (nSeries - 1) / 2) * (boxW + 4);
    const g = ns('g');
    const meanPts = [];
    s.stats.forEach((st, i) => {
      const cx = xCluster(i) + offset;
      if (!st) return;
      // whisker
      const wl = ns('line');
      wl.setAttribute('x1', cx); wl.setAttribute('x2', cx);
      wl.setAttribute('y1', yPix(st.min)); wl.setAttribute('y2', yPix(st.max));
      wl.setAttribute('stroke', s.color); wl.setAttribute('stroke-width', '1');
      g.appendChild(wl);
      // box
      const rect = ns('rect');
      rect.setAttribute('x', cx - boxW / 2);
      rect.setAttribute('y', yPix(st.q3));
      rect.setAttribute('width', boxW);
      rect.setAttribute('height', Math.max(1, yPix(st.q1) - yPix(st.q3)));
      rect.setAttribute('fill', s.color); rect.setAttribute('fill-opacity', '0.35');
      rect.setAttribute('stroke', s.color);
      g.appendChild(rect);
      // median
      const ml = ns('line');
      ml.setAttribute('x1', cx - boxW / 2); ml.setAttribute('x2', cx + boxW / 2);
      ml.setAttribute('y1', yPix(st.median)); ml.setAttribute('y2', yPix(st.median));
      ml.setAttribute('stroke', s.color); ml.setAttribute('stroke-width', '2');
      g.appendChild(ml);
      meanPts.push([cx, yPix(st.mean)]);
    });
    if (meanPts.length > 1) {
      const poly = ns('polyline');
      poly.setAttribute('points', meanPts.map(p => p.join(',')).join(' '));
      poly.setAttribute('fill', 'none'); poly.setAttribute('stroke', s.color);
      poly.setAttribute('stroke-width', '1.5'); poly.setAttribute('stroke-dasharray', '4,2');
      g.appendChild(poly);
    }
    svg.appendChild(g);
  });

  (options.markers || []).forEach(m => {
    if (isHidden(m.kind)) return;
    const cx = xCluster(m.i), cy = yPix(m.v);
    let el;
    if (m.kind === 'out') {
      el = ns('circle');
      el.setAttribute('cx', cx); el.setAttribute('cy', cy); el.setAttribute('r', 5);
      el.setAttribute('fill', '#dc2626');
    } else {
      el = ns('polygon');
      el.setAttribute('points', `${cx - 5},${cy - 4} ${cx + 5},${cy - 4} ${cx},${cy + 6}`);
      el.setAttribute('fill', '#ea580c');
    }
    el.setAttribute('stroke', '#fff'); el.setAttribute('stroke-width', '1');
    const tt = ns('title'); tt.textContent = m.tip; el.appendChild(tt);
    svg.appendChild(el);
  });

  (options.extraLines || []).forEach(l => {
    if (isHidden(l.key)) return;
    const pts = [];
    l.values.forEach((v, i) => { if (v !== null) pts.push([xCluster(i), yPix(v)]); });
    if (pts.length > 1) {
      const poly = ns('polyline');
      poly.setAttribute('points', pts.map(p => p.join(',')).join(' '));
      poly.setAttribute('fill', 'none'); poly.setAttribute('stroke', l.color);
      poly.setAttribute('stroke-width', '2');
      svg.appendChild(poly);
    }
  });

  // ---- Cursor readout: crosshair + XY label (toggle: #cursorToggle) ----
  const cur = ns('g');
  cur.setAttribute('pointer-events', 'none');
  cur.style.display = 'none';
  const vLine = ns('line'), hLine = ns('line');
  [vLine, hLine].forEach(l => {
    l.setAttribute('stroke', '#6b7280'); l.setAttribute('stroke-width', '1'); l.setAttribute('stroke-dasharray', '3,3');
    cur.appendChild(l);
  });
  const yTag = ns('rect'), yTagTxt = ns('text');
  yTag.setAttribute('fill', '#374151'); yTag.setAttribute('rx', 3);
  yTagTxt.setAttribute('fill', '#fff'); yTagTxt.setAttribute('font-size', '10');
  const lblBox = ns('rect');
  lblBox.setAttribute('fill', '#111827'); lblBox.setAttribute('fill-opacity', '0.92'); lblBox.setAttribute('rx', 5);
  cur.appendChild(yTag); cur.appendChild(yTagTxt); cur.appendChild(lblBox);
  const lblLines = [];
  for (let k = 0; k < 14; k++) {
    const t = ns('text');
    t.setAttribute('font-size', '11'); t.setAttribute('font-family', 'Consolas, monospace'); t.setAttribute('fill', '#fff');
    cur.appendChild(t); lblLines.push(t);
  }
  svg.appendChild(cur);

  svg.onmouseleave = () => { cur.style.display = 'none'; };
  svg.onmousemove = (ev) => {
    const tog = document.getElementById('cursorToggle');
    const r = svg.getBoundingClientRect();
    const px = (ev.clientX - r.left) * (W / r.width), py = (ev.clientY - r.top) * (H / r.height);
    if ((tog && !tog.checked) || px < padL || px > padL + plotW || py < padT || py > padT + plotH) {
      cur.style.display = 'none'; return;
    }
    let idx = 0, bestD = Infinity;  // nearest frequency point on the linear axis
    for (let k = 0; k < freqs.length; k++) {
      const d = Math.abs(px - xCluster(k));
      if (d < bestD) { bestD = d; idx = k; }
    }
    const yVal = yMin + (padT + plotH - py) / plotH * (yMax - yMin);
    const cx = xCluster(idx);
    vLine.setAttribute('x1', cx); vLine.setAttribute('x2', cx); vLine.setAttribute('y1', padT); vLine.setAttribute('y2', padT + plotH);
    hLine.setAttribute('x1', padL); hLine.setAttribute('x2', padL + plotW); hLine.setAttribute('y1', py); hLine.setAttribute('y2', py);

    const yStr = yVal.toFixed(4);
    yTagTxt.textContent = yStr;
    yTagTxt.setAttribute('x', padL + 3); yTagTxt.setAttribute('y', Math.max(padT + 10, py - 3));
    yTag.setAttribute('x', padL); yTag.setAttribute('y', Math.max(padT, py - 13));
    yTag.setAttribute('width', yStr.length * 6 + 8); yTag.setAttribute('height', 13);

    const lines = [`X (frequency): ${freqs[idx]} GHz`, `Y (cursor):    ${yStr}`];
    series.forEach(s => {
      if (isHidden(s.key)) return;
      const st = s.stats[idx];
      lines.push(st
        ? `${s.label || 'series'}: mean ${fmt(st.mean)} med ${fmt(st.median)}`
        : `${s.label || 'series'}: no data`);
      if (st) lines.push(`   min ${fmt(st.min)} max ${fmt(st.max)} n=${st.n}`);
    });
    (options.extraLines || []).forEach(l => {
      if (isHidden(l.key)) return;
      lines.push(`${l.label || 'line'}: ${fmt(l.values[idx])}`);
    });
    const mk = (options.markers || []).filter(m => m.i === idx && !isHidden(m.kind));
    const nOut = mk.filter(m => m.kind === 'out').length, nDip = mk.filter(m => m.kind === 'dip').length;
    if (nOut) lines.push(`* ${nOut} outlier point(s) here`);
    if (nDip) lines.push(`\u2020 ${nDip} non-monotonic dip(s) end here`);

    const shown = lines.slice(0, lblLines.length);
    const lh = 14, boxW2 = Math.max(...shown.map(s => s.length)) * 6.6 + 14, boxH = shown.length * lh + 8;
    let bx = cx + 14, by = py + 14;
    if (bx + boxW2 > W - 4) bx = cx - 14 - boxW2;
    if (bx < 2) bx = 2;
    if (by + boxH > H - 4) by = Math.max(2, py - 14 - boxH);
    lblBox.setAttribute('x', bx); lblBox.setAttribute('y', by);
    lblBox.setAttribute('width', boxW2); lblBox.setAttribute('height', boxH);
    lblLines.forEach((t, k) => {
      if (k < shown.length) {
        t.textContent = shown[k];
        t.setAttribute('x', bx + 7); t.setAttribute('y', by + 4 + (k + 1) * lh - 3);
        t.style.display = '';
        t.setAttribute('fill', (shown[k].startsWith('*')) ? '#fca5a5' : (shown[k].startsWith('\u2020')) ? '#fdba74' : '#fff');
      } else {
        t.style.display = 'none';
      }
    });
    cur.style.display = '';
  };
}

function legendHtml(items) {
  return items.map(it => {
    const style = it.shape === 'dot' ? 'border-radius:50%;' : it.shape === 'tri' ? 'clip-path:polygon(0 0,100% 0,50% 100%);' : '';
    const tog = it.key ? ` toggle${isHidden(it.key) ? ' off' : ''}" onclick="toggleSeries('${it.key}')" title="Click to show / hide in the graph (display only; statistics keep all data)` : '';
    return `<span class="legend-item${tog}"><span class="legend-swatch" style="background:${it.color};${style}"></span>${it.label}</span>`;
  }).join('');
}

function esc(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

// Outlier points and non-monotonic dips of the current domain (all kept in the data).
function collectIssues(domain) {
  const outs = [], dips = [];
  domain.units.forEach(u => {
    u.outlier.forEach((d, i) => { if (d) outs.push({ id: u.id, i, v: u.vmin[i], detail: d }); });
    u.dips.forEach(dp => dips.push({ id: u.id, from: dp.from, to: dp.to, drop: dp.drop, toAtFloor: dp.toAtFloor,
      vFrom: u.vmin[dp.from], vTo: u.vmin[dp.to] }));
  });
  return { outs, dips };
}

function renderIssues(domain, issues) {
  const f = domain.frequencies;
  const nUnits = domain.units.length;
  const outSamples = new Set(issues.outs.map(o => o.id)).size;
  const dipSamples = new Set(issues.dips.map(d => d.id)).size;
  const floorDips = issues.dips.filter(d => d.toAtFloor).length;
  let notes = '';
  notes += issues.outs.length
    ? `<div class="issue-line out"><span class="flag-out">*</span> <b>${issues.outs.length} outlier point(s)</b> in ${outSamples} of ${nUnits} samples - red dots on the graph, <span class="flag-out">*</span> on the frequency axis. Details below; consider re-running the DOE for these samples / frequencies.</div>`
    : `<div class="issue-line ok"><span class="flag-out">*</span> No outlier points flagged in this domain.</div>`;
  notes += issues.dips.length
    ? `<div class="issue-line dip"><span class="flag-dip">&dagger;</span> <b>${dipSamples} of ${nUnits} samples are non-monotonic</b> (${issues.dips.length} dip(s): Vmin falls although frequency rises; ${floorDips} end at the sweep floor) - orange triangles on the graph, <span class="flag-dip">&dagger;</span> on the frequency axis. Details below.</div>`
    : `<div class="issue-line ok"><span class="flag-dip">&dagger;</span> All samples are monotonic (Vmin never falls as frequency rises).</div>`;
  document.getElementById('issueNotes').innerHTML = notes;

  let t = '';
  t += `<b class="flag-out">* Outlier points (${issues.outs.length})</b>`;
  if (issues.outs.length) {
    const rows = issues.outs.slice().sort((a, b) => a.id < b.id ? -1 : a.id > b.id ? 1 : a.i - b.i);
    t += '<div class="scroll-box"><table><tr><th>Sample</th><th>Frequency (GHz)</th><th>Vmin (V)</th><th>Why flagged</th></tr>' +
      rows.map(o => `<tr><td>${esc(o.id)}</td><td>${f[o.i]}</td><td>${fmt(o.v, 3)}</td><td class="txt">${esc(o.detail)}</td></tr>`).join('') +
      '</table></div>';
  } else {
    t += '<div class="muted" style="margin:4px 0 12px 0;">none</div>';
  }
  t += `<b class="flag-dip">&dagger; Non-monotonic dips (${issues.dips.length} in ${dipSamples} samples)</b>`;
  if (issues.dips.length) {
    const rows = issues.dips.slice().sort((a, b) => b.drop - a.drop);
    t += '<div class="scroll-box"><table><tr><th>Sample</th><th>From (GHz @ V)</th><th>To (GHz @ V)</th><th>Drop (V)</th><th>Note</th></tr>' +
      rows.map(d => `<tr><td>${esc(d.id)}</td><td>${f[d.from]} @ ${fmt(d.vFrom, 3)}</td><td>${f[d.to]} @ ${fmt(d.vTo, 3)}</td><td>${fmt(d.drop, 3)}</td><td class="txt">${d.toAtFloor ? 'lower point is at the sweep floor (censored)' : ''}</td></tr>`).join('') +
      '</table></div>';
  } else {
    t += '<div class="muted" style="margin:4px 0 12px 0;">none</div>';
  }
  document.getElementById('issueTables').innerHTML = t;
}

// ---- App state ----

let currentDomain = null;
let selectedIdx = new Set();
let snapshotCount = 0;

function domainByName(name) { return VF_DATA.domains.find(d => d.name === name); }

function initDomainSelect() {
  const sel = document.getElementById('domainSelect');
  VF_DATA.domains.forEach(d => {
    const o = document.createElement('option');
    o.value = d.name;
    const flags = [];
    if (d.outlierPoints) flags.push(`${d.outlierPoints} outlier pts`);
    if (d.nonMonoSamples) flags.push(`${d.nonMonoSamples} non-monotonic`);
    o.textContent = `${d.name} (${d.units.length} units, ${d.frequencies.length} freqs)` + (flags.length ? ` \u26A0 ${flags.join(', ')}` : '');
    sel.appendChild(o);
  });
  sel.addEventListener('change', () => loadDomain(sel.value));
  loadDomain(VF_DATA.domains[0].name);
}

function loadDomain(name) {
  currentDomain = domainByName(name);
  const n = currentDomain.frequencies.length;
  selectedIdx = new Set([0, n - 1]);
  renderFreqGrid();
  document.getElementById('targetK').max = n;
  document.getElementById('targetK').value = Math.min(5, n);
  document.getElementById('dpMaxK').max = n;
  // default to the FULL point count so the sweep table shows the complete
  // achievable-error curve out of the box, not just a capped preview.
  document.getElementById('dpMaxK').value = n;
  // combo/DP tables hold frequency indices from the PREVIOUS domain - stale
  // and misleading (and their "Apply" buttons would apply the wrong
  // domain's indices), so clear them on every domain switch.
  document.getElementById('topByMean').innerHTML = '';
  document.getElementById('topByMax').innerHTML = '';
  document.getElementById('autoWarning').textContent = '';
  document.getElementById('dpRecommendation').innerHTML = '';
  document.getElementById('dpSweepTable').innerHTML = '';
  document.getElementById('dpWarning').textContent = '';
  recompute();
}

function renderFreqGrid() {
  const grid = document.getElementById('freqGrid');
  grid.innerHTML = '';
  currentDomain.frequencies.forEach((f, i) => {
    const forced = (i === 0 || i === currentDomain.frequencies.length - 1);
    const chip = document.createElement('label');
    chip.className = 'freq-chip' + (selectedIdx.has(i) ? ' selected' : '') + (forced ? ' forced' : '');
    chip.innerHTML = `<input type="checkbox" ${selectedIdx.has(i) ? 'checked' : ''} ${forced ? 'disabled' : ''}> ${f} GHz`;
    if (!forced) {
      chip.addEventListener('click', (e) => {
        e.preventDefault();
        if (selectedIdx.has(i)) selectedIdx.delete(i); else selectedIdx.add(i);
        renderFreqGrid();
        recompute();
      });
    }
    grid.appendChild(chip);
  });
  document.getElementById('selectedCount').textContent = selectedIdx.size;
  document.getElementById('totalCount').textContent = currentDomain.frequencies.length;
}

function applyCombo(combo) {
  selectedIdx = new Set(combo);
  renderFreqGrid();
  recompute();
  window.scrollTo({ top: document.getElementById('freqGrid').offsetTop - 80, behavior: 'smooth' });
}

function recompute() {
  const excludeFloor = document.getElementById('excludeFloor').checked;
  const unitResults = computePenaltyMatrix(currentDomain, selectedIdx);
  const fStats = freqPenaltyStats(unitResults, currentDomain, excludeFloor);
  const g = generalStats(fStats);

  // top chart: actual vs interpolated vmin
  const actualStats = currentDomain.frequencies.map((f, i) => boxStats(unitResults.map(u => u.vmin[i])));
  const interpStats = currentDomain.frequencies.map((f, i) => boxStats(unitResults.map(u => u.interp[i])));
  document.getElementById('legendTop').innerHTML = legendHtml([
    { key: 'actual', color: '#2563eb', label: 'Actual Vmin' },
    { key: 'interp', color: '#f59e0b', label: 'Interpolated Vmin' },
    { key: 'out', color: '#dc2626', shape: 'dot', label: 'Outlier point *' },
    { key: 'dip', color: '#ea580c', shape: 'tri', label: 'Non-monotonic dip &dagger;' },
  ]);
  const issues = collectIssues(currentDomain);
  const markers = [];
  const xMarks = currentDomain.frequencies.map(() => ({ out: false, dip: false }));
  issues.outs.forEach(o => {
    markers.push({ i: o.i, v: o.v, kind: 'out', tip: `OUTLIER ${o.id} @ ${currentDomain.frequencies[o.i]} GHz = ${fmt(o.v, 3)} V: ${o.detail}` });
    xMarks[o.i].out = true;
  });
  issues.dips.forEach(d => {
    markers.push({ i: d.to, v: d.vTo, kind: 'dip', tip: `NON-MONOTONIC ${d.id}: ${currentDomain.frequencies[d.from]} GHz ${fmt(d.vFrom, 3)} V -> ${currentDomain.frequencies[d.to]} GHz ${fmt(d.vTo, 3)} V (drop ${fmt(d.drop, 3)} V)` });
    xMarks[d.to].dip = true;
  });
  const xMarkSpec = xMarks.map(m => {
    const o = m.out && !isHidden('out'), d = m.dip && !isHidden('dip');
    return (o || d) ? { text: (o ? '*' : '') + (d ? '\u2020' : ''), color: o ? '#dc2626' : '#ea580c' } : null;
  });
  drawBoxChart(document.getElementById('chartTop'), currentDomain.frequencies, [
    { key: 'actual', stats: actualStats, color: '#2563eb', label: 'Actual Vmin' },
    { key: 'interp', stats: interpStats, color: '#f59e0b', label: 'Interp Vmin' },
  ], { markers, xMarks: xMarkSpec });
  renderIssues(currentDomain, issues);

  // bottom chart: penalty
  const maxPenaltyLine = fStats.map(s => s ? s.max : null);
  document.getElementById('legendBottom').innerHTML = legendHtml([
    { key: 'pen', color: '#16a34a', label: 'Penalty (box + mean)' },
    { key: 'maxpen', color: '#7c3aed', label: 'Max Penalty (line)' },
  ]);
  drawBoxChart(document.getElementById('chartBottom'), currentDomain.frequencies, [
    { key: 'pen', stats: fStats, color: '#16a34a', label: 'Penalty' },
  ], { extraLines: [{ key: 'maxpen', values: maxPenaltyLine, color: '#7c3aed', label: 'Max penalty' }] });

  document.getElementById('generalStats').innerHTML =
    `<span class="stat-pill">General Mean(Mean_Penalty_by_Freq): ${fmt(g.generalMean)}</span>` +
    `<span class="stat-pill">General Max(Mean_Penalty_by_Freq): ${fmt(g.generalMax)}</span>`;

  let th = '<table><tr><th>Frequency (GHz)</th><th>N</th><th>Mean</th><th>Min</th><th>2.5%</th><th>25%</th><th>Median</th><th>75%</th><th>97.5%</th><th>Max</th></tr>';
  currentDomain.frequencies.forEach((f, i) => {
    const s = fStats[i];
    const vals = unitResults.map(u => u.penalty[i]).filter(v => v !== null);
    const sorted = vals.slice().sort((a, b) => a - b);
    th += `<tr><td>${f}${selectedIdx.has(i) ? ' (testing)' : ''}</td><td>${s ? s.n : 0}</td><td>${fmt(s && s.mean)}</td>` +
      `<td>${fmt(s && s.min)}</td><td>${fmt(percentile(sorted, 2.5))}</td><td>${fmt(percentile(sorted, 25))}</td>` +
      `<td>${fmt(s && s.median)}</td><td>${fmt(percentile(sorted, 75))}</td><td>${fmt(percentile(sorted, 97.5))}</td><td>${fmt(s && s.max)}</td></tr>`;
  });
  th += '</table>';
  document.getElementById('freqStatsTable').innerHTML = th;
}

let searchBusy = false;
function setSearchBusy(busy) {
  searchBusy = busy;
  ['domainSelect', 'autoBtn', 'semiAutoBtn', 'detailsBtn', 'clearBtn', 'targetK', 'excludeFloor', 'dpRunBtn', 'dpMaxK',
   'rangeConstraintEnabled', 'rangeFrom', 'rangeTo', 'rangeMaxError'].forEach(id => {
    document.getElementById(id).disabled = busy;
  });
  document.getElementById('freqGrid').style.pointerEvents = busy ? 'none' : '';
  document.getElementById('freqGrid').style.opacity = busy ? '0.6' : '';
}

async function runAuto(mode) {
  if (searchBusy) return;
  const excludeFloor = document.getElementById('excludeFloor').checked;
  const k = parseInt(document.getElementById('targetK').value, 10);
  const n = currentDomain.frequencies.length;
  const warnEl = document.getElementById('autoWarning');
  warnEl.textContent = '';
  if (k < 2 || k > n) { warnEl.textContent = `K must be between 2 and ${n}.`; return; }

  const combosCount = nChooseK(n - 2, k - 2);
  const sampleCount = currentDomain.units.length;
  const estimatedWork = combosCount * sampleCount;

  setSearchBusy(true);
  try {
    let results;
    let fallbackNotice = '';
    if (mode === 'auto') {
      if (combosCount > EXHAUSTIVE_CAP || estimatedWork > MAX_EXHAUSTIVE_WORK) {
        fallbackNotice = `Exhaustive search would evaluate ${combosCount} combinations x ${sampleCount} samples (too large) - ran Semi-Auto (greedy) instead.`;
        warnEl.textContent = fallbackNotice;
        await yieldToUI();
        results = [await autoSearchGreedyAsync(currentDomain, k, excludeFloor, warnEl)];
      } else {
        results = await autoSearchExhaustiveAsync(currentDomain, k, excludeFloor, warnEl);
      }
    } else {
      results = [await autoSearchGreedyAsync(currentDomain, k, excludeFloor, warnEl)];
    }
    warnEl.textContent = fallbackNotice;
    renderComboTable(document.getElementById('topByMean'), results, 'generalMean', currentDomain);
    renderComboTable(document.getElementById('topByMax'), results, 'generalMax', currentDomain);
  } finally {
    setSearchBusy(false);
  }
}

function takeSnapshot() {
  const excludeFloor = document.getElementById('excludeFloor').checked;
  const unitResults = computePenaltyMatrix(currentDomain, selectedIdx);
  const fStats = freqPenaltyStats(unitResults, currentDomain, excludeFloor);
  const g = generalStats(fStats);
  snapshotCount++;
  const freqList = Array.from(selectedIdx).sort((a, b) => a - b).map(i => currentDomain.frequencies[i]);
  const name = freqList.join('_');
  const div = document.createElement('div');
  div.className = 'snapshot';
  div.innerHTML = `<b>Snapshot ${snapshotCount}: ${name}</b><br>` +
    `<span class="stat-pill">Selected: ${freqList.join(', ')} GHz</span>` +
    `<span class="stat-pill">General Mean: ${fmt(g.generalMean)}</span>` +
    `<span class="stat-pill">General Max: ${fmt(g.generalMax)}</span>`;
  document.getElementById('snapshots').prepend(div);
}

document.addEventListener('DOMContentLoaded', () => {
  document.getElementById('subtitle').textContent =
    `Source: ${VF_DATA.sourceCsv || 'n/a'} - generated ${VF_DATA.generatedAt || ''}`;
  initDomainSelect();
  document.getElementById('excludeFloor').addEventListener('change', recompute);
  document.getElementById('clearBtn').addEventListener('click', () => {
    const n = currentDomain.frequencies.length;
    selectedIdx = new Set([0, n - 1]);
    renderFreqGrid();
    recompute();
  });
  document.getElementById('autoBtn').addEventListener('click', () => runAuto('auto'));
  document.getElementById('semiAutoBtn').addEventListener('click', () => runAuto('semi'));
  document.getElementById('detailsBtn').addEventListener('click', takeSnapshot);
  document.getElementById('dpRunBtn').addEventListener('click', () => { if (!searchBusy) runDpAnalysis(); });
});
</script>
</body>
</html>
"""


def build_html(domains, source_csv_name):
    from datetime import datetime, timezone

    data = {
        "domains": domains,
        "sourceCsv": source_csv_name,
        "generatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
    }
    return HTML_TEMPLATE.replace("__VF_DATA_JSON__", json.dumps(data))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_path", help="Path to the high-resolution Vmin sweep CSV")
    parser.add_argument("-o", "--output", help="Output HTML path (default: <csv>_vf_curve_optimizer.html next to the CSV)")
    args = parser.parse_args()

    csv_path = Path(args.csv_path)
    if not csv_path.exists():
        print(f"ERROR: CSV not found: {csv_path}", file=sys.stderr)
        sys.exit(1)

    domains = load_domains(csv_path)
    if not domains:
        print("ERROR: no usable rows found in CSV", file=sys.stderr)
        sys.exit(1)

    out_path = Path(args.output) if args.output else csv_path.with_name(csv_path.stem + "_vf_curve_optimizer.html")
    html_out = build_html(domains, csv_path.name)
    out_path.write_text(html_out, encoding="utf-8")

    print(f"Wrote {out_path}")
    for d in domains:
        n_incomplete = sum(1 for u in d["units"] if not u["complete"])
        n_cores = len({u["core"] for u in d["units"]})
        sample_label = "unit-core samples" if n_cores > 1 else "units"
        print(f"  domain '{d['name']}': {len(d['units'])} {sample_label}, {len(d['frequencies'])} frequencies"
              + (f" ({n_incomplete} missing some frequencies)" if n_incomplete else ""))


if __name__ == "__main__":
    main()
