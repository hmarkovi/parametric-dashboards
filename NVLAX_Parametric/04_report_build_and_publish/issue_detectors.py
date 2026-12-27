"""Issue detectors for the parametric tabs report (Issues tab).

Builds, from the same per-unit data the report embeds (Vmin points, SICC series, DTS buckets, UPM), a statistics
table per (cell, test program) and the flags derived from it:

  1  PostSi vs PreSi gap          Vmin gap vs PreSi VF (onset frequency + range), SICC @ UPM target vs PreSi V1 target
  2  Shift between two TPs        Vmin / SICC / S2T / DTS-median change between consecutive released TPs
  3  Not per spec                 DTS median far from 100 C, DTS above the 110 C limit, DTS coverage missing, S2T not static,
                                  UPM median far from its target
  4  Distribution shape           bimodal, skewed, heavy tails on Vmin / SICC / DTS

The statistics are embedded in the page so the shift flags can be recomputed for whichever test programs are ticked;
every other flag is per test program and is just filtered in the page.  All thresholds live in CFG and are embedded too.
"""
from __future__ import annotations

import math
from collections import defaultdict

import numpy as np

CFG = {
    "min_n": 30,              # cells with fewer units are listed as low-N and never flagged
    "stat_min_n": 10,         # cells with fewer units are not embedded at all
    "dist_min_n": 50,         # distribution-shape checks need at least this many points
    # category 1: gap vs PreSi
    "vmin_gap_mv": 15.0,      # |PostSi Vmin @ UPM target - PreSi VF| flagged from here; high from 2x
    "sicc_gap_pct": 10.0,     # |SICC @ UPM target / PreSi V1 target - 1| flagged from here; high from 2.5x
    # category 2: shifts between consecutive released TPs
    "vmin_shift_mv": 2.0, "vmin_shift_mv_med": 10.0, "vmin_shift_mv_high": 20.0,
    "sicc_shift_pct": 2.0, "sicc_shift_pct_med": 5.0, "sicc_shift_pct_high": 10.0,
    "dts_shift_c": 1.0, "dts_shift_c_med": 2.5, "dts_shift_c_high": 5.0,
    "s2t_shift_pct": 0.1, "s2t_shift_pct_high": 1.0,
    "shift_z": 3.0,           # shift must also exceed this many standard errors (MAD based)
    # category 3: out of spec
    "dts_target_c": 100.0, "dts_tol_c": 5.0, "dts_low_limit_c": 90.0, "dts_high_limit_c": 110.0,
    "dts_above_limit_pct": 5.0, "dts_wide_iqr_c": 10.0,
    "s2t_static_tol": 1e-3, "upm_tol": 0.02,
    # category 4: distribution shape
    "bm_valley": 0.6,         # valley density / lower peak density below this
    "bm_minor_mass": 0.10,    # the smaller mode holds at least this share of the units
    "skew_g1": 1.0, "skew_asym": 0.25,
    "tail_sigma": 4.0, "tail_share": 0.05, "tail_min_count": 5,
}
SEV_NAME = {1: "low", 2: "medium", 3: "high"}
DIE_BY_PU = {"U1PU5": "CPU", "U1PU4": "GT", "U1PU2": "HUB"}
SICC_DOMAIN_ALIAS = {"Core": "CR"}   # SICC table name -> Vmin / DTS domain name
SICC_MEASURE_ORDER = ("system_at_ref", "raw_V1", "tester_at_ref")


def _rd(x, nd=4):
    if x is None:
        return None
    x = float(x)
    return round(x, nd) if math.isfinite(x) else None


def infer_step(y: np.ndarray) -> float:
    """Quantisation step of the data (median spacing of distinct values) or 0 for continuous data."""
    u = np.unique(np.round(y, 6))
    if u.size < 4 or u.size > 0.5 * y.size:
        return 0.0
    d = np.diff(u)
    d = d[d > 1e-9]
    return float(np.median(d)) if d.size else 0.0


def dist_checks(y: np.ndarray, step: float, cfg: dict) -> dict:
    """Shape descriptors that are robust to quantised data: g1 skew, percentile asymmetry, bimodality, tail share."""
    out: dict = {}
    n = y.size
    sd = float(y.std(ddof=1)) if n > 1 else 0.0
    if sd <= 0:
        return out
    med = float(np.median(y))
    p10, q1, q3, p90 = np.percentile(y, [10, 25, 75, 90])
    out["sk"] = _rd(float(np.mean(((y - y.mean()) / sd) ** 3)), 3)
    out["as"] = _rd((p90 + p10 - 2 * med) / max(p90 - p10, step, 1e-9), 3)
    mad = 1.4826 * float(np.median(np.abs(y - med)))
    sig_t = max(mad, 0.5 * step, 1e-9)
    nt = int((np.abs(y - med) > cfg["tail_sigma"] * sig_t).sum())
    out["ht"] = _rd(nt / n, 4)
    out["htn"] = nt
    # bimodality: smoothed density of the central 99% (smoothing never finer than the quantisation step)
    sig = min(sd, (q3 - q1) / 1.349) if q3 > q1 else sd
    h = max(0.9 * sig * n ** -0.2, step, 1e-9)
    a, b = np.percentile(y, [0.5, 99.5])
    yin = y[(y >= a) & (y <= b)]
    if yin.size < 20 or b - a < 4 * h:
        return out
    lo, hi, m = a - 3 * h, b + 3 * h, 512
    dx = (hi - lo) / (m - 1)
    hist, _ = np.histogram(yin, bins=m, range=(lo - dx / 2, hi + dx / 2))
    kx = np.arange(-int(4 * h / dx) - 1, int(4 * h / dx) + 2) * dx
    ker = np.exp(-0.5 * (kx / h) ** 2)
    ker /= ker.sum()
    dens = np.convolve(hist.astype(float), ker, mode="same")
    pk = [i for i in range(1, m - 1) if dens[i] > dens[i - 1] and dens[i] >= dens[i + 1] and dens[i] >= 0.05 * dens.max()]
    if len(pk) < 2:
        return out
    pk.sort(key=lambda i: -dens[i])
    p1 = pk[0]
    for p2 in pk[1:]:
        i0, i1 = sorted((p1, p2))
        vi = i0 + int(np.argmin(dens[i0:i1 + 1]))
        ratio = dens[vi] / min(dens[p1], dens[p2])
        if ratio <= cfg["bm_valley"] and (i1 - i0) * dx >= max(2 * h, 3 * step):
            tot = dens.sum()
            left = dens[:vi].sum() / tot
            minor = min(left, 1 - left)
            if minor >= cfg["bm_minor_mass"]:
                out.update(bm=1, bv=_rd(ratio, 3), bs=_rd(minor, 3),
                           bl=_rd(lo + i0 * dx, 4), bh=_rd(lo + i1 * dx, 4))
                break
    return out


def _se(sig: float, n: int) -> float:
    return 1.2533 * sig / math.sqrt(max(n, 1))


def die_of(dom: str, vmin_json: dict) -> str:
    d = vmin_json.get(dom)
    if d and d.get("pu") in DIE_BY_PU:
        return DIE_BY_PU[d["pu"]]
    if dom in ("GT", "GTVPG"):
        return "GT"
    if dom in ("CR", "Core", "Atom", "Ring"):
        return "CPU"
    return "HUB"


# ----------------------------------------------------------------------------- statistics
def vmin_stats(vmin_json: dict, linfit, weak_r2: float, cfg: dict, full: dict | None = None) -> list[dict]:
    """`full` = {"vmin": {domain: {"freq|core": (x, y, prog)}}} holds every unit (x NaN = outside the fit window);
    without it the (plotted) points embedded in `vmin_json` are used."""
    rows = []
    for dom, d in vmin_json.items():
        byf: dict[float, list] = defaultdict(list)
        src = ((full or {}).get("vmin") or {}).get(dom)
        if src is not None:
            for key, (sx, sy, sp) in src.items():
                byf[float(key.split("|")[0])].append((sx, sy, sp))
        else:
            for key, pts in d["pts"].items():
                byf[float(key.split("|")[0])].append((np.array([np.nan if q[0] is None else q[0] for q in pts], float),
                                                      np.array([q[1] for q in pts], float), np.array([q[2] for q in pts])))
        presi = sorted(d["presi"]) if d.get("presi") else None
        pf = np.array([q[0] for q in presi]) if presi else None
        pv = np.array([q[1] for q in presi]) if presi else None
        for f, parts in sorted(byf.items()):
            xs = np.concatenate([q[0] for q in parts]).astype(float)
            y = np.concatenate([q[1] for q in parts]).astype(float)
            prog = np.concatenate([q[2] for q in parts])
            if prog.size == 0:
                continue
            pr = float(np.interp(f, pf, pv)) if presi and pf.min() - 1e-9 <= f <= pf.max() + 1e-9 else None
            for p in np.unique(prog):
                m = prog == p
                n = int(m.sum())
                if n < cfg["stat_min_n"]:
                    continue
                yy, xx = y[m], xs[m]
                med = float(np.median(yy))
                v, meth, resid = med, "m", yy - med
                inwin = np.isfinite(xx)
                fit = linfit(xx[inwin], yy[inwin]) if d.get("upm") and inwin.any() else None
                if fit:
                    a, b, r2 = fit
                    if not (np.isfinite(r2) and r2 < weak_r2):
                        v, meth = a * d["target"] + b, "f"
                        resid = yy[inwin] - (a * xx[inwin] + b)
                step = infer_step(yy)
                sig = max(1.4826 * float(np.median(np.abs(resid - np.median(resid)))), 0.29 * step, 1e-4)
                rec = {"d": dom, "f": f, "p": int(p), "n": n, "v": _rd(v, 4), "se": _rd(_se(sig, n), 5), "m": meth,
                       "med": _rd(med, 4)}
                if pr is not None:
                    rec["pr"] = _rd(pr, 4)
                    rec["g"] = _rd((v - pr) * 1000, 1)
                if n >= cfg["dist_min_n"]:
                    rec.update(dist_checks(yy, step, cfg))
                rows.append(rec)
    return rows


def dts_stats(dts_json: dict, cfg: dict, full: dict | None = None) -> list[dict]:
    """`full` = {"dts": {domain: [(values, prog) aligned with dts_json[domain]]}} holds every observation."""
    rows = []
    for dom, groups in dts_json.items():
        fg = ((full or {}).get("dts") or {}).get(dom)
        for gi, g in enumerate(groups):
            v = np.asarray(fg[gi][0], float) if fg is not None else np.array(g["v"], float)
            prog = np.asarray(fg[gi][1]) if fg is not None else np.array(g["p"])
            for p in np.unique(prog):
                vv = v[prog == p]
                n = int(vv.size)
                if n < cfg["stat_min_n"]:
                    continue
                q1, med, q3 = np.percentile(vv, [25, 50, 75])
                sig = max((q3 - q1) / 1.349, 0.25)
                rec = {"d": dom, "c": g["c"], "f": g["f"], "m": g["m"], "p": int(p), "n": n, "med": _rd(med, 2),
                       "se": _rd(_se(sig, n), 3), "iqr": _rd(q3 - q1, 2), "mx": _rd(vv.max(), 2),
                       "a100": _rd(100 * float((vv > 100).mean()), 1), "a110": _rd(100 * float((vv > 110).mean()), 1)}
                if n >= cfg["dist_min_n"]:
                    rec.update(dist_checks(vv, infer_step(vv), cfg))
                rows.append(rec)
    return rows


def sicc_stats(sicc_json: dict, linfit, cfg: dict, full: dict | None = None) -> list[dict]:
    """`full` = {"sicc": {series key: (y, prog, x)}} holds every unit (x NaN = outside the fit window or no UPM)."""
    rows = []
    series = sicc_json.get("series", {})
    for td in sicc_json.get("targetDefs", []):
        key = next((td["keys"][m] for m in SICC_MEASURE_ORDER if m in td["keys"] and td["keys"][m] in series), None)
        if not key:
            continue
        e = series[key]
        dom = SICC_DOMAIN_ALIAS.get(td["domain"], td["domain"])
        fs = ((full or {}).get("sicc") or {}).get(key)
        if fs is not None:
            arr = np.column_stack([np.asarray(fs[0], float), np.asarray(fs[1], float), np.asarray(fs[2], float)]) if len(fs[0]) else np.empty((0, 3))
        else:
            arr = np.array([[q[0], q[1], np.nan if q[2] is None else q[2]] for q in e["d"]], float)
        if arr.size == 0:
            continue
        for p in np.unique(arr[:, 1]):
            m = arr[:, 1] == p
            n = int(m.sum())
            if n < cfg["stat_min_n"]:
                continue
            y = arr[m, 0]
            x = arr[m, 2]
            ly = np.log(y)
            rec = {"d": dom, "k": key, "ms": e["measure"], "q": "SICC", "p": int(p), "n": n, "med": _rd(float(np.median(y)), 4)}
            at, rel_sig, r2 = None, None, None
            inwin = np.isfinite(x)
            if e.get("upm") and inwin.any():
                fit = linfit(x[inwin], ly[inwin])
                if fit:
                    a, b, r2 = fit
                    at = math.exp(a * e["target"] + b)
                    resid = ly[inwin] - (a * x[inwin] + b)
                    rel_sig = 1.4826 * float(np.median(np.abs(resid - np.median(resid))))
            if at is None:
                at = float(np.median(y))
                rel_sig = 1.4826 * float(np.median(np.abs(ly - np.median(ly))))
            rec["v"] = _rd(at, 4)
            rec["se"] = _rd(_se(max(rel_sig, 1e-4), n), 5)   # relative (log) standard error
            rec["r2"] = _rd(r2, 3) if r2 is not None and math.isfinite(r2) else None
            if td.get("presi"):
                rec["pr"] = td["presi"]
                rec["rt"] = _rd(at / td["presi"], 4)
            if n >= cfg["dist_min_n"]:
                rec.update(dist_checks(ly, 0.0, cfg))
            rows.append(rec)
    for s in sicc_json.get("s2tDom", []):
        if s["n"] < cfg["stat_min_n"]:
            continue
        rows.append({"d": SICC_DOMAIN_ALIAS.get(s["dom"], s["dom"]), "k": "S2T", "q": "S2T", "p": s["p"], "n": s["n"],
                     "v": s["med"], "se": 0.0, "mn": s["min"], "mx": s["max"], "st": 1 if s["static"] else 0})
    return rows


def upm_stats(overview_json: dict, cfg: dict, full: dict | None = None) -> list[dict]:
    """`full` = {"upm": {label: (x, prog)}} holds every good unit with a UPM reading (no sigma window)."""
    rows = []
    for label, u in (overview_json.get("upm") or {}).items():
        fu = ((full or {}).get("upm") or {}).get(label)
        x = np.asarray(fu[0], float) if fu is not None else np.array(u["x"], float)
        prog = np.asarray(fu[1]) if fu is not None else np.array(u["p"])
        for p in np.unique(prog):
            xx = x[prog == p]
            if xx.size < cfg["stat_min_n"]:
                continue
            q1, med, q3 = np.percentile(xx, [25, 50, 75])
            rows.append({"d": label, "p": int(p), "n": int(xx.size), "med": _rd(med, 4), "tg": u["target"],
                         "se": _rd(_se(max((q3 - q1) / 1.349, 1e-4), xx.size), 5)})
    return rows


# ----------------------------------------------------------------------------- shift rule (mirrored in the page)
def shift_check(a: dict, b: dict, kind: str, cfg: dict):
    """Change from record a (earlier TP) to record b (later TP). Returns (delta, unit, z, sev) or None."""
    if a["n"] < cfg["min_n"] or b["n"] < cfg["min_n"]:
        return None
    se = math.hypot(a.get("se") or 0, b.get("se") or 0)
    if kind == "vmin":
        d, u = (b["v"] - a["v"]) * 1000, "mV"
        thr, med, high = cfg["vmin_shift_mv"], cfg["vmin_shift_mv_med"], cfg["vmin_shift_mv_high"]
        z = d / (se * 1000) if se else math.inf
    elif kind == "sicc":
        d, u = (b["v"] / a["v"] - 1) * 100, "%"
        thr, med, high = cfg["sicc_shift_pct"], cfg["sicc_shift_pct_med"], cfg["sicc_shift_pct_high"]
        z = d / (se * 100) if se else math.inf
    elif kind == "dts":
        d, u = b["med"] - a["med"], "C"
        thr, med, high = cfg["dts_shift_c"], cfg["dts_shift_c_med"], cfg["dts_shift_c_high"]
        z = d / se if se else math.inf
    else:  # s2t: static multiplier, no sampling error
        d, u = (b["v"] / a["v"] - 1) * 100, "%"
        thr, med, high = cfg["s2t_shift_pct"], cfg["s2t_shift_pct"], cfg["s2t_shift_pct_high"]
        z = math.inf
    if abs(d) < thr or abs(z) < cfg["shift_z"]:
        return None
    sev = 3 if abs(d) >= high else 2 if abs(d) >= med else 1
    if kind == "vmin" and a.get("m") != b.get("m"):
        sev = max(1, sev - 1)   # compared a UPM fit against a median
    return d, u, z, sev


# ----------------------------------------------------------------------------- flags
def _flag(cat, typ, par, die, dom, where, p, val, unit, ref, n, sev, note="", key_extra="", **kw):
    f = {"c": cat, "t": typ, "par": par, "die": die, "d": dom, "w": where, "p": int(p), "v": _rd(val, 4), "u": unit,
         "rv": _rd(ref, 4) if isinstance(ref, (int, float)) else ref, "n": int(n), "s": sev, "nt": note,
         "k": f"{cat}|{typ}|{dom}|{where}{key_extra}"}
    f.update(kw)
    return f


def _dist_flags(rec, cat_par, die, dom, where, cfg, out):
    n, p = rec["n"], rec["p"]
    if rec.get("bm"):
        sev = 3 if rec["bs"] >= 0.25 and rec["bv"] <= 0.4 else 2
        out.append(_flag(4, "Bimodal", cat_par, die, dom, where, p, rec["bs"] * 100, "% minor mode",
                         f"modes at {rec['bl']} and {rec['bh']}", n, sev,
                         f"two modes at {rec['bl']} / {rec['bh']}; minor mode {rec['bs'] * 100:.0f}% of units; valley/peak {rec['bv']}"))
    if rec.get("sk") is not None and abs(rec["sk"]) >= cfg["skew_g1"] and abs(rec.get("as", 0)) >= cfg["skew_asym"]:
        out.append(_flag(4, "Skewed", cat_par, die, dom, where, p, rec["sk"], "g1", "", n, 2 if abs(rec["sk"]) >= 2 else 1,
                         f"skewness {rec['sk']:+.2f}; percentile asymmetry {rec['as']:+.2f} ({'long upper tail' if rec['sk'] > 0 else 'long lower tail'})"))
    if rec.get("htn", 0) >= cfg["tail_min_count"] and rec.get("ht", 0) >= cfg["tail_share"]:
        out.append(_flag(4, "Heavy tails", cat_par, die, dom, where, p, rec["ht"] * 100, "% outliers", "", n, 1,
                         f"{rec['htn']} units ({rec['ht'] * 100:.1f}%) beyond median +/- {cfg['tail_sigma']:g} robust sigma"))


def build_flags(vs, ds, ss, um, programs, vmin_json, dts_json, chain, cfg) -> list[dict]:
    out: list[dict] = []
    die = lambda d: die_of(d, vmin_json)  # noqa: E731
    mn = cfg["min_n"]

    # ---- Vmin
    by_dp: dict[tuple, list] = defaultdict(list)
    for r in vs:
        by_dp[(r["d"], r["p"])].append(r)
        if r["n"] >= mn:
            _dist_flags(r, "Vmin", die(r["d"]), r["d"], f"{r['f']:g} GHz", cfg, out)
    for (dom, p), rs in by_dp.items():
        rs = sorted(rs, key=lambda r: r["f"])
        cand = [r for r in rs if r.get("g") is not None and r["n"] >= mn]
        for sign, name in ((1, "Vmin above PreSi"), (-1, "Vmin below PreSi")):
            hit = [r for r in cand if sign * r["g"] >= cfg["vmin_gap_mv"]]
            if not hit:
                continue
            worst = max(hit, key=lambda r: abs(r["g"]))
            sev = 3 if abs(worst["g"]) >= 2 * cfg["vmin_gap_mv"] else 2
            lo, hi = hit[0]["f"], hit[-1]["f"]
            note = "; ".join(f"{r['f']:g} GHz {r['g']:+.0f} mV" for r in hit)
            out.append(_flag(1, name, "PreSi", die(dom), dom, "Vmin VF curve", p, worst["g"], "mV",
                             f"PreSi {worst['pr']} V @ {worst['f']:g} GHz", worst["n"], sev,
                             f"onset {lo:g} GHz, range {lo:g}-{hi:g} GHz ({len(hit)} of {len(cand)} frequencies); {note}; "
                             f"PreSi curve of domain {vmin_json[dom].get('presiToken', '?')}",
                             onset=lo, last=hi, nf=len(hit), nt_all=len(cand)))
    # ---- DTS
    present: dict[tuple, int] = defaultdict(int)
    for r in ds:
        present[(r["d"], r["p"])] += r["n"]
        if r["n"] < mn:
            continue
        dom = r["d"]
        where = f"{r['c']} {r['f']} GHz | {r['m']}"
        d0 = cfg["dts_target_c"]
        hot = r["med"] > d0 + cfg["dts_tol_c"]
        if hot:
            out.append(_flag(3, "DTS median above 100C", "DTS", die(dom), dom, where, r["p"], r["med"], "C", d0, r["n"],
                             3 if r["med"] >= cfg["dts_high_limit_c"] else 2,
                             f"median {r['med']:.1f} C, {r['a100']:.0f}% of units above 100 C, max {r['mx']:.1f} C"))
        elif r["med"] < d0 - cfg["dts_tol_c"]:
            out.append(_flag(3, "DTS median below 100C", "DTS", die(dom), dom, where, r["p"], r["med"], "C", d0, r["n"],
                             3 if r["med"] < cfg["dts_low_limit_c"] else 2,
                             f"median {r['med']:.1f} C vs the 100 C target; {r['a100']:.0f}% of units above 100 C"))
        if not hot and r["a110"] >= cfg["dts_above_limit_pct"]:
            out.append(_flag(3, "DTS above 110C limit", "DTS", die(dom), dom, where, r["p"], r["a110"], "% units", "> 110 C", r["n"],
                             2 if r["a110"] >= 25 else 1, f"{r['a110']:.0f}% of units above 110 C; max {r['mx']:.1f} C"))
        if r["iqr"] >= cfg["dts_wide_iqr_c"]:
            out.append(_flag(3, "DTS wide spread", "DTS", die(dom), dom, where, r["p"], r["iqr"], "C IQR", "", r["n"], 1,
                             f"inter-quartile range {r['iqr']:.1f} C"))
        _dist_flags(r, "DTS", die(dom), dom, where, cfg, out)
    # coverage: Vmin data for a domain and TP but no (or too few) DTS observations
    seen_vmin = {(r["d"], r["p"]): 0 for r in vs if r["n"] >= mn}
    for (dom, p) in seen_vmin:
        n_dts = present.get((dom, p), 0)
        if n_dts < mn:
            elsewhere = any(k[0] == dom and v >= mn for k, v in present.items())
            out.append(_flag(3, "DTS coverage missing", "DTS", die(dom), dom, "all corners", p, n_dts, "obs", "", n_dts, 2,
                             "Vmin data present, DTS observations " + ("missing for this TP (present in other TPs)" if elsewhere else "missing for the domain")))
    # ---- SICC / S2T
    for r in ss:
        if r["q"] == "SICC":
            if r["n"] >= mn:
                if r.get("rt") is not None and abs(r["rt"] - 1) * 100 >= cfg["sicc_gap_pct"]:
                    g = (r["rt"] - 1) * 100
                    out.append(_flag(1, "SICC above PreSi" if g > 0 else "SICC below PreSi", "PreSi", die(r["d"]), r["d"],
                                     f"SICC @ UPM target ({r['ms']})", r["p"], g, "%", f"PreSi V1 {r['pr']}", r["n"],
                                     3 if abs(g) >= 2.5 * cfg["sicc_gap_pct"] else 2,
                                     f"{r['v']} vs PreSi {r['pr']} ({g:+.1f}%)"))
                _dist_flags(r, "SICC", die(r["d"]), r["d"], f"SICC {r['k'].split('|')[-1]}", cfg, out)
        elif r["n"] >= mn and not r["st"] and (r["mx"] - r["mn"]) > cfg["s2t_static_tol"] * abs(r["v"]):
            spread = (r["mx"] - r["mn"]) / abs(r["v"]) * 100
            out.append(_flag(3, "S2T not static", "SICC", die(r["d"]), r["d"], "S2T multiplier", r["p"], spread, "% spread", "static",
                             r["n"], 3 if spread >= 1 else 2, f"S2T {r['mn']} - {r['mx']} (median {r['v']})"))
    # ---- UPM
    for r in um:
        if r["n"] >= mn and abs(r["med"] - r["tg"]) >= cfg["upm_tol"]:
            out.append(_flag(3, "UPM median off target", "UPM", r["d"] if r["d"] != "Cdie" else "CPU", r["d"], "UPM median", r["p"],
                             r["med"] - r["tg"], "UPM", f"target {r['tg']}", r["n"],
                             2 if abs(r["med"] - r["tg"]) >= 2 * cfg["upm_tol"] else 1,
                             f"median {r['med']:.4f} vs target {r['tg']}"))
    # ---- shifts between consecutive released TPs (the page recomputes these for the ticked TPs)
    out.extend(shift_flags(vs, ds, ss, chain, cfg))
    return out


def shift_flags(vs, ds, ss, chain, cfg) -> list[dict]:
    out = []
    rank = {p: i for i, p in enumerate(chain)}

    def pairs(rows, keyf):
        g = defaultdict(dict)
        for r in rows:
            if r["p"] in rank:
                g[keyf(r)][r["p"]] = r
        for k, byp in g.items():
            ps = sorted(byp, key=lambda p: rank[p])
            for a, b in zip(ps, ps[1:]):
                yield k, byp[a], byp[b]

    for k, a, b in pairs(vs, lambda r: (r["d"], r["f"])):
        s = shift_check(a, b, "vmin", cfg)
        if s:
            out.append(_flag(2, "Vmin shift", "Vmin", "", k[0], f"{k[1]:g} GHz", b["p"], s[0], s[1], a["v"], b["n"], s[3],
                             f"{a['v']} V -> {b['v']} V ({s[0]:+.1f} mV, {s[2]:.1f} sigma); N {a['n']} -> {b['n']}" +
                             ("; method differs (fit vs median)" if a["m"] != b["m"] else ""), p0=a["p"], dyn=1))
    for k, a, b in pairs([r for r in ss if r["q"] == "SICC"], lambda r: (r["d"], r["k"])):
        s = shift_check(a, b, "sicc", cfg)
        if s:
            out.append(_flag(2, "SICC shift", "SICC", "", k[0], f"SICC {k[1].split('|')[-1]}", b["p"], s[0], "%", a["v"], b["n"], s[3],
                             f"{a['v']} -> {b['v']} ({s[0]:+.1f}%, {s[2]:.1f} sigma)", p0=a["p"], dyn=1))
    for k, a, b in pairs([r for r in ss if r["q"] == "S2T"], lambda r: (r["d"],)):
        s = shift_check(a, b, "s2t", cfg)
        if s:
            out.append(_flag(2, "S2T shift", "SICC", "", k[0], "S2T multiplier", b["p"], s[0], "%", a["v"], b["n"], s[3],
                             f"S2T {a['v']} -> {b['v']} ({s[0]:+.2f}%)", p0=a["p"], dyn=1))
    for k, a, b in pairs(ds, lambda r: (r["d"], r["c"], r["f"], r["m"])):
        s = shift_check(a, b, "dts", cfg)
        if s:
            out.append(_flag(2, "DTS median shift", "DTS", "", k[0], f"{k[1]} {k[2]} GHz | {k[3]}", b["p"], s[0], "C", a["med"], b["n"],
                             s[3], f"median {a['med']:.1f} -> {b['med']:.1f} C ({s[0]:+.1f} C, {s[2]:.1f} sigma)", p0=a["p"], dyn=1))
    return out


def build_presi_flags(*, programs, vmin_json, sicc_json, linfit, weak_r2, chain, cfg=None, full=None) -> list[dict]:
    """Only the category-1 'PreSi gap' flags (Vmin / SICC vs PreSi) for the PreSi model embedded in vmin_json / sicc_json
    ('presi' / 'presiToken' of the domains, 'presi' of the SICC targetDefs).  Used for the models other than the default one."""
    cfg = {**CFG, **(cfg or {}), "dist_min_n": 10 ** 9}   # no distribution checks, those do not depend on the model
    vs = vmin_stats(vmin_json, linfit, weak_r2, cfg, full)
    ss = sicc_stats(sicc_json, linfit, cfg, full)
    flags = [f for f in build_flags(vs, [], ss, [], programs, vmin_json, {}, chain, cfg) if f["c"] == 1]
    for f in flags:
        if not f.get("die"):
            f["die"] = die_of(f["d"], vmin_json)
    return flags


def build_issues(*, programs, vmin_json, sicc_json, dts_json, overview_json, linfit, weak_r2, chain, cfg=None, full=None) -> dict:
    cfg = {**CFG, **(cfg or {})}
    vs = vmin_stats(vmin_json, linfit, weak_r2, cfg, full)
    ds = dts_stats(dts_json, cfg, full)
    ss = sicc_stats(sicc_json, linfit, cfg, full)
    um = upm_stats(overview_json, cfg, full)
    flags = build_flags(vs, ds, ss, um, programs, vmin_json, dts_json, chain, cfg)
    for f in flags:
        if not f.get("die"):
            f["die"] = die_of(f["d"], vmin_json)
    return {"cfg": cfg, "chain": chain, "vs": vs, "ds": ds, "ss": ss, "um": um, "flags": flags,
            "dies": {d: die_of(d, vmin_json) for d in set([r["d"] for r in vs] + [r["d"] for r in ds] + [r["d"] for r in ss])}}
