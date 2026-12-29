"""Atom DTS per core / sensor map, core-to-core delta and >120C screen for one AQUA/TRACE test-results workbook."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

SRC = Path(r"R:\Products\NVL\NVL-AX\Analysis\2026_51_DTS Cores and Atom uniformity"
           r"\ATSPEED_ATOM_VMIN_K_F5XATLO_X_AT_F7_4600_OCC_TestResults.xlsx")
HERE = Path(__file__).resolve().parent
SUBSET = [x.strip() for x in (HERE / "subset_units.txt").read_text().split() if x.strip()]
CORES = ["A0", "A1", "A2", "A3"]
SENSOR = re.compile(r"^(A[0-3])S(\d+)$")
HOT_C = 120.0
N_SELECT = 10


def load() -> pd.DataFrame:
    raw = pd.read_excel(SRC, dtype=str)
    raw = raw[raw["Test Name"].str.endswith("_OCC_DTS")].copy()
    if raw.Unit.duplicated().any():
        raise ValueError("Duplicate DTS rows for a unit; cannot pick a retest safely")
    rec = []
    for r in raw.itertuples(index=False):
        session = r[2]
        lot = session.split("_")[0]
        for tok in str(r.Result).split("|"):
            name, _, val = tok.partition(":")
            m = SENSOR.fullmatch(name.strip())
            if m:
                rec.append((r.Unit, lot, session, m.group(1), int(m.group(2)), float(val)))
    return pd.DataFrame(rec, columns=["unit", "lot", "session", "core", "sensor", "dts"])


def unit_table(long: pd.DataFrame) -> pd.DataFrame:
    peak = long.groupby(["unit", "core"]).dts.max().unstack("core")[CORES]
    mean = long.groupby(["unit", "core"]).dts.mean().unstack("core")[CORES]
    first = long.drop_duplicates("unit").set_index("unit")[["lot", "session"]]
    t = first.join(peak.add_prefix("peak_")).join(mean.add_prefix("mean_").round(2))
    p = peak.to_numpy()
    t["hottest_core"] = [CORES[i] for i in p.argmax(axis=1)]
    t["coolest_core"] = [CORES[i] for i in p.argmin(axis=1)]
    t["max_dts_C"] = p.max(axis=1)
    t["delta_peak_C"] = p.max(axis=1) - p.min(axis=1)
    t["delta_mean_C"] = (mean.max(axis=1) - mean.min(axis=1)).round(2)
    idx = long.loc[long.groupby("unit").dts.idxmax()].set_index("unit")
    t["hottest_sensor"] = idx.core + "S" + idx.sensor.astype(str)
    t["over_120C"] = t.max_dts_C > HOT_C
    t["in_subset"] = t.index.isin(SUBSET)
    return t.reset_index()


def matrix(long: pd.DataFrame, unit: str, sensors: list[int]) -> list[list[float | None]]:
    d = long[long.unit == unit].pivot(index="core", columns="sensor", values="dts").reindex(index=CORES, columns=sensors)
    return [[None if np.isnan(v) else float(v) for v in row] for row in d.to_numpy()]


def heat(z, sensors, title=None, **kw):
    return go.Heatmap(z=z, x=[f"S{s}" for s in sensors], y=CORES, zmin=85, zmax=125, colorscale="Turbo",
                      hoverongaps=False, hovertemplate="%{y}%{x}: %{z:.1f} °C<extra></extra>", **kw)


def main() -> None:
    long = load()
    sensors = sorted(long.sensor.unique())
    t = unit_table(long)
    thr = float(t.delta_peak_C.quantile(0.90))
    t["large_delta"] = t.delta_peak_C >= thr
    sub = t[t.in_subset]
    missing = sorted(set(SUBSET) - set(t.unit))
    # selection: subset units with the largest core-to-core peak delta
    sel = sub.sort_values(["delta_peak_C", "max_dts_C"], ascending=False).head(N_SELECT).copy()
    sel["selected"] = True
    t["selected"] = t.unit.isin(sel.unit)
    t.sort_values("delta_peak_C", ascending=False).to_csv(HERE / "atom_dts_core_delta_all_units.csv", index=False)
    sel.to_csv(HERE / "atom_dts_core_delta_selected_units.csv", index=False)
    long.to_csv(HERE / "atom_dts_sensor_values.csv", index=False)

    # ---- figures
    colors = ["#1261a0", "#008f85", "#bc6c25", "#7952b3"]
    lots = sorted(t.lot.unique())
    sc = go.Figure()
    for i, lot in enumerate(lots):
        for grp, sym, size, lab in ((~t.in_subset, "circle", 6, "other"), (t.in_subset, "diamond", 9, "subset")):
            d = t[(t.lot == lot) & grp]
            if d.empty:
                continue
            sc.add_trace(go.Scatter(x=d.max_dts_C, y=d.delta_peak_C, mode="markers", name=f"{lot} - {lab}",
                marker=dict(color=colors[i % 4], symbol=sym, size=size, opacity=0.8 if lab == "subset" else 0.4,
                            line=dict(color="#111", width=1 if lab == "subset" else 0)),
                customdata=np.column_stack([d.unit, d.hottest_core, d.coolest_core, d.hottest_sensor]),
                hovertemplate="%{customdata[0]}<br>max %{x:.1f} °C (%{customdata[3]})<br>delta %{y:.1f} °C<br>"
                              "hot %{customdata[1]} / cool %{customdata[2]}<extra></extra>"))
    sc.add_trace(go.Scatter(x=sel.max_dts_C, y=sel.delta_peak_C, mode="markers+text", text=sel.unit, textposition="top center",
        textfont=dict(size=9), name="selected", marker=dict(symbol="star", size=15, color="#ef1263", line=dict(color="#111", width=1)),
        hoverinfo="skip"))
    sc.add_vline(x=HOT_C, line=dict(color="red", dash="dash"), annotation_text=f"{HOT_C:.0f} °C")
    sc.add_hline(y=thr, line=dict(color="gray", dash="dot"), annotation_text=f"P90 delta {thr:.1f} °C")
    sc.update_layout(template="plotly_white", height=620, width=1500,
                     xaxis_title="Hottest Atom DTS sensor of unit (°C)", yaxis_title="Core-to-core delta of per-core peak DTS (°C)",
                     title="Core-to-core delta vs hottest sensor, all units")

    box = go.Figure()
    for c, col in zip(CORES, colors):
        box.add_trace(go.Box(y=t[f"peak_{c}"], x=t.lot, name=c, marker_color=col, boxpoints="outliers"))
    box.add_hline(y=HOT_C, line=dict(color="red", dash="dash"))
    box.update_layout(template="plotly_white", boxmode="group", height=480, width=1500,
                      yaxis_title="Per-core peak DTS (°C)", title="Per-core peak DTS by lot")

    sel_ids = list(sel.unit)
    fig = make_subplots(rows=int(np.ceil(len(sel_ids) / 2)), cols=2, vertical_spacing=0.06,
                        subplot_titles=[f"{u} | lot {sel.set_index('unit').lot[u]} | delta {sel.set_index('unit').delta_peak_C[u]:.1f} °C | "
                                        f"max {sel.set_index('unit').max_dts_C[u]:.1f} °C" for u in sel_ids])
    for i, u in enumerate(sel_ids):
        fig.add_trace(go.Heatmap(z=matrix(long, u, sensors), x=[f"S{s}" for s in sensors], y=CORES, zmin=85, zmax=125,
            colorscale="Turbo", hoverongaps=False, showscale=(i == 0), colorbar=dict(title="°C", len=0.3),
            hovertemplate=f"{u}<br>%{{y}}%{{x}}: %{{z:.1f}} °C<extra></extra>"), row=i // 2 + 1, col=i % 2 + 1)
        fig.update_yaxes(autorange="reversed", row=i // 2 + 1, col=i % 2 + 1)
        fig.update_xaxes(tickfont=dict(size=8), row=i // 2 + 1, col=i % 2 + 1)
    fig.update_layout(template="plotly_white", height=330 * int(np.ceil(len(sel_ids) / 2)) + 60, width=1500,
                      title="Atom DTS map (core x sensor) - selected units, colour range 85-125 °C")

    # ---- html
    all_maps = {u: matrix(long, u, sensors) for u in t.unit}
    cols = ["unit", "lot", "in_subset", "selected", "over_120C", "large_delta", "max_dts_C", "hottest_core", "hottest_sensor",
            "coolest_core", "delta_peak_C", "delta_mean_C"] + [f"peak_{c}" for c in CORES] + [f"mean_{c}" for c in CORES]
    tdat = t.sort_values("delta_peak_C", ascending=False)[cols]
    tdat = tdat.assign(**{c: tdat[c].map({True: "Y", False: ""}) for c in ["in_subset", "selected", "over_120C", "large_delta"]})
    rows_html = "".join("<tr data-u='%s' class='%s'>%s</tr>" % (
        r.unit, ("hot " if r.over_120C else "") + ("sel" if r.selected else ""),
        "".join(f"<td>{html.escape(f'{v:.2f}'.rstrip('0').rstrip('.') if isinstance(v, float) else str(v))}</td>" for v in r))
        for r in tdat.itertuples(index=False))
    head = "".join(f"<th>{c}</th>" for c in cols)
    hot_units = t[t.over_120C].sort_values("max_dts_C", ascending=False)
    n_sub_hot = int((t.in_subset & t.over_120C).sum())
    sel_tab = sel[["unit", "lot", "max_dts_C", "hottest_core", "hottest_sensor", "coolest_core", "delta_peak_C", "delta_mean_C"]
                  + [f"peak_{c}" for c in CORES] + ["over_120C"]].to_html(index=False, classes="t", float_format=lambda x: f"{x:.1f}")
    hot_tab = hot_units[["unit", "lot", "in_subset", "max_dts_C", "hottest_sensor", "delta_peak_C"]].to_html(
        index=False, classes="t", float_format=lambda x: f"{x:.1f}")
    lot_tab = t.groupby("lot").agg(units=("unit", "count"), over_120C=("over_120C", "sum"), large_delta=("large_delta", "sum"),
                                   median_delta_C=("delta_peak_C", "median"), max_delta_C=("delta_peak_C", "max"),
                                   max_dts_C=("max_dts_C", "max")).reset_index().to_html(index=False, classes="t", float_format=lambda x: f"{x:.1f}")
    parts = [
        "<style>body{font-family:Segoe UI,Arial;margin:24px;color:#19283b}table.t,table#all{border-collapse:collapse;font-size:12px}"
        "th,td{border:1px solid #d5deea;padding:3px 7px;text-align:right}th{background:#e8f0fa;cursor:pointer;position:sticky;top:0}"
        "tr.hot td{background:#ffe5e0}tr.sel td{font-weight:700}tr.sel.hot td{background:#ffc9bf}tr:hover td{outline:1px solid #1261a0}"
        ".box{max-height:560px;overflow:auto;display:inline-block}label{margin-right:14px}</style>",
        "<h1>NVLAX Atom DTS per core - F7 4600 OCC AtSpeed</h1>",
        f"<p>Source: {html.escape(str(SRC))}<br>Test: IPC::SCN_ATOM_CX816::ATSPEED_ATOM_VMIN_K_F5XATLO_X_AT_F7_4600_OCC_DTS. "
        f"{t.unit.nunique()} units, {len(lots)} lots, Atom cores A0-A3, {len(sensors)} sensor positions per core (S{sensors[0]}-S{sensors[-1]}, "
        f"gaps where the test returned no sensor). AON and CCF sensors are not used.</p>",
        f"<p><b>Definitions.</b> Per-core peak = hottest sensor of that core. <b>Core-to-core delta</b> = highest minus lowest per-core peak "
        f"within a unit; 'large' = P90 of all units ({thr:.1f} °C or more). Overheating = any Atom sensor &gt; {HOT_C:.0f} °C. "
        f"Mean-based delta is also listed.</p>",
        f"<p><b>Subset:</b> {len(SUBSET)} requested units, {sub.unit.nunique()} found in the workbook"
        + (f" (not found: {', '.join(missing)})" if missing else "") + f". Subset units above {HOT_C:.0f} °C: {n_sub_hot}. "
        f"All-unit count above {HOT_C:.0f} °C: {len(hot_units)}. {N_SELECT} selected = largest core-to-core delta within the subset.</p>",
        "<h2>By lot</h2>", lot_tab,
        f"<h2>Selected {N_SELECT} units from the subset</h2>", sel_tab, fig.to_html(full_html=False, include_plotlyjs=True),
        f"<h2>Units with a sensor above {HOT_C:.0f} °C (entire data set)</h2>", hot_tab,
        "<h2>All units</h2>", sc.to_html(full_html=False, include_plotlyjs=False),
        box.to_html(full_html=False, include_plotlyjs=False),
        "<h2>Unit map viewer</h2><p>Click a row in the table below, or pick a unit:</p>"
        "<select id='pick'></select> <span id='info'></span><div id='viewer' style='width:1500px;height:300px'></div>",
        "<h2>Unit table</h2><p><label><input type='checkbox' id='fS'> subset only</label><label><input type='checkbox' id='fH'> &gt; 120 °C only</label>"
        "<label><input type='checkbox' id='fL'> large delta only</label>Click header to sort; click row to map. Red = &gt;120 °C, bold = selected.</p>",
        f"<div class='box'><table id='all'><thead><tr>{head}</tr></thead><tbody>{rows_html}</tbody></table></div>",
        "<script>const MAPS=" + json.dumps(all_maps) + ";const SENS=" + json.dumps([f"S{s}" for s in sensors]) +
        ";const CORES=" + json.dumps(CORES) + ";" + """
const pick=document.getElementById('pick'),tb=document.querySelector('#all tbody');
for(const u of Object.keys(MAPS)){const o=document.createElement('option');o.value=o.textContent=u;pick.appendChild(o);}
function show(u){pick.value=u;Plotly.react('viewer',[{type:'heatmap',z:MAPS[u],x:SENS,y:CORES,zmin:85,zmax:125,colorscale:'Turbo',hoverongaps:false,
 hovertemplate:u+'<br>%{y}%{x}: %{z:.1f} °C<extra></extra>',colorbar:{title:'°C'}}],
 {template:'plotly_white',title:u,yaxis:{autorange:'reversed'},margin:{t:40,b:30},width:1500,height:300});}
pick.onchange=()=>show(pick.value);
tb.onclick=e=>{const r=e.target.closest('tr');if(r)show(r.dataset.u);};
const hdr=[...document.querySelectorAll('#all th')];
hdr.forEach((h,i)=>h.onclick=()=>{const asc=h.dataset.a!=='1';hdr.forEach(x=>x.dataset.a='0');h.dataset.a=asc?'1':'0';
 const rows=[...tb.rows].sort((a,b)=>{const x=a.cells[i].textContent,y=b.cells[i].textContent,nx=parseFloat(x),ny=parseFloat(y);
 const c=(!isNaN(nx)&&!isNaN(ny)&&x!==''&&y!=='')?nx-ny:x.localeCompare(y);return asc?c:-c;});rows.forEach(r=>tb.appendChild(r));});
function filt(){const f=['fS','fH','fL'].map(i=>document.getElementById(i).checked),idx=[2,4,5];
 [...tb.rows].forEach(r=>{r.style.display=f.some((on,k)=>on&&r.cells[idx[k]].textContent!=='Y')?'none':'';});}
['fS','fH','fL'].forEach(i=>document.getElementById(i).onchange=filt);
show(""" + json.dumps(str(sel_ids[0])) + ");</script>",
    ]
    out = HERE / "atom_dts_core_delta_report.html"
    out.write_text("<!doctype html><html><head><meta charset='utf-8'><title>Atom DTS core delta</title></head><body>"
                   + "".join(parts) + "</body></html>", encoding="utf-8")
    print("units", t.unit.nunique(), "lots", lots, "P90 delta", round(thr, 2), "missing subset", missing)
    print("over 120:", hot_units[["unit", "lot", "in_subset", "max_dts_C", "delta_peak_C"]].to_string(index=False))
    print(sel[["unit", "lot", "max_dts_C", "hottest_core", "coolest_core", "delta_peak_C", "delta_mean_C"]].to_string(index=False))
    print(out, out.stat().st_size)


if __name__ == "__main__":
    main()
