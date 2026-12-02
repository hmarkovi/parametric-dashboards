"""Python re-implementation of aqua_nvlax_ilas_vmin_analysis.ps1 (same parsing rules, vectorised, batched Aqua pulls).

Input : ILAS_VMIN_DTS stacked rows (Visual ID, LOTFROMFS, OPERGROUP, TEST_NAME, TEST_RESULT).
Output: one row per VisualID+LotFromFs with <Domain>_<Corner>_Flow<F>_Freq<GHz>_C<core>_{Vmin,Setter,MaxDTS_C,LP}
        (+ <Domain>_FMIN_Freq<GHz>_C<core>_* for FMIN instances), identical naming to the NVLAX ILAS summary.
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd

MIN_V, MAX_V = 0.2, 2.0
# PAS (TRACE Vminizer) trusts the VMINFWCFG corner/freq, so FMIN-named instances count toward the cfg corner (F1);
# Vmax stress tests (fixed Vmax, start == end) are not Vmin searches and are never limiters.
VMAX_RE = re.compile(r"_VMAX\d*(?:_|$)", re.I)
FMIN_RE = re.compile(r"FMIN", re.I)
NOCFG_RE = re.compile(r"_VMIN_[KE]_(?P<c>F\d)X.*?_(?P<dom>[A-Z]+)_(?P=c)(?:_|$)")


def _fmin_counts(dom: str, base: str) -> bool:
    """PAS only keeps FMIN-named instances for the AT domain (non-ATSPEED); everywhere else they are not limiters."""
    short = base.split("::")[-1].upper()
    return re.sub(r"\d+$", "", dom) == "AT" and not short.startswith("ATSPEED")


def _num(s: str):
    try:
        v = float(s)
    except ValueError:
        return None
    return None if v != v or v in (float("inf"), float("-inf")) else v


def parse_cfg(cfg: str):
    out = []
    for entry in cfg.split("_"):
        if not entry.strip():
            continue
        dom, _, rest = entry.partition("@")
        corner = flow = freq = ""
        if _:
            parts = rest.split(":", 2)
            corner = parts[0].strip()
            flow = parts[1].strip() if len(parts) > 1 else ""
            freq = parts[2].strip() if len(parts) > 2 else ""
        out.append((dom.strip(), corner, flow, freq))
    return out


def parse_vmin(raw: str):
    raw = raw.strip()
    if not raw:
        return []
    if "|" not in raw and "_" not in raw:
        v = _num(raw)
        return [v] if v is not None and MIN_V <= v <= MAX_V else []
    seg = raw.split("|")[0].strip()
    if not seg:
        return []
    res = []
    for p in seg.split("_"):
        v = _num(p.strip())
        res.append(v if v is not None and MIN_V <= v <= MAX_V else None)
    return res


def max_dts(raw: str):
    best = None
    for sensor in raw.split("|"):
        parts = sensor.strip().split(":", 1)
        if len(parts) < 2:
            continue
        t = _num(parts[1].strip())
        if t is not None and (best is None or t > best):
            best = t
    return best


def _tok(s: str, keep_dot: bool = False) -> str:
    if not s:
        return "NA"
    return re.sub(r"[^A-Za-z0-9.]" if keep_dot else r"[^A-Za-z0-9]", "_", s)


def parse_stacked(raw: pd.DataFrame, opergroup: str = "6248_CLASSHOT"):
    """Return (records DataFrame, test-name table). raw must be str dtype."""
    cols = {c.upper(): c for c in raw.columns}
    vid = cols.get("VISUAL ID") or cols.get("VISUAL_ID")
    lot = cols.get("LOTFROMFS")
    tn, tr, og = cols["TEST_NAME"], cols["TEST_RESULT"], cols.get("OPERGROUP")
    od = cols.get("TEST_RESULT_ORDER_NUM")
    d = raw[[vid, lot, tn, tr] + ([og] if og else []) + ([od] if od else [])].copy()
    d.columns = ["vid", "lot", "tn", "tr"] + (["og"] if og else []) + (["ord"] if od else [])
    if not od:
        d["ord"] = ""
    d["ord"] = pd.to_numeric(d["ord"], errors="coerce")
    if og:
        d = d[d["og"].str.strip().str.upper() == opergroup.upper()]
    low = d["tn"].str.lower()
    d = d[~(low.str.endswith("_it") | low.str.endswith("_scrb"))]
    d = d[d["tn"].str.upper().str.contains("_VMIN_", regex=False)]
    d = d[~d["tn"].str.contains(VMAX_RE)]
    d = d[(d.vid.str.strip() != "") & (d.lot.str.strip() != "")]
    up = d["tn"].str.upper()
    kind = np.select([up.str.endswith("_DTS"), up.str.endswith("_VMINFWCFG"), up.str.endswith("_LP")],
                     ["DTS", "CFG", "LP"], "Base")
    cut = np.select([kind == "DTS", kind == "CFG", kind == "LP"], [4, 10, 3], 0)
    d["kind"] = kind
    d["base"] = [t[: len(t) - c] if c else t for t, c in zip(d["tn"], cut)]
    d = d[d["tr"].str.strip() != ""]
    d["vid"] = d["vid"].str.strip()
    d["lot"] = d["lot"].str.strip()
    piv = {}
    for k in ("Base", "CFG", "DTS", "LP"):
        s = d[d.kind == k].groupby(["vid", "lot", "base"], sort=False)["tr"].last()
        piv[k] = s
    piv["Ord"] = d[d.kind == "Base"].groupby(["vid", "lot", "base"], sort=False)["ord"].last()
    t = pd.concat(piv, axis=1).reset_index()
    t.columns = ["vid", "lot", "base", "vmin", "cfg", "dts", "lp", "ord"]
    t = t.dropna(subset=["vmin"])
    t = t.fillna({"cfg": "", "dts": "", "lp": ""})
    recs = []
    nocfg = []
    for r in t.itertuples(index=False):
        cfg = parse_cfg(r.cfg) if r.cfg else []
        if not cfg:
            nocfg.append(r)
            continue
        mx = max_dts(r.dts) if r.dts else None
        vals = parse_vmin(r.vmin)
        is_fmin = bool(FMIN_RE.search(r.base))
        for idx in range(min(len(cfg), len(vals))):
            v = vals[idx]
            if v is None:
                continue
            dom, corner, flow, freq = cfg[idx]
            if is_fmin and not _fmin_counts(dom, r.base):
                continue
            mm = re.search(r"(\d+)$", dom)
            recs.append((r.vid, r.lot, r.base, dom, corner, flow, freq, "", "",
                         int(mm.group(1)) if mm else idx, v, r.lp, mx if mx is not None else np.nan, r.ord))
    # Instances without a VMINFWCFG companion (e.g. ARR_ATOM_VMIN_K_F1X..._SAAT_F1_X_ECCON_L2_DATA) are still PAS
    # candidates: take domain/corner from the name and flow/freq/core from the unit's cfg-based records.
    if nocfg and recs:
        ref = pd.DataFrame(recs, columns=["vid", "lot", "test", "domain", "corner", "flow", "freq", "tcorner", "tfreq",
                                          "core", "vmin", "lp", "dts", "ord"])
        ref["dbase"] = ref.domain.str.replace(r"\d+$", "", regex=True)
        ref = ref.drop_duplicates(["vid", "lot", "dbase", "corner", "domain"])
        look = {}
        for x in ref.itertuples(index=False):
            look.setdefault((x.vid, x.lot, x.dbase, x.corner), []).append((x.domain, x.flow, x.freq, x.core))
        for r in nocfg:
            if FMIN_RE.search(r.base):
                continue
            nm = NOCFG_RE.search(r.base)
            vals = parse_vmin(r.vmin)
            if not nm or len(vals) != 1 or vals[0] is None:
                continue
            tgt = look.get((r.vid, r.lot, nm.group("dom"), nm.group("c")), [])
            if len(tgt) != 1:
                continue
            dom, flow, freq, core = tgt[0]
            mx = max_dts(r.dts) if r.dts else None
            recs.append((r.vid, r.lot, r.base, dom, nm.group("c"), flow, freq, "", "", core, vals[0], r.lp,
                         mx if mx is not None else np.nan, r.ord))
    cols_ = ["vid", "lot", "test", "domain", "corner", "flow", "freq", "tcorner", "tfreq", "core", "vmin", "lp", "dts", "ord"]
    return pd.DataFrame(recs, columns=cols_), t["base"].drop_duplicates()


def _best(df: pd.DataFrame, key: list[str]) -> pd.DataFrame:
    # PAS: highest Vmin wins; equal Vmin -> the instance executed first (lowest TEST_RESULT_ORDER_NUM)
    df = df.copy()
    df["vmin"] = pd.to_numeric(df["vmin"], errors="coerce").fillna(-np.inf).to_numpy(dtype=np.float64)
    df["ord"] = pd.to_numeric(df["ord"], errors="coerce")
    df["_o"] = df["ord"].fillna(np.inf).to_numpy(dtype=np.float64)
    df["lp"] = df["lp"].fillna("").astype(str)
    df["_lp"] = (df["lp"] != "").astype(np.int8).to_numpy()
    df["dts"] = pd.to_numeric(df["dts"], errors="coerce")
    df["_dt"] = df["dts"].notna().astype(np.int8).to_numpy()
    df = df.sort_values(["vmin", "_o", "_lp", "_dt"], ascending=[False, True, False, False], kind="stable")
    return df.drop_duplicates(key, keep="first")


def _fmt(v):
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return ""
    return repr(float(v)).rstrip("0").rstrip(".") if isinstance(v, float) else str(v)


def build_summary(rec: pd.DataFrame) -> pd.DataFrame:
    """records -> wide summary (VisualID, LotFromFs, columns per domain/corner/flow/freq/core)."""
    if rec.empty:
        return pd.DataFrame(columns=["VisualID", "LotFromFs"])
    keys = rec[["vid", "lot"]].drop_duplicates().sort_values(["vid", "lot"], key=lambda s: s.str.upper())
    wide = {}
    main = _best(rec[rec.tcorner != "FMIN"], ["vid", "lot", "domain", "corner", "flow", "freq", "core"])
    main["prefix"] = [f"{d}_{_tok(c)}_Flow{_tok(f)}_Freq{_tok(q, True)}_C{k}" for d, c, f, q, k in
                      zip(main.domain, main.corner, main.flow, main.freq, main.core)]
    fm = rec[rec.tcorner == "FMIN"]
    fm = _best(fm[fm.tfreq != ""], ["vid", "lot", "domain", "tfreq", "core"]) if len(fm) else fm.assign(prefix=[])
    if len(fm):
        fm["prefix"] = [f"{d}_FMIN_Freq{_tok(q, True)}_C{k}" for d, q, k in zip(fm.domain, fm.tfreq, fm.core)]
    for part in (main, fm):
        if len(part):
            for fld, src in (("Vmin", "vmin"), ("Setter", "test"), ("MaxDTS_C", "dts"), ("LP", "lp")):
                s = part.set_index(["vid", "lot", "prefix"])[src]
                for (pfx), g in s.groupby(level="prefix", sort=False):
                    wide[f"{pfx}_{fld}"] = g.droplevel("prefix")
    out = pd.DataFrame(wide).reindex(pd.MultiIndex.from_frame(keys))
    out.index.names = ["VisualID", "LotFromFs"]
    return out.reset_index()


def clear_without_upsvf(ups: pd.DataFrame, ilas_cols: list[str]) -> pd.DataFrame:
    """NVLAX rule: clear ILAS_<domain>_F#_Flow#_Freq<f>_C#_* when the unit has no UPSVF value for that domain+freq."""
    rx = re.compile(r"^ILAS_(?P<d>.+?)_F\d+_Flow\d+_Freq(?P<f>[0-9]+(?:\.[0-9]+)?)_C\d+_(Vmin|Setter|MaxDTS_C|LP)$")
    aliases = {"CCF": ["CCF", "CLR"], "CLR": ["CCF", "CLR"]}
    groups: dict[tuple[str, str], list[str]] = {}
    for c in ilas_cols:
        m = rx.match(c)
        if m:
            groups.setdefault((m["d"], m["f"]), []).append(c)
    base_cols = [c for c in ups.columns if not c.startswith("ILAS_")]
    notna = None
    for (dom, fq), cs in groups.items():
        tok = dom.upper()
        cands = {tok, re.sub(r"\d+$", "", tok)}
        for c in list(cands):
            cands.update(aliases.get(c, []))
        drx = re.compile("|".join(rf"(?<![A-Za-z0-9]){re.escape(c)}(?![A-Za-z0-9])" for c in cands if c), re.I)
        frx = re.compile("|".join(re.escape(x) for x in {fq, fq.replace(".", "_"), fq.replace(".", "")}), re.I)
        match = [c for c in base_cols if drx.search(c) and frx.search(c)]
        has = ups[match].replace("", np.nan).notna().any(axis=1) if match else pd.Series(False, index=ups.index)
        ups.loc[~has, cs] = np.nan
    return ups
