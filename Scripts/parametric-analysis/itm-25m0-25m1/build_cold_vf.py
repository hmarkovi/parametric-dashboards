"""Classcold (6248_CSM) per-instance-max Vmin, same logic as aqua_nvlax_ilas_vmin_analysis.ps1.

Replicated logic (script lines in NVLH_Parametric-main\\Scripts\\parametric-analysis\\ilas):
  - only TEST_NAME containing _VMIN_; drop names ending _it / _scrb (case-insens.)
  - kinds by suffix: _DTS, _VMINFWCFG, _LP, else base (Base = Vmin vector)
  - per (VID, lot, base test) last non-empty value of each kind wins
  - Vmin vector: first '|' segment, split by '_', values 0.2..2.0, positional with VMINFWCFG entries
  - VMINFWCFG entry: DOMAIN@corner:flow:freqGHz ; CoreIndex = trailing digits of DOMAIN else position
  - FMIN tests (test name _FMIN_<MHz>) kept apart, keyed on test frequency
  - max over tests per (VID, lot, domain, corner, flow, freq, core); tie -> has LP -> has DTS
Session key here additionally includes Program Name.
"""
import glob
import json
import re
import sys
from pathlib import Path

import pandas as pd

RUN = Path(r"R:\Products\NVL\NVL-AX\Analysis\ITM_25M0_25M1\run_20261226")
OUT = RUN / "classcold"
MINV, MAXV = 0.2, 2.0

files = sorted(glob.glob(str(OUT / "csm_batch_*.csv")) + glob.glob(str(OUT / "csm_extra_batch_*.csv")))
print("files", len(files))
cols = ["VISUAL_ID", "LOTFROMFS", "Program Name", "OPERGROUP", "TEST_NAME", "TEST_RESULT"]
parts = []
n_in = 0
for f in files:
    for ch in pd.read_csv(f, dtype=str, encoding="utf-8-sig", usecols=cols, chunksize=500_000):
        n_in += len(ch)
        ch = ch[(ch["OPERGROUP"] == "6248_CSM") & ch["TEST_NAME"].str.contains("_VMIN_", regex=False, na=False)]
        low = ch["TEST_NAME"].str.lower()
        ch = ch[~(low.str.endswith("_it") | low.str.endswith("_scrb"))]
        parts.append(ch.drop(columns=["OPERGROUP"]))
d = pd.concat(parts, ignore_index=True)
d = d[d["TEST_RESULT"].notna() & (d["TEST_RESULT"].str.strip() != "")]
print("rows in", n_in, "kept", len(d))

up = d["TEST_NAME"].str.upper()
kind = pd.Series("Base", index=d.index)
base = d["TEST_NAME"].copy()
for suf, k in (("_VMINFWCFG", "CFG"), ("_DTS", "DTS"), ("_LP", "LP")):
    m = up.str.endswith(suf)
    kind[m] = k
    base[m] = d.loc[m, "TEST_NAME"].str[: -len(suf)]
d["kind"] = kind
d["base"] = base
keys = ["VISUAL_ID", "LOTFROMFS", "Program Name", "base"]
dup_diag = {}
piv = {}
for k in ("Base", "CFG", "DTS", "LP"):
    s = d[d["kind"] == k]
    dup_diag[k] = int(s.duplicated(keys).sum())
    piv[k] = s.drop_duplicates(keys, keep="last").set_index(keys)["TEST_RESULT"].rename(k)
t = pd.concat(piv.values(), axis=1).reset_index()
t = t[t["Base"].notna() & t["CFG"].notna()]
print("tests with Base+CFG", len(t), "duplicates dropped (last wins)", dup_diag)


def num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if MINV <= v <= MAXV else None


def parse_vec(raw):
    raw = raw.strip()
    if "|" not in raw and "_" not in raw:
        v = num(raw)
        return [v] if v is not None else []
    seg = raw.split("|")[0].strip()
    return [num(p.strip()) for p in seg.split("_")] if seg else []


def parse_cfg(cfg):
    out = []
    for e in cfg.split("_"):
        if not e.strip():
            continue
        a = e.split("@", 1)
        dom = a[0].strip()
        corner = flow = freq = ""
        if len(a) > 1:
            c = a[1].split(":", 2)
            corner = c[0].strip()
            flow = c[1].strip() if len(c) > 1 else ""
            freq = c[2].strip() if len(c) > 2 else ""
        out.append((dom, corner, flow, freq))
    return out


def max_dts(s):
    if not isinstance(s, str) or not s.strip():
        return None
    m = None
    for sensor in s.split("|"):
        p = sensor.strip().split(":", 1)
        if len(p) < 2:
            continue
        try:
            v = float(p[1].strip())
        except ValueError:
            continue
        m = v if m is None or v > m else m
    return m


fmin_re = re.compile(r"_FMIN_(\d{3,4})(?:_|$)")
rec = []
for order, r in enumerate(t.itertuples(index=False)):
    cfg = parse_cfg(r.CFG)
    if not cfg:
        continue
    vec = parse_vec(r.Base)
    dts = max_dts(r.DTS) if isinstance(r.DTS, str) else None
    lp = r.LP if isinstance(r.LP, str) and r.LP.strip() else ""
    m = fmin_re.search(r.base)
    tcorner, tfreq = ("", "")
    if m:
        tcorner, tfreq = "FMIN", f"{int(m.group(1)) / 1000.0:.3f}"
    for idx in range(min(len(cfg), len(vec))):
        v = vec[idx]
        if v is None:
            continue
        dom, corner, flow, freq = cfg[idx]
        mm = re.search(r"(\d+)$", dom)
        core = int(mm.group(1)) if mm else idx
        rec.append((r.VISUAL_ID, r.LOTFROMFS, r._2, r.base, dom, corner, flow, freq, tcorner, tfreq, core, v, lp, dts, order))
cols2 = ["VISUAL_ID", "LOTFROMFS", "Program", "TestName", "Domain", "Corner", "Flow", "Freq", "TestCorner", "TestFreq", "Core", "Vmin", "LP", "MaxDTS", "ord"]
R = pd.DataFrame(rec, columns=cols2)
print("detail records", len(R))
R["hasLP"] = (R["LP"] != "").astype(int)
R["hasDTS"] = R["MaxDTS"].notna().astype(int)


def pick(df, gkeys):
    df = df.sort_values(gkeys + ["Vmin", "hasLP", "hasDTS", "ord"], ascending=[True] * len(gkeys) + [False, False, False, True], kind="mergesort")
    return df.drop_duplicates(gkeys, keep="first")


main = R[R["TestCorner"] != "FMIN"]
mx = pick(main, ["VISUAL_ID", "LOTFROMFS", "Program", "Domain", "Corner", "Flow", "Freq", "Core"])
fm = R[(R["TestCorner"] == "FMIN") & (R["TestFreq"] != "")]
fx = pick(fm, ["VISUAL_ID", "LOTFROMFS", "Program", "Domain", "TestFreq", "Core"]).copy()
fx["Corner"], fx["Flow"], fx["Freq"] = "FMIN", "", fx["TestFreq"]


def colname(r):
    if r.Corner == "FMIN" and r.Flow == "":
        return f"{r.Domain}_FMIN_Freq{r.Freq}_C{r.Core}"
    cn = re.sub(r"[^A-Za-z0-9]", "_", r.Corner) or "NA"
    fl = re.sub(r"[^A-Za-z0-9]", "_", r.Flow) or "NA"
    fr = re.sub(r"[^A-Za-z0-9.]", "_", r.Freq) or "NA"
    return f"{r.Domain}_{cn}_Flow{fl}_Freq{fr}_C{r.Core}"


final = pd.concat([mx, fx], ignore_index=True)
final["Prefix"] = [colname(r) for r in final.itertuples(index=False)]
final = final[["VISUAL_ID", "LOTFROMFS", "Program", "Prefix", "Domain", "Corner", "Flow", "Freq", "Core", "Vmin", "TestName", "MaxDTS", "LP"]].rename(columns={"TestName": "Setter"})
final.to_parquet(OUT / "cold_vf_per_instance_max.parquet")
final.to_csv(OUT / "cold_vf_per_instance_max.csv", index=False)
diag = {
    "files": [Path(f).name for f in files],
    "rows_read": int(n_in),
    "rows_vmin_kept": int(len(d)),
    "duplicates_dropped_last_wins": dup_diag,
    "tests_with_base_and_cfg": int(len(t)),
    "detail_records": int(len(R)),
    "final_points": int(len(final)),
    "sessions_vid_lot_program": int(final.drop_duplicates(["VISUAL_ID", "LOTFROMFS", "Program"]).shape[0]),
    "units": int(final["VISUAL_ID"].nunique()),
    "distinct_prefixes": int(final["Prefix"].nunique()),
}
(OUT / "cold_vf_build_diag.json").write_text(json.dumps(diag, indent=2))
print(json.dumps(diag, indent=2))
