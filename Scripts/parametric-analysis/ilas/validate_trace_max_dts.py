#!/usr/bin/env python
"""Max DTS per unit/domain/freq/core from TRACE Classhot rows, validated against ILAS MaxDTS_C.

Input  : TRACE get_test_results CSV(s) with columns JobName,TestName,ResultType,VisualId,Value
         (must contain *_VMIN_*, *_VMINFWCFG, *_DTS and *_LP rows).
Optional: --ilas <csv> merged weekly/UPSVF CSV containing ILAS_<dom>_<corner>_Flow#_Freq#_C#_MaxDTS_C columns.

For every unit-domain-corner-flow-freq-core the Vmin setter is selected (ilas_py rules: highest Vmin, ties -> first
executed). The setter's own <setter>_DTS printout ("SENSOR:temp|SENSOR:temp|...") is reduced to the max DTS with
  A) domain-aware rule (bridge: core C#S#/CCF#S#, atom A#S#, SA/HUB/GT global)      -> MaxDTS_Domain
  B) global max over every sensor (ilas_py.max_dts, what the Aqua ILAS output uses)  -> MaxDTS_Global
and re-computed independently (regex over the raw string, no shared code)           -> MaxDTS_Indep
Checks: Domain/Global vs Indep, vs ILAS column, and informational "a non-setter instance at the same
domain+freq+core recorded a hotter DTS".
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ILAS_PY_DIRS = [
    HERE.parents[2] / "NVLAX_Parametric" / "05_cross_product_pull",
]
for d in ILAS_PY_DIRS:
    if d.exists():
        sys.path.insert(0, str(d))
import ilas_py as ip  # noqa: E402

TOL = 0.01
SENSOR_RE = re.compile(r"([A-Za-z0-9]+)\s*:\s*([+-]?\d+(?:\.\d+)?)")


def sensors(raw: str) -> list[tuple[str, float]]:
    out = []
    for tok in str(raw).split("|"):
        m = SENSOR_RE.fullmatch(tok.strip())
        if m:
            out.append((m.group(1).upper(), float(m.group(2))))
    return out


def domain_max(raw: str, domain: str):
    """Bridge rule (Get-MaxDtsForRecord) for a single domain."""
    pairs = sensors(raw)
    if not pairs:
        return None, ""
    u = domain.upper()
    if u.startswith("SA") or u.startswith("HUB") or u.startswith("GT"):
        pick = pairs
    else:
        pick = []
        if u.startswith("CR") or u == "CORE" or u.startswith("CCF"):
            pick += [p for p in pairs if re.match(r"^C\d+S\d+", p[0]) or re.match(r"^CCF\d+S\d+", p[0])]
        if u.startswith("AT") or u == "ATOM":
            pick += [p for p in pairs if re.match(r"^A\d+S\d+", p[0])]
        if not pick:
            pick = pairs
    best = max(pick, key=lambda p: p[1])
    return best[1], best[0]


def load_raw(paths: list[str]) -> pd.DataFrame:
    raw = pd.concat([pd.read_csv(p, dtype=str, keep_default_na=False) for p in paths], ignore_index=True)
    raw = raw.drop_duplicates(subset=["JobName", "TestName", "VisualId", "Value"])
    tl = raw["TestName"].str.lower()
    raw = raw[~(tl.str.startswith("testtime_") | tl.str.contains("_tramp"))].reset_index(drop=True)
    raw["_row"] = np.arange(len(raw))
    return raw


def build(raw: pd.DataFrame):
    lot = raw["JobName"].str.extract(r"^([A-Z0-9]+?)_")[0].fillna("")
    stacked = pd.DataFrame({
        "Visual ID": raw["VisualId"], "LOTFROMFS": lot, "TEST_NAME": raw["TestName"],
        "TEST_RESULT": raw["Value"], "TEST_RESULT_ORDER_NUM": raw["_row"].astype(str),
    })
    rec, _ = ip.parse_stacked(stacked, opergroup="")
    # keep latest raw DTS string per (vid, test name)
    dts_raw = raw[raw["TestName"].str.upper().str.endswith("_DTS")].copy()
    dts_raw["base"] = dts_raw["TestName"].str[:-4]
    dts_raw = dts_raw.sort_values("_row").drop_duplicates(["VisualId", "base"], keep="last")
    dmap = {(r.VisualId, r.base): r.Value for r in dts_raw.itertuples()}
    rec = rec.copy()
    rec["dts_raw"] = [dmap.get((v, t), "") for v, t in zip(rec.vid, rec.test)]
    return rec, dmap


def analyse(rec: pd.DataFrame) -> pd.DataFrame:
    key = ["vid", "lot", "domain", "corner", "flow", "freq", "core"]
    main = rec[rec.tcorner != "FMIN"]
    best = ip._best(main, key).copy()

    rows = []
    for r in best.itertuples(index=False):
        dm, dsens = domain_max(r.dts_raw, r.domain) if r.dts_raw else (None, "")
        pairs = sensors(r.dts_raw) if r.dts_raw else []
        indep = None
        if pairs:
            vals = [v for _, v in pairs]
            indep = max(vals)
        glob = ip.max_dts(r.dts_raw) if r.dts_raw else None
        rows.append((r.vid, r.lot, r.domain, r.corner, r.flow, r.freq, r.core, r.vmin, r.test, r.lp,
                     dm, dsens, glob, indep, len(pairs)))
    out = pd.DataFrame(rows, columns=["VisualID", "Lot", "Domain", "Corner", "Flow", "FreqGHz", "Core", "Vmin", "Setter",
                                      "LP", "MaxDTS_Domain", "MaxDTS_Domain_Sensor", "MaxDTS_Global", "MaxDTS_Indep",
                                      "NumSensors"])

    # informational: hottest non-setter candidate at same unit-domain-corner-flow-freq-core
    cand = main.assign(dts_num=main.dts)
    hot = cand.groupby(key)["dts_num"].max().rename("MaxDTS_AnyInstance")
    out = out.merge(hot.reset_index().rename(columns={"vid": "VisualID", "lot": "Lot", "domain": "Domain",
                                                      "corner": "Corner", "flow": "Flow", "freq": "FreqGHz",
                                                      "core": "Core"}),
                    on=["VisualID", "Lot", "Domain", "Corner", "Flow", "FreqGHz", "Core"], how="left")
    ninst = cand.groupby(key).size().rename("NumCandidateInstances").reset_index().rename(
        columns={"vid": "VisualID", "lot": "Lot", "domain": "Domain", "corner": "Corner", "flow": "Flow",
                 "freq": "FreqGHz", "core": "Core"})
    out = out.merge(ninst, on=["VisualID", "Lot", "Domain", "Corner", "Flow", "FreqGHz", "Core"], how="left")
    return out


def ilas_column(r) -> str:
    return f"ILAS_{r.Domain}_{ip._tok(r.Corner)}_Flow{ip._tok(r.Flow)}_Freq{ip._tok(r.FreqGHz, True)}_C{r.Core}_MaxDTS_C"


def validate(out: pd.DataFrame, ilas_path) -> pd.DataFrame:
    v = out.copy()
    v["Chk_IndepVsGlobal"] = np.where(v.MaxDTS_Indep.notna() & v.MaxDTS_Global.notna(),
                                      (v.MaxDTS_Indep - v.MaxDTS_Global).abs() <= TOL, False)
    v["Chk_NoDTS"] = v.MaxDTS_Indep.isna()
    v["Chk_SetterNotHottest"] = (v.MaxDTS_AnyInstance - v.MaxDTS_Global) > TOL
    v["Chk_DomainDiffersFromGlobal"] = (v.MaxDTS_Domain - v.MaxDTS_Global).abs() > TOL
    if ilas_path is not None:
        ilas = ilas_path if isinstance(ilas_path, pd.DataFrame) else pd.read_csv(
            ilas_path, dtype=str, keep_default_na=False, low_memory=False)
        ilas = ilas.astype(object).where(ilas.notna(), "")
        vcol = next(c for c in ilas.columns if c.lower().replace(" ", "") in ("visualid", "unitid"))
        ilas = ilas.set_index(vcol)
        ilas = ilas[~ilas.index.duplicated(keep="last")]
        v["ILAS_Column"] = [ilas_column(r) for r in v.itertuples()]
        vals = []
        for r in v.itertuples():
            if r.ILAS_Column in ilas.columns and r.VisualID in ilas.index:
                s = ilas.at[r.VisualID, r.ILAS_Column]
                vals.append(float(s) if s not in ("", None) else np.nan)
            else:
                vals.append(np.nan)
        v["ILAS_MaxDTS_C"] = vals
        v["ILAS_ColumnPresent"] = [c in ilas.columns for c in v.ILAS_Column]
        v["Chk_IlasVsGlobal"] = (v.ILAS_MaxDTS_C - v.MaxDTS_Global).abs() <= TOL
        v["Chk_IlasVsDomain"] = (v.ILAS_MaxDTS_C - v.MaxDTS_Domain).abs() <= TOL
    return v


def verdict(v: pd.DataFrame, has_ilas: bool) -> pd.Series:
    ok = v.Chk_IndepVsGlobal.copy()
    if has_ilas:
        ok &= v.Chk_IlasVsGlobal.fillna(False)
    return np.where(v.Chk_NoDTS, "NO_DTS", np.where(ok, "PASS", "FAIL"))


def html_report(v: pd.DataFrame, lot: str, has_ilas: bool, path: Path, csv_name: str):
    n = len(v)
    npass = int((v.Verdict == "PASS").sum())
    units = v.VisualID.nunique()
    unit_fail = v[v.Verdict == "FAIL"].VisualID.nunique()
    stats = [
        ("Units", units), ("Unit-domain-freq-core rows", n), ("PASS", npass), ("FAIL", int((v.Verdict == "FAIL").sum())),
        ("NO_DTS (setter test has no _DTS printout)", int((v.Verdict == "NO_DTS").sum())),
        ("Units with a FAIL row", unit_fail),
        ("Setter not hottest instance (info)", int(v.Chk_SetterNotHottest.sum())),
        ("Domain-rule max != global max (info)", int(v.Chk_DomainDiffersFromGlobal.sum())),
    ]
    if has_ilas:
        stats += [("ILAS column missing", int((~v.ILAS_ColumnPresent).sum())),
                  ("ILAS != global max", int((~v.Chk_IlasVsGlobal.fillna(False)).sum())),
                  ("ILAS != domain max (info)", int((~v.Chk_IlasVsDomain.fillna(False)).sum()))]
    cols = ["VisualID", "Domain", "Corner", "Flow", "FreqGHz", "Core", "Vmin", "Setter", "LP", "MaxDTS_Global",
            "MaxDTS_Domain", "MaxDTS_Domain_Sensor", "MaxDTS_Indep", "MaxDTS_AnyInstance", "NumSensors"]
    if has_ilas:
        cols += ["ILAS_MaxDTS_C"]
    cols += ["Verdict"]
    data = json.loads(v[cols].replace({np.nan: None}).to_json(orient="values"))
    page = f"""<!doctype html><html><head><meta charset="utf-8"><title>{html.escape(lot)} max DTS validation</title>
<style>body{{font:13px Segoe UI,Arial;margin:16px}}table{{border-collapse:collapse}}td,th{{border:1px solid #ccc;padding:2px 6px}}
th{{background:#eee;position:sticky;top:0;cursor:pointer}}.NO_DTS{{background:#ffe9b3}}.FAIL{{background:#fcc}}.PASS{{background:#dfd}}.s td{{padding:4px 12px}}
input{{margin:8px 4px;padding:4px}}#w{{max-height:75vh;overflow:auto}}</style></head><body>
<h2>Lot {html.escape(lot)} - max DTS per unit / domain / freq / core (while Vmin setter ran)</h2>
<p>PASS = independent re-compute of the setter's own _DTS printout equals the table max{' and equals ILAS MaxDTS_C' if has_ilas else ''}.
Full data: {html.escape(csv_name)}</p>
<table class="s">{''.join(f'<tr><td>{html.escape(k)}</td><td><b>{x}</b></td></tr>' for k, x in stats)}</table>
<input id="q" placeholder="filter (unit, domain, setter...)"><label><input type="checkbox" id="f"> FAIL only</label>
<div id="w"><table id="t"><thead><tr>{''.join(f'<th>{c}</th>' for c in cols)}</tr></thead><tbody></tbody></table></div>
<script>const D={json.dumps(data)};const C={json.dumps(cols)};let sk=-1,sd=1;
function draw(){{const q=document.getElementById('q').value.toLowerCase(),f=document.getElementById('f').checked;
let r=D.filter(x=>(!f||x[x.length-1]=='FAIL')&&(!q||x.join(' ').toLowerCase().includes(q)));
if(sk>=0)r.sort((a,b)=>(a[sk]>b[sk]?1:a[sk]<b[sk]?-1:0)*sd);
document.querySelector('#t tbody').innerHTML=r.slice(0,5000).map(x=>'<tr class="'+x[x.length-1]+'">'+x.map(y=>'<td>'+(y===null?'':y)+'</td>').join('')+'</tr>').join('');}}
document.querySelectorAll('th').forEach((h,i)=>h.onclick=()=>{{sd=sk==i?-sd:1;sk=i;draw()}});
document.getElementById('q').oninput=draw;document.getElementById('f').onchange=draw;draw();</script></body></html>"""
    path.write_text(page, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", nargs="+", required=True)
    ap.add_argument("--ilas")
    ap.add_argument("--lot", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    outdir = Path(a.out)
    outdir.mkdir(parents=True, exist_ok=True)

    raw = load_raw(a.raw)
    rec, _ = build(raw)
    table = analyse(rec)
    if a.ilas:
        ilas_src = a.ilas
    else:  # regenerate the ILAS columns with ilas_py (same output the weekly UPSVF merge carries, ILAS_ prefix)
        s = ip.build_summary(rec)
        ilas_src = s.rename(columns={c: f"ILAS_{c}" for c in s.columns if c not in ("VisualID", "LotFromFs")})
    v = validate(table, ilas_src)
    v["Verdict"] = verdict(v, True)

    csv_main = outdir / f"{a.lot}_max_dts_per_unit.csv"
    v.to_csv(csv_main, index=False)
    bad = v[v.Verdict == "FAIL"]
    bad.to_csv(outdir / f"{a.lot}_max_dts_mismatches.csv", index=False)
    html_report(v, a.lot, True, outdir / f"{a.lot}_max_dts_validation.html", csv_main.name)
    print(f"units={v.VisualID.nunique()} rows={len(v)} pass={(v.Verdict == 'PASS').sum()} fail={len(bad)} "
          f"no_dts={(v.Verdict == 'NO_DTS').sum()}")
    print(f"setter_not_hottest={int(v.Chk_SetterNotHottest.sum())} "
          f"domain_vs_global_diff={int(v.Chk_DomainDiffersFromGlobal.sum())}")
    print(f"ilas_col_missing={int((~v.ILAS_ColumnPresent).sum())} ilas_vs_global_bad="
          f"{int((~v.Chk_IlasVsGlobal.fillna(False)).sum())} ilas_vs_domain_bad={int((~v.Chk_IlasVsDomain.fillna(False)).sum())}")


if __name__ == "__main__":
    main()
