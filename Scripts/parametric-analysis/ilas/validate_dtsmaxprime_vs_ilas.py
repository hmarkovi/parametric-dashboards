#!/usr/bin/env python
"""Compare the lot-level ..._DTSMAXTEMPPRIME printout (PrimeDtsMaxTestMethod) to ILAS MaxDTS_C per unit/domain/corner.

Printout value format (one string per unit):
  GROUP:CORNER|FLOW|FREQ^v1V v2V%CORNER|FLOW|FREQ^v%..._GROUP2:...%_
  CR / CRSA / CRX carry two values per corner (index = core 0,1); every other group carries one value. -64 = no data.
ILAS side: MaxDTS_C regenerated with ilas_py (setter's own _DTS, global sensor max), via validate_trace_max_dts.
Info column MaxDTS_AnyInstance = hottest _DTS across *all* Vmin instances at the same domain/corner/freq/core.
"""
from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import validate_trace_max_dts as V  # noqa: E402

ip = V.ip
TOL = 0.01
SINGLE = {"CLR": "CLRRING", "CLRS": "CLRSRING", "ATOM": "ATOMLP", "GT": "GTRENDER", "SAME": "SAMEMEDIA",
          "SAQ": "SAQSA", "SAN": "SANSA", "SACD": "SACDSA", "NPU": "NPUSA"}
MULTI = {"CR": "CR", "CRSA": "CRSA", "CRX": "CRX"}
NODATA = -64.0


def parse_printout(vid: str, s: str) -> list[dict]:
    out = []
    for grp in str(s).split("%_"):
        if ":" not in grp:
            continue
        name, rest = grp.split(":", 1)
        for ent in rest.split("%"):
            if "^" not in ent:
                continue
            key, vals = ent.split("^", 1)
            corner, flow, freq = key.split("|")
            vs = [float(x) for x in vals.split("V") if x != ""]
            for i, val in enumerate(vs):
                if name in MULTI:
                    dom, core = f"{MULTI[name]}{i}", i
                else:
                    dom, core = SINGLE.get(name, name), 0
                out.append(dict(VisualID=vid, Group=name, Domain=dom, Corner=corner, Flow=flow,
                                FreqGHz=round(float(freq), 3), Core=core, Printout_MaxDTS=val))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", nargs="+", required=True)
    ap.add_argument("--printout", required=True, help="get_test_results CSV containing the DTSMAXTEMPPRIME rows")
    ap.add_argument("--lot", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--scalar-dts", action="store_true",
                    help="treat a plain-number _DTS value as the max DTS (ilas_py.max_dts only reads SENSOR:temp strings)")
    ap.add_argument("--colon-vmin", action="store_true",
                    help="accept Vmin strings of the form 'a_b:a_b|...' (ilas_py.parse_vmin drops them)")
    ap.add_argument("--traces", help="get_unit_traces CSV; its Sequence replaces the row order as execution order")
    a = ap.parse_args()
    if a.colon_vmin:
        _pv = ip.parse_vmin

        def _parse_vmin(raw):
            raw = raw.strip()
            head, *rest = raw.split("|")
            if ":" in head:
                raw = "|".join([head.split(":")[0]] + rest)
            return _pv(raw)
        ip.parse_vmin = _parse_vmin
    if a.scalar_dts:
        _orig = ip.max_dts

        def _max_dts(raw):
            r = _orig(raw)
            if r is None:
                try:
                    return float(str(raw).strip())
                except ValueError:
                    return None
            return r
        ip.max_dts = _max_dts
        V.ip.max_dts = _max_dts
    outdir = Path(a.out)
    outdir.mkdir(parents=True, exist_ok=True)

    pr = pd.read_csv(a.printout, dtype=str, keep_default_na=False)
    pr = pr[pr.TestName.str.endswith("DTSMAXTEMPPRIME") & ~pr.TestName.str.lower().str.startswith("testtime_")
            & (pr.ResultType == "String")]
    prt = pd.DataFrame([r for v, s in zip(pr.VisualId, pr.Value) for r in parse_printout(v, s)])

    raw = V.load_raw(a.raw)
    if a.traces:
        tr = pd.read_csv(a.traces, dtype=str)
        first = tr.assign(Sequence=tr.Sequence.astype(int)).groupby(["Unit", "Test Instance"]).Sequence.min().to_dict()
        seq = [first.get((u, t)) for u, t in zip(raw.VisualId, raw.TestName)]
        raw["_row"] = [s if s is not None else 10_000_000 + i for s, i in zip(seq, raw["_row"])]
    rec, _ = V.build(raw)
    table = V.analyse(rec)
    s = ip.build_summary(rec)
    ilas = s.rename(columns={c: f"ILAS_{c}" for c in s.columns if c not in ("VisualID", "LotFromFs")})
    v = V.validate(table, ilas)
    v["FreqGHz"] = v.FreqGHz.astype(float).round(3)
    v["Flow"] = v.Flow.astype(str)
    v["Core"] = v.Core.astype(int)
    keep = ["VisualID", "Domain", "Corner", "Flow", "FreqGHz", "Core", "Setter", "ILAS_Column", "ILAS_MaxDTS_C",
            "ILAS_ColumnPresent", "MaxDTS_AnyInstance"]
    v = v[keep]
    prt["Flow"] = prt.Flow.astype(str)
    prt["Core"] = prt.Core.astype(int)
    keys = ["VisualID", "Domain", "Corner", "Flow", "FreqGHz", "Core"]
    m = prt.merge(v, on=keys, how="outer", indicator=True)
    # restrict the ILAS-only side to units that have a printout
    m = m[m.VisualID.isin(set(prt.VisualID))]

    def verdict(r):
        if r["_merge"] == "right_only":
            return "ILAS_ONLY"  # ILAS has a Vmin record that the printout does not list
        has_ilas = pd.notna(r.ILAS_MaxDTS_C)
        if r.Printout_MaxDTS == NODATA:
            return "NODATA_BOTH" if not has_ilas and pd.isna(r.Setter) else ("NODATA_PRINT_ILAS_HAS" if has_ilas else "NODATA_PRINT_NO_DTS")
        if pd.isna(r.Setter):
            return "NO_ILAS_RECORD"
        if not has_ilas:
            return "ILAS_NO_DTS"
        return "MATCH" if abs(r.ILAS_MaxDTS_C - r.Printout_MaxDTS) <= TOL else "MISMATCH"

    m["Verdict"] = m.apply(verdict, axis=1)
    # CR/CRSA/CRX print two values whose order is not always core0,core1: accept a swapped pair
    ilas_val = {(r.VisualID, r.Domain, r.Corner, r.Flow, r.FreqGHz, r.Core): r.ILAS_MaxDTS_C for r in v.itertuples()}
    prt_val = {(r.VisualID, r.Domain, r.Corner, r.Flow, r.FreqGHz, r.Core): r.Printout_MaxDTS for r in prt.itertuples()}

    def swapped(r):
        if r.Verdict != "MISMATCH" or r.Group not in MULTI:
            return r.Verdict
        o = r.Core ^ 1
        od = f"{MULTI[r.Group]}{o}"
        ik = (r.VisualID, od, r.Corner, r.Flow, r.FreqGHz, o)
        pk = (r.VisualID, od, r.Corner, r.Flow, r.FreqGHz, o)
        iv, pv = ilas_val.get(ik), prt_val.get(pk)
        if iv is not None and pv is not None and pd.notna(iv) and abs(iv - r.Printout_MaxDTS) <= TOL \
                and abs(r.ILAS_MaxDTS_C - pv) <= TOL:
            return "MATCH_SWAPPED_CORES"
        return r.Verdict
    m["Verdict"] = m.apply(swapped, axis=1)
    m["Diff_ILAS_minus_Printout"] = m.ILAS_MaxDTS_C - m.Printout_MaxDTS
    m["AnyInstance_vs_Printout"] = np.where(
        m.MaxDTS_AnyInstance.notna() & (m.Printout_MaxDTS != NODATA),
        np.where((m.MaxDTS_AnyInstance - m.Printout_MaxDTS).abs() <= TOL, "EQ", "NE"), "")
    m = m.drop(columns=["_merge"]).sort_values(["VisualID", "Domain", "Corner", "FreqGHz", "Core"])
    cols = ["VisualID", "Group", "Domain", "Corner", "Flow", "FreqGHz", "Core", "Printout_MaxDTS", "ILAS_MaxDTS_C",
            "Diff_ILAS_minus_Printout", "MaxDTS_AnyInstance", "AnyInstance_vs_Printout", "Setter", "ILAS_Column", "Verdict"]
    m = m[cols]
    sfx = "_scalarfix" if a.scalar_dts else ""
    csv = outdir / f"{a.lot}_dtsmaxprime_vs_ilas{sfx}.csv"
    m.to_csv(csv, index=False)
    m[m.Verdict.isin(["MISMATCH", "NO_ILAS_RECORD", "ILAS_NO_DTS", "ILAS_ONLY", "NODATA_PRINT_ILAS_HAS"])].to_csv(
        outdir / f"{a.lot}_dtsmaxprime_vs_ilas_exceptions{sfx}.csv", index=False)

    counts = m.Verdict.value_counts().to_dict()
    print("units(printout)=", prt.VisualID.nunique(), "rows=", len(m))
    print(counts)
    cmp_ = m[m.Verdict.isin(["MATCH", "MISMATCH"])]
    print("AnyInstance EQ printout:", int((cmp_.AnyInstance_vs_Printout == "EQ").sum()), "of", len(cmp_))
    print(m[m.Verdict == "MISMATCH"].head(20).to_string())

    stats = [(k, int(x)) for k, x in counts.items()] + [("Units", int(prt.VisualID.nunique()))]
    data = json.loads(m.replace({np.nan: None}).to_json(orient="values"))
    page = f"""<!doctype html><html><head><meta charset="utf-8"><title>{html.escape(a.lot)} DTSMAXTEMPPRIME vs ILAS</title>
<style>body{{font:13px Segoe UI,Arial;margin:16px}}table{{border-collapse:collapse}}td,th{{border:1px solid #ccc;padding:2px 6px}}
th{{background:#eee;position:sticky;top:0;cursor:pointer}}.MATCH{{background:#dfd}}.MATCH_SWAPPED_CORES{{background:#eaf7d0}}.MISMATCH{{background:#fcc}}.ILAS_ONLY,.NO_ILAS_RECORD,.ILAS_NO_DTS,.NODATA_PRINT_ILAS_HAS{{background:#ffe9b3}}
.s td{{padding:4px 12px}}input{{margin:8px 4px;padding:4px}}#w{{max-height:75vh;overflow:auto}}</style></head><body>
<h2>Lot {html.escape(a.lot)} - TPI_BASE_PKG::CTRL_X_X_K_FINAL_X_X_X_X_DTSMAXTEMPPRIME vs ILAS MaxDTS_C (per unit / domain / corner)</h2>
<p>Printout values parsed per unit, group, corner|flow|freq (CR/CRSA/CRX: index = core). ILAS = setter's own _DTS, global sensor max (ilas_py). -64 = no data in printout.</p>
<table class="s">{''.join(f'<tr><td>{html.escape(str(k))}</td><td><b>{x}</b></td></tr>' for k, x in stats)}</table>
<input id="q" placeholder="filter"><label><input type="checkbox" id="f"> exceptions only</label>
<div id="w"><table id="t"><thead><tr>{''.join(f'<th>{c}</th>' for c in cols)}</tr></thead><tbody></tbody></table></div>
<script>const D={json.dumps(data)};let sk=-1,sd=1;
function draw(){{const q=document.getElementById('q').value.toLowerCase(),f=document.getElementById('f').checked;
let r=D.filter(x=>(!f||!['MATCH','NODATA_BOTH','MATCH_SWAPPED_CORES'].includes(x[x.length-1]))&&(!q||x.join(' ').toLowerCase().includes(q)));
if(sk>=0)r.sort((a,b)=>(a[sk]>b[sk]?1:a[sk]<b[sk]?-1:0)*sd);
document.querySelector('#t tbody').innerHTML=r.slice(0,6000).map(x=>'<tr class="'+x[x.length-1]+'">'+x.map(y=>'<td>'+(y===null?'':y)+'</td>').join('')+'</tr>').join('');}}
document.querySelectorAll('th').forEach((h,i)=>h.onclick=()=>{{sd=sk==i?-sd:1;sk=i;draw()}});
document.getElementById('q').oninput=draw;document.getElementById('f').onchange=draw;draw();</script></body></html>"""
    (outdir / f"{a.lot}_dtsmaxprime_vs_ilas{sfx}.html").write_text(page, encoding="utf-8")


if __name__ == "__main__":
    main()
