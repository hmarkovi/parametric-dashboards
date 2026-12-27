"""Atom DTS per core/sensor across ALL Atom DTS test instances (CLASSHOT 6248) for the requested unit list.

Input : subset_atom_dts_raw.csv  (AQUA pull, config subset_atom_dts_config.txt)
Output: atom_dts_all_tests_report.html + CSVs
Session = (unit, LOTFROMFS); a unit tested in several lots keeps every session as its own record.
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

HERE = Path(__file__).resolve().parent
RAW = HERE / "subset_atom_dts_raw.csv"
UNITS = [x.strip() for x in (HERE / "subset_units.txt").read_text().split() if x.strip()]
CORES = ["A0", "A1", "A2", "A3"]
SENSOR = re.compile(r"^(A[0-3])S(\d+)$")
HOT_C = 120.0
LARGE_DELTA_C = 20.0  # large core-to-core delta for the final selection
FOCUS = "ATSPEED_ATOM_VMIN_K_F5XATLO_X_AT_F7_4600_OCC_DTS"  # test instance of the original workbook


def short(t: str) -> str:
    return t.split("::")[-1]


def load() -> pd.DataFrame:
    d = pd.read_csv(RAW, dtype=str, keep_default_na=False, low_memory=False)
    d = d[d.TEST_RESULT.str.contains(r"(?:^|\|)A[0-3]S\d+:")]
    d = d.drop_duplicates(["VISUAL_ID", "TEST_NAME", "LOTFROMFS", "TEST_RESULT"])
    rec = []
    for r in d.itertuples(index=False):
        for tok in r.TEST_RESULT.split("|"):
            name, _, val = tok.partition(":")
            m = SENSOR.fullmatch(name.strip())
            if m:
                try:
                    rec.append((r.VISUAL_ID, r.LOTFROMFS, short(r.TEST_NAME), m.group(1), int(m.group(2)), float(val)))
                except ValueError:
                    pass
    return pd.DataFrame(rec, columns=["unit", "lot", "test", "core", "sensor", "dts"])


def main() -> None:
    long = load()
    long = long[(long.dts > 0) & (long.dts < 200)]
    long.to_csv(HERE / "atom_dts_all_tests_sensor_values.csv.gz", index=False)
    keys = ["unit", "lot", "test"]
    peak = long.groupby(keys + ["core"]).dts.max().unstack("core")[CORES]
    st = peak.copy()
    st["max_dts_C"] = peak.max(axis=1)
    st["min_core_peak_C"] = peak.min(axis=1)
    st["delta_peak_C"] = st.max_dts_C - st.min_core_peak_C
    st["hottest_core"] = peak.idxmax(axis=1)
    st["coolest_core"] = peak.idxmin(axis=1)
    hs = long.loc[long.groupby(keys).dts.idxmax()].set_index(keys)
    st["hottest_sensor"] = hs.core + "S" + hs.sensor.astype(str)
    st = st.reset_index()
    st.to_csv(HERE / "atom_dts_all_tests_unit_test_summary.csv", index=False)

    # per-unit-session: worst (hottest) test instance, and its delta
    worst = st.loc[st.groupby(["unit", "lot"]).max_dts_C.idxmax()].set_index(["unit", "lot"])
    maxdelta = st.loc[st.groupby(["unit", "lot"]).delta_peak_C.idxmax()].set_index(["unit", "lot"])
    u = pd.DataFrame({
        "n_tests": st.groupby(["unit", "lot"]).size(),
        "max_dts_C": worst.max_dts_C, "hot_test": worst.test, "hottest_core": worst.hottest_core,
        "hottest_sensor": worst.hottest_sensor, "delta_at_hot_test_C": worst.delta_peak_C,
        "max_delta_C": maxdelta.delta_peak_C, "max_delta_test": maxdelta.test,
        "n_tests_over_120": st.assign(h=st.max_dts_C > HOT_C).groupby(["unit", "lot"]).h.sum(),
    })
    f = st[st.test == FOCUS].set_index(["unit", "lot"])
    u["focus_max_C"] = f.max_dts_C
    u["focus_delta_C"] = f.delta_peak_C
    u = u.reset_index()
    u["over_120C"] = u.max_dts_C > HOT_C
    u["large_delta"] = u.delta_at_hot_test_C >= LARGE_DELTA_C
    sel = u[u.over_120C].sort_values("delta_at_hot_test_C", ascending=False)
    sel = sel[sel.large_delta].copy()
    u["selected"] = u.set_index(["unit", "lot"]).index.isin(sel.set_index(["unit", "lot"]).index)
    u = u.sort_values(["max_dts_C"], ascending=False)
    u.to_csv(HERE / "atom_dts_all_tests_unit_summary.csv", index=False)
    missing = sorted(set(UNITS) - set(u.unit))

    # per-test table
    tt = st.groupby("test").agg(units=("unit", "nunique"), over_120C=("max_dts_C", lambda s: int((s > HOT_C).sum())),
                                max_dts_C=("max_dts_C", "max"), median_max_C=("max_dts_C", "median"),
                                median_delta_C=("delta_peak_C", "median"), max_delta_C=("delta_peak_C", "max")
                                ).reset_index().sort_values(["over_120C", "max_dts_C"], ascending=False)
    tt.to_csv(HERE / "atom_dts_all_tests_by_test.csv", index=False)

    sensors = sorted(long.sensor.unique())
    sidx = {s: i for i, s in enumerate(sensors)}
    # embedded maps: key "unit|lot" -> {test: [[A0 row],...]}
    maps: dict[str, dict[str, list]] = {}
    piv = long.groupby(keys + ["core", "sensor"]).dts.max()
    for (unit, lot, test), g in piv.groupby(level=[0, 1, 2]):
        m = np.full((4, len(sensors)), np.nan)
        for (_, _, _, core, s), v in g.items():
            m[CORES.index(core), sidx[s]] = v
        maps.setdefault(f"{unit}|{lot}", {})[test] = [[None if np.isnan(x) else round(float(x), 1) for x in row] for row in m]

    # ---- plots
    sc = go.Figure()
    for lab, mask, sym, size in (("not >120 °C", ~u.over_120C, "circle", 6), (">120 °C", u.over_120C, "diamond", 11)):
        d = u[mask]
        sc.add_trace(go.Scatter(x=d.max_dts_C, y=d.delta_at_hot_test_C, mode="markers", name=lab,
            marker=dict(symbol=sym, size=size, color="#d62728" if sym == "diamond" else "#1261a0",
                        opacity=0.9 if sym == "diamond" else 0.5, line=dict(color="#111", width=1 if sym == "diamond" else 0)),
            customdata=np.column_stack([d.unit, d.lot, d.hot_test, d.hottest_sensor, d.n_tests]),
            hovertemplate="%{customdata[0]} (%{customdata[1]})<br>max %{x:.1f} °C at %{customdata[3]}<br>"
                          "core delta %{y:.1f} °C<br>%{customdata[2]}<extra></extra>"))
    sc.add_vline(x=HOT_C, line=dict(color="red", dash="dash"), annotation_text=f"{HOT_C:.0f} °C")
    sc.add_hline(y=LARGE_DELTA_C, line=dict(color="gray", dash="dot"), annotation_text=f"{LARGE_DELTA_C:.0f} °C delta")
    sc.update_layout(template="plotly_white", height=600, width=1500, xaxis_title="Hottest Atom sensor over all test instances (°C)",
                     yaxis_title="Core-to-core delta (per-core peaks) in that same test instance (°C)",
                     title="Each unit: hottest test instance - temperature vs core-to-core delta")

    n = len(sel)
    if n:
        fig = make_subplots(rows=int(np.ceil(n / 2)), cols=2, vertical_spacing=0.07,
                            subplot_titles=[f"{r.unit} ({r.lot}) {r.max_dts_C:.1f} °C, delta {r.delta_at_hot_test_C:.1f} °C<br>"
                                            f"<sup>{r.hot_test[:70]}</sup>" for r in sel.itertuples()])
        for i, r in enumerate(sel.itertuples()):
            fig.add_trace(go.Heatmap(z=maps[f"{r.unit}|{r.lot}"][r.hot_test], x=[f"S{s}" for s in sensors], y=CORES,
                zmin=70, zmax=130, colorscale="Turbo", hoverongaps=False, showscale=(i == 0), colorbar=dict(title="°C", len=0.25),
                hovertemplate=f"{r.unit}<br>%{{y}}%{{x}}: %{{z:.1f}} °C<extra></extra>"), row=i // 2 + 1, col=i % 2 + 1)
            fig.update_yaxes(autorange="reversed", row=i // 2 + 1, col=i % 2 + 1)
            fig.update_xaxes(tickfont=dict(size=8), row=i // 2 + 1, col=i % 2 + 1)
        fig.update_layout(template="plotly_white", height=360 * int(np.ceil(n / 2)) + 60, width=1500,
                          title="Atom DTS maps (core x sensor) of the selected units - hottest test instance, 70-130 °C")

    # ---- html
    ucols = ["unit", "lot", "selected", "over_120C", "max_dts_C", "hottest_core", "hottest_sensor", "delta_at_hot_test_C",
             "max_delta_C", "n_tests_over_120", "n_tests", "focus_max_C", "focus_delta_C", "hot_test", "max_delta_test"]
    ud = u[ucols].copy()
    for c in ["selected", "over_120C"]:
        ud[c] = ud[c].map({True: "Y", False: ""})

    def cell(v):
        if isinstance(v, (float, np.floating)):
            return "" if np.isnan(v) else f"{v:.1f}"
        return html.escape(str(v))

    rows_html = "".join("<tr data-k='%s|%s' class='%s'>%s</tr>" % (r.unit, r.lot, ("hot " if r.over_120C == "Y" else "") + ("sel" if r.selected == "Y" else ""),
                        "".join(f"<td>{cell(v)}</td>" for v in r)) for r in ud.itertuples(index=False))
    head = "".join(f"<th>{c}</th>" for c in ucols)
    sel_tab = sel[["unit", "lot", "max_dts_C", "hottest_core", "hottest_sensor", "delta_at_hot_test_C", "max_delta_C", "n_tests_over_120", "hot_test"]
                  ].to_html(index=False, classes="t", float_format=lambda x: f"{x:.1f}")
    hot_tab = u[u.over_120C].sort_values("max_dts_C", ascending=False)[
        ["unit", "lot", "max_dts_C", "hottest_core", "hottest_sensor", "delta_at_hot_test_C", "n_tests_over_120", "hot_test"]
    ].to_html(index=False, classes="t", float_format=lambda x: f"{x:.1f}")
    test_tab = tt.to_html(index=False, classes="t", float_format=lambda x: f"{x:.1f}")
    parts = [
        "<style>body{font-family:Segoe UI,Arial;margin:24px;color:#19283b}table.t,table#all{border-collapse:collapse;font-size:12px}"
        "th,td{border:1px solid #d5deea;padding:3px 7px;text-align:right}td:last-child,td:nth-child(14),td:nth-child(15){text-align:left}"
        "th{background:#e8f0fa;cursor:pointer;position:sticky;top:0}tr.hot td{background:#ffe5e0}tr.sel td{font-weight:700}"
        "tr.sel.hot td{background:#ffc9bf}tr:hover td{outline:1px solid #1261a0}.box{max-height:560px;overflow:auto}label{margin-right:14px}</style>",
        "<h1>NVLAX Atom DTS per core - all Atom DTS test instances, requested unit list</h1>",
        f"<p>Source: AQUA CLASSHOT 6248, GER, latest records, test names matching *ATOM*DTS* (config subset_atom_dts_config.txt). "
        f"{len(UNITS)} units requested; {u.unit.nunique()} have Atom core (A0-A3) sensor strings in {st.test.nunique()} test instances "
        f"(IPC Atom CX816/CXX tests). {len(missing)} units have none: {html.escape(', '.join(missing))}. "
        f"IPH SAAT/LP-Atom strings use other sensor names and are not Atom cores A0-A3; AON/CCF sensors are not used.</p>",
        f"<p><b>Definitions.</b> Per-core peak = hottest sensor of that core in a test instance. <b>Core-to-core delta</b> = highest minus lowest "
        f"per-core peak of the same test instance. A unit's 'hottest test' is the test instance with its highest sensor; "
        f"<i>delta_at_hot_test_C</i> is the delta in that same instance. Overheating = any Atom sensor &gt; {HOT_C:.0f} °C. "
        f"Selected = overheating and delta &ge; {LARGE_DELTA_C:.0f} °C. A unit tested in several lots has one row per lot (session = lot).</p>",
        f"<p><b>Result:</b> {int(u.over_120C.sum())} unit sessions above {HOT_C:.0f} °C ({u[u.over_120C].unit.nunique()} units); "
        f"{len(sel)} also have delta &ge; {LARGE_DELTA_C:.0f} °C.</p>",
        f"<h2>Selected units (&gt;{HOT_C:.0f} °C and large core-to-core delta)</h2>", sel_tab,
        fig.to_html(full_html=False, include_plotlyjs=True) if n else "<p>none</p>",
        f"<h2>All unit sessions above {HOT_C:.0f} °C</h2>", hot_tab,
        "<h2>By test instance</h2>", test_tab,
        "<h2>All units</h2>", sc.to_html(full_html=False, include_plotlyjs=(not n)),
        "<h2>Unit / test map viewer</h2><p>Click a row in the unit table, or pick unit and test (tests sorted by hottest sensor).</p>"
        "Unit: <select id='pu'></select> Test: <select id='pt'></select> <span id='info'></span><div id='viewer' style='width:1500px;height:300px'></div>",
        "<h2>Unit table</h2><p><label><input type='checkbox' id='fH'> &gt; 120 °C only</label><label><input type='checkbox' id='fS'> selected only</label>"
        "Click header to sort; click row to map. Red = &gt;120 °C, bold = selected.</p>",
        f"<div class='box'><table id='all'><thead><tr>{head}</tr></thead><tbody>{rows_html}</tbody></table></div>",
        "<script>const MAPS=" + json.dumps(maps, separators=(",", ":")) + ";const SENS=" + json.dumps([f"S{s}" for s in sensors]) +
        ";const CORES=" + json.dumps(CORES) + ";const HOT=" + json.dumps({f"{r.unit}|{r.lot}": r.hot_test for r in u.itertuples()}) + ";" + """
const pu=document.getElementById('pu'),pt=document.getElementById('pt'),tb=document.querySelector('#all tbody');
const mx=m=>Math.max(...m.flat().filter(x=>x!==null));
for(const k of Object.keys(MAPS)){const o=document.createElement('option');o.value=k;o.textContent=k.replace('|',' | ');pu.appendChild(o);}
function fillTests(k,t){pt.innerHTML='';const ts=Object.keys(MAPS[k]).sort((a,b)=>mx(MAPS[k][b])-mx(MAPS[k][a]));
 for(const x of ts){const o=document.createElement('option');o.value=x;o.textContent=x+'  ['+mx(MAPS[k][x]).toFixed(1)+' °C]';pt.appendChild(o);}
 pt.value=(t&&MAPS[k][t])?t:ts[0];}
function draw(){const k=pu.value,t=pt.value,z=MAPS[k][t];
 Plotly.react('viewer',[{type:'heatmap',z:z,x:SENS,y:CORES,zmin:70,zmax:130,colorscale:'Turbo',hoverongaps:false,
 hovertemplate:k+'<br>%{y}%{x}: %{z:.1f} °C<extra></extra>',colorbar:{title:'°C'}}],
 {template:'plotly_white',title:k+' - '+t,yaxis:{autorange:'reversed'},margin:{t:40,b:30},width:1500,height:300});}
function show(k){pu.value=k;fillTests(k,HOT[k]);draw();}
pu.onchange=()=>show(pu.value);pt.onchange=draw;
tb.onclick=e=>{const r=e.target.closest('tr');if(r)show(r.dataset.k);};
const hdr=[...document.querySelectorAll('#all th')];
hdr.forEach((h,i)=>h.onclick=()=>{const asc=h.dataset.a!=='1';hdr.forEach(x=>x.dataset.a='0');h.dataset.a=asc?'1':'0';
 const rows=[...tb.rows].sort((a,b)=>{const x=a.cells[i].textContent,y=b.cells[i].textContent,nx=parseFloat(x),ny=parseFloat(y);
 const c=(!isNaN(nx)&&!isNaN(ny)&&x!==''&&y!=='')?nx-ny:x.localeCompare(y);return asc?c:-c;});rows.forEach(r=>tb.appendChild(r));});
function filt(){const f=['fH','fS'].map(i=>document.getElementById(i).checked),idx=[3,2];
 [...tb.rows].forEach(r=>{r.style.display=f.some((on,k)=>on&&r.cells[idx[k]].textContent!=='Y')?'none':'';});}
['fH','fS'].forEach(i=>document.getElementById(i).onchange=filt);
show(""" + json.dumps(f"{sel.iloc[0].unit}|{sel.iloc[0].lot}" if n else list(maps)[0]) + ");</script>",
    ]
    out = HERE / "atom_dts_all_tests_report.html"
    out.write_text("<!doctype html><html><head><meta charset='utf-8'><title>Atom DTS all tests</title></head><body>" + "".join(parts) + "</body></html>",
                   encoding="utf-8")
    print("sessions", len(u), "units", u.unit.nunique(), "tests", st.test.nunique(), "missing", len(missing))
    print("over120 sessions", int(u.over_120C.sum()), "selected", len(sel))
    print(sel[["unit", "lot", "max_dts_C", "hottest_sensor", "delta_at_hot_test_C", "max_delta_C", "n_tests_over_120", "hot_test"]].to_string(index=False))
    print(tt.head(6).to_string(index=False))
    print(out, out.stat().st_size)


if __name__ == "__main__":
    main()
