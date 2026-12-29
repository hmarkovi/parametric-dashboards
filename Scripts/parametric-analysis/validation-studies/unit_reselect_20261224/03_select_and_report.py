"""Step 3: select 5 'bad' and 5 'good' Atom units from the 160-unit candidate list and build the selection HTML.

Input : cand_session_summary.csv, cand_sensor_values.csv.gz, cand_unit_test_summary.csv  (02_parse_atom_dts.py)
        ../atom_dts_core_delta_20261223/atom_dts_all_tests_unit_summary.csv  (existing data, same definitions - reference only)
        ../dts_ups_upm_20261223/heat_scores_session.parquet                   (existing scored data, cross-check only)
Output: unit_selection.csv, 20261224_atom_dts_unit_reselection.html

Unit-level definitions (unit = hottest session if the unit was tested in several lots):
  max_dts_C      hottest Atom sensor over all test instances of the unit's sessions
  delta_at_hot_C Atom-to-Atom shift in the test instance where that hottest sensor occurs (max core peak - min core peak)
BAD  : max_dts_C >= 120 C, ranked by sqrt(P(max_dts) * P(delta_at_hot)) with P = percentile within the 160 candidates; top 5.
GOOD : max_dts_C <= candidate median (normal temperature), every session with >= 45 test instances, ranked by the mean percentile of
       delta_at_hot (max over the unit's sessions) and median delta (max over sessions), lowest first; top 5.
"""
from __future__ import annotations

import html
import json
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

HERE = Path(__file__).resolve().parent
VAL = HERE.parent
CORES = ["A0", "A1", "A2", "A3"]
HOT_C = 120.0
N_SEL = 5
MIN_TESTS = 45

s = pd.read_csv(HERE / "cand_session_summary.csv")
long = pd.read_csv(HERE / "cand_sensor_values.csv.gz")
ref = pd.read_csv(VAL / "atom_dts_core_delta_20261223" / "atom_dts_all_tests_unit_summary.csv")
sc = pd.read_parquet(VAL / "dts_ups_upm_20261223" / "heat_scores_session.parquet")
UNITS = [x.strip() for x in (HERE / "candidate_units.txt").read_text().split() if x.strip()]

# ---------------------------------------------------------------- unit table
g = s.groupby("unit")
hot_idx = g.max_dts_C.idxmax()
u = s.loc[hot_idx].set_index("unit")
u = u[["lot", "SORT_LOT", "SORT_WAFER", "SORT_X", "SORT_Y", "max_dts_C", "hot_test", "hottest_core", "hottest_sensor", "delta_at_hot_C",
       "delta_median_C", "n_tests_over_120", "peak_A0", "peak_A1", "peak_A2", "peak_A3"]].rename(columns={"lot": "hot_session_lot"})
u["sessions"] = g.size()
u["min_tests_in_session"] = g.n_tests.min()
u["dhot_max_sessions"] = g.delta_at_hot_C.max()
u["dmed_max_sessions"] = g.delta_median_C.max()
u["max_dts_other_sessions_min"] = g.max_dts_C.min()
u = u.reset_index()
pct = lambda x: x.rank(pct=True)  # noqa: E731
u["P_temp"] = pct(u.max_dts_C)
u["P_delta"] = pct(u.delta_at_hot_C)
u["bad_score"] = np.sqrt(u.P_temp * u.P_delta) * 100
u["good_score"] = (1 - (pct(u.dhot_max_sessions) + pct(u.dmed_max_sessions)) / 2) * 100
median_t = float(u.max_dts_C.median())

bad_pool = u[u.max_dts_C >= HOT_C]
bad = bad_pool.sort_values(["bad_score", "max_dts_C"], ascending=False).head(N_SEL)
good_pool = u[(u.max_dts_C <= median_t) & (u.min_tests_in_session >= MIN_TESTS)]
good = good_pool.sort_values(["good_score", "max_dts_C"], ascending=[False, True]).head(N_SEL)
u["group"] = np.where(u.unit.isin(bad.unit), "BAD", np.where(u.unit.isin(good.unit), "GOOD", ""))

# cross-check against the merged/scored dataset (different delta definition: delta to same-type neighbour)
x = sc.groupby("VISUAL_ID").agg(AtomHeatScore=("AtomHeatScore", "max"), Atom_Tmax_merged=("Atom_Tmax", "max"), Atom_Dsame_merged=("Atom_Dsame_max", "max"))
u = u.merge(x, left_on="unit", right_index=True, how="left")
u.sort_values("bad_score", ascending=False).to_csv(HERE / "unit_selection.csv", index=False)
bad = u.set_index("unit").loc[bad.unit].reset_index()
good = u.set_index("unit").loc[good.unit].reset_index()
sel = pd.concat([bad, good])
sel.to_csv(HERE / "unit_selection_10.csv", index=False)

# ---------------------------------------------------------------- figures
sensors = sorted(long.sensor.unique())


def matrix(unit: str, lot: str, test: str) -> list[list[float | None]]:
    d = long[(long.unit == unit) & (long.lot == lot) & (long.test == test)].groupby(["core", "sensor"]).dts.max().unstack("sensor")
    d = d.reindex(index=CORES, columns=sensors)
    return [[None if np.isnan(v) else float(v) for v in row] for row in d.to_numpy()]


fig_sc = go.Figure()
rf = ref.sort_values("max_dts_C", ascending=False).drop_duplicates("unit")
fig_sc.add_trace(go.Scatter(x=rf.max_dts_C, y=rf.delta_at_hot_test_C, mode="markers", name=f"existing data (all-tests report, {len(rf)} units)",
                            marker=dict(color="#b8b8b8", size=6, opacity=.55), customdata=rf.unit, hovertemplate="%{customdata} (existing)<br>%{x:.1f} C, delta %{y:.1f} C<extra></extra>"))
oth = u[u.group == ""]
fig_sc.add_trace(go.Scatter(x=oth.max_dts_C, y=oth.delta_at_hot_C, mode="markers", name=f"candidate list ({len(u)} units)",
                            marker=dict(color="#1261a0", size=8, opacity=.8), customdata=np.column_stack([oth.unit, oth.hot_session_lot, oth.sessions]),
                            hovertemplate="%{customdata[0]} (%{customdata[1]}, %{customdata[2]} sessions)<br>%{x:.1f} C, delta %{y:.1f} C<extra></extra>"))
for nm, d, colr, sym in (("selected BAD", bad, "#d62728", "star"), ("selected GOOD", good, "#2ca02c", "diamond")):
    fig_sc.add_trace(go.Scatter(x=d.max_dts_C, y=d.delta_at_hot_C, mode="markers+text", text=d.unit.str[-5:], textposition="top center", textfont=dict(size=10), name=nm,
                                marker=dict(color=colr, size=16, symbol=sym, line=dict(color="#111", width=1)), customdata=d.unit,
                                hovertemplate="%{customdata}<br>%{x:.1f} C, delta %{y:.1f} C<extra></extra>"))
fig_sc.add_vline(x=HOT_C, line=dict(color="red", dash="dash"), annotation_text=f"{HOT_C:.0f} C")
fig_sc.add_vline(x=median_t, line=dict(color="green", dash="dot"), annotation_text=f"candidate median {median_t:.1f} C", annotation_position="bottom right")
fig_sc.update_layout(template="plotly_white", height=620, width=1500, xaxis_title="Hottest Atom sensor of the unit (C)",
                     yaxis_title="Atom-to-Atom shift in the hottest test instance (max - min core peak, C)",
                     title="Temperature vs Atom-to-Atom DTS shift (candidate list in blue; existing data in grey for reference)")

rows = N_SEL
fig_h = make_subplots(rows=rows, cols=2, vertical_spacing=.07, horizontal_spacing=.08,
                      subplot_titles=[f"{grp} {r.unit} (lot {r.hot_session_lot}) {r.max_dts_C:.1f} C, shift {r.delta_at_hot_C:.1f} C" for pair in zip(bad.itertuples(), good.itertuples()) for grp, r in zip(("BAD", "GOOD"), pair)])
for i, (b, gd) in enumerate(zip(bad.itertuples(), good.itertuples()), 1):
    for j, r in enumerate((b, gd), 1):
        fig_h.add_trace(go.Heatmap(z=matrix(r.unit, r.hot_session_lot, r.hot_test), x=[f"S{k}" for k in sensors], y=CORES, zmin=70, zmax=130, colorscale="Turbo",
                                   hoverongaps=False, showscale=(i == 1 and j == 2), colorbar=dict(title="C", len=.3),
                                   hovertemplate=f"{r.unit}<br>%{{y}}%{{x}}: %{{z:.1f}} C<extra></extra>"), row=i, col=j)
        fig_h.update_yaxes(autorange="reversed", row=i, col=j)
        fig_h.update_xaxes(tickfont=dict(size=8), row=i, col=j)
fig_h.update_layout(template="plotly_white", height=330 * rows + 60, width=1500,
                    title="Atom DTS map (core x sensor) in the hottest test instance - BAD left, GOOD right (same 70-130 C scale)")

# ---------------------------------------------------------------- html
def tab(d: pd.DataFrame, cols: list[str]) -> str:
    return d[cols].to_html(index=False, classes="t", float_format=lambda v: f"{v:.1f}", na_rep="")


sel_cols = ["group", "unit", "hot_session_lot", "SORT_LOT", "SORT_WAFER", "SORT_X", "SORT_Y", "max_dts_C", "hottest_sensor", "delta_at_hot_C", "delta_median_C",
            "peak_A0", "peak_A1", "peak_A2", "peak_A3", "sessions", "n_tests_over_120", "bad_score", "good_score", "AtomHeatScore", "hot_test"]
ucols = ["group", "unit", "hot_session_lot", "SORT_LOT", "SORT_WAFER", "SORT_X", "SORT_Y", "max_dts_C", "delta_at_hot_C", "delta_median_C", "peak_A0", "peak_A1", "peak_A2",
         "peak_A3", "sessions", "dhot_max_sessions", "min_tests_in_session", "n_tests_over_120", "bad_score", "good_score", "AtomHeatScore", "hot_test"]


def cell(v):
    if isinstance(v, (float, np.floating)):
        return "" if np.isnan(v) else f"{v:.1f}"
    return html.escape(str(v))


ut = u.sort_values("bad_score", ascending=False)
body_rows = "".join(f"<tr class='{r.group.lower()}'>" + "".join(f"<td>{cell(getattr(r, c))}</td>" for c in ucols) + "</tr>" for r in ut.itertuples())
n_in_scored = int(u.AtomHeatScore.notna().sum())
overlap = u[u.AtomHeatScore.notna()]
rho = overlap[["max_dts_C", "Atom_Tmax_merged"]].corr(method="spearman").iloc[0, 1] if len(overlap) > 3 else float("nan")
page = f"""<!doctype html><html><head><meta charset='utf-8'><title>Atom DTS unit re-selection</title>
<style>body{{font-family:Segoe UI,Arial;margin:24px;color:#19283b}}table.t,table#all{{border-collapse:collapse;font-size:12px}}th,td{{border:1px solid #d5deea;padding:3px 7px;text-align:right}}
td:last-child{{text-align:left}}th{{background:#e8f0fa;cursor:pointer;position:sticky;top:0}}tr.bad td{{background:#ffe0dc;font-weight:600}}tr.good td{{background:#dff3df;font-weight:600}}
.box{{max-height:560px;overflow:auto}}label{{margin-right:14px}}.warn{{background:#fff6dd;padding:8px 12px;border-left:4px solid #e0a800}}</style></head><body>
<h1>NVLAX Atom DTS - new unit selection from the supplied 160-unit list</h1>
<p>Data: fresh AQUA pull (GER, CLASSHOT 6248, tests *ATOM*DTS*, latest records) for <b>all {len(UNITS)} requested units</b>; {u.unit.nunique()} have Atom A0-A3 sensor strings
({len(s)} unit sessions = unit x lot, {long.test.nunique()} test instances). The selection comes <b>only</b> from this list. Existing data (grey) is shown for reference only:
none of the {len(UNITS)} units was in the earlier Atom DTS reports.</p>
<h2>Selection rules</h2>
<ul>
<li><b>Atom-to-Atom shift</b> of a test instance = hottest minus coolest per-core peak (A0..A3, each core's peak = its hottest sensor). The unit value is the shift in the
test instance where the unit is hottest (same definition as the all-tests report). A unit tested in several lots is represented by its hottest session; all sessions are in the CSV.</li>
<li><b>BAD (5)</b>: hottest sensor &ge; {HOT_C:.0f} C, ranked by sqrt(percentile of temperature x percentile of shift) within the {len(u)} candidates.</li>
<li><b>GOOD (5)</b>: hottest sensor &le; candidate median ({median_t:.1f} C) so the low shift is not simply a cold unit, at least {MIN_TESTS} test instances in every session, ranked by
the mean percentile of the shift in the hottest test and of the median shift over all test instances (max over the unit's sessions), lowest first.</li>
</ul>
<div class='warn'><b>Notes.</b> The shift at the hottest test varies a lot between test instances (the largest shift over any test instance is 19-40 C for nearly every unit), so the hottest-test
shift is used, as in the earlier report. For {n_in_scored} of the {len(u)} units a scored session also exists in the merged DTS/UPM dataset (column AtomHeatScore; it uses a different delta, to the same-type
neighbour, and is shown only as a cross-check; Spearman of hottest Atom DTS: {rho:.2f}). Floorplan position of A0..A3 is the earlier assumption (A2 A0 / A3 A1).</div>
<h2>Selected units</h2>{tab(sel, sel_cols)}
<h2>Temperature vs Atom-to-Atom shift</h2>{fig_sc.to_html(full_html=False, include_plotlyjs=True)}
<h2>Atom DTS maps of the 10 selected units</h2>{fig_h.to_html(full_html=False, include_plotlyjs=False)}
<h2>All {len(u)} candidates</h2><p><label><input type='checkbox' id='fS'> selected only</label> Click a header to sort. Red = BAD, green = GOOD. peak_A0..A3 = per-core peak in the hottest test instance.</p>
<div class='box'><table id='all'><thead><tr>{''.join(f'<th>{c}</th>' for c in ucols)}</tr></thead><tbody>{body_rows}</tbody></table></div>
<script>const tb=document.querySelector('#all tbody');const hdr=[...document.querySelectorAll('#all th')];
hdr.forEach((h,i)=>h.onclick=()=>{{const asc=h.dataset.a!=='1';hdr.forEach(x=>x.dataset.a='0');h.dataset.a=asc?'1':'0';
const rows=[...tb.rows].sort((a,b)=>{{const x=a.cells[i].textContent,y=b.cells[i].textContent,nx=parseFloat(x),ny=parseFloat(y);
const c=(!isNaN(nx)&&!isNaN(ny)&&x!==''&&y!=='')?nx-ny:x.localeCompare(y);return asc?c:-c;}});rows.forEach(r=>tb.appendChild(r));}});
document.getElementById('fS').onchange=e=>{{[...tb.rows].forEach(r=>{{r.style.display=(e.target.checked&&r.cells[0].textContent==='')?'none':'';}});}};</script>
</body></html>"""
out = HERE / "20261224_atom_dts_unit_reselection.html"
out.write_text(page, encoding="utf-8")
pd.set_option("display.width", 250)
print(sel[["group", "unit", "hot_session_lot", "SORT_LOT", "SORT_WAFER", "max_dts_C", "delta_at_hot_C", "delta_median_C", "sessions", "dhot_max_sessions", "bad_score", "good_score", "AtomHeatScore"]].round(1).to_string(index=False))
print("median temp", median_t, "| bad pool", len(bad_pool), "good pool", len(good_pool), "| overlap with scored", n_in_scored, "rho", rho)
print(out, out.stat().st_size)
