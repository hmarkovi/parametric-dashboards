"""Slide-6 'Parametric dashboard' tracking rows for every TP of the NVLAX Parametric report.

One row set per program (TP): Vmin at LFM / HFM / TFM per domain, SICC and CDYN (system @ref, V1) per domain, each with the
Pre-Si value, the UPM-normalised Post-Si value, the gap, the limiting module and the calculated total guardband (GB).

* Post-Si Vmin / SICC are the report's own statistics (`issues["vs"]` / `issues["ss"]`), so the table, the heat map and the
  flags always agree.  CDYN uses the same log-linear UPM fit as SICC (median when the fit is weak).
* GB = (FV_MODEL - carry-forward Vmin) x 1000 mV per unit / core / frequency, median per (domain, frequency).  It is only
  calculated where the FV_MODEL data exist (columns of the weekly file, or the locally back-filled `<TP>_fv_model.csv`
  sidecar); otherwise the cell stays blank - nothing is estimated.
* System CDYN comes from the weekly columns `VA-NA-*-CDYN_AT_REF_CLASSHOT` or, for TPs pulled before those columns existed,
  from the `<TP>_cdyn_atref.csv` sidecar.
* Cross-product (NVL family) programs have no Pre-Si reference: Pre-Si and Gap stay blank.

Pure functions; no import of the builder (it passes the few helpers it owns).
"""
from __future__ import annotations

import math
import os
import re
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

import issue_detectors

TOLERANCE = 0.10                  # slide-6 +/-10% rule (provisional)
HFM_TARGET_V = 0.65               # HFM = measured frequency whose raw median Vmin is nearest this voltage
EXTRAP_POINTS = 4                 # last curve points used for the slope above the curve end
VMIN_VALID = (0.2, 1.8)
FLOOR_SHEET = "Parametric_Dashboard"
FLOOR_LABEL = "Vmin floor @sense"
# Pre-Si workbook floor row (column C) -> Pre-Si VF curve token
FLOOR_TO_CURVE = {"Core": "CR", "Ring": "CCF", "ATOM": "AT", "IceAtomQuad": "SAAT", "GT": "GT", "QCLK": "SAQ", "CCLK": "SAC",
                  "NCLK": "SAN", "MEDIA": "SAME", "IPUPS": "SAPS", "IPUIS": "SAPIS", "DE": "SACD", "DPU_CLK": "SADPU"}
DOMAIN_ORDER = ["CR", "Atom", "Ring", "GT", "SA-Atom", "SAC", "SACD", "SADPU", "SAIOC", "SAME", "SAN", "SAPS", "SAQ"]   # SAVPU is not tracked
POWER_ORDER = ["CR", "Atom", "Ring", "GT", "SA-Atom", "NPU", "DE", "SACD", "SAC", "Media", "IPU", "SAPS", "SAQ", "SAN", "SAIOC"]
PAYLOAD_NAME = {"CR": "Core"}     # S2T domain names in the builder payload
# CDYN rows tracked: display domain -> (workbook CDYN V1 row, direct CDYN-at-ref tokens, UPM group)
CDYN_ROWS = {
    "CR": ("Core", ("IAA00", "IAA01", "IAA02", "IAA03"), "U1PU5"),
    "Atom": ("AtomQuad", ("ATA00", "ATA01", "ATA02", "ATA03"), "U1PU5"),
    "GT": ("GT", ("GT",), "U1PU4"),
    "SA-Atom": ("IceAtomQuad", ("LPATOMB",), "U1PU2"),
}
# FV_MODEL token (format with the FV core), model variant and core count per raw UPS domain.  Position p of the UPS vector
# is FV core (count - 1 - p).
CORE_FV_MAP = {
    "AT": ("ATA{core:02d}", "SSE", 4), "CR": ("IAA{core:02d}", "SSE", 4),
    "CCF": ("CCFA", "SSE", 1), "GT": ("GT", "GTVPG", 1),
    "SAAT": ("LPATOMB", "SSE", 1), "SAC": ("CCLK", "SSE", 1),
    "SACD": ("DE", "SSE", 1), "SAIOC": ("IOCCLK", "SSE", 1),
    "SAME": ("MEDIA", "SSE", 1), "SAN": ("NCLK", "SSE", 1),
    "SAPS": ("IPU", "SSE", 1), "SAQ": ("QCLK", "SSE", 1),
    "SADPU": ("NPU", "SSE", 1),
}
TRACKING_COL_RX = re.compile(r"^VA-NA-[A-Za-z0-9]+-(?:CDYN_(?:TESTER_)?AT_REF|FV_MODEL_FINAL\[[A-Za-z0-9_]*\])_CLASSHOT$")
CDYN_SIDE_RX = re.compile(r"^VA-NA-[A-Za-z0-9]+-CDYN_(?:TESTER_)?AT_REF_CLASSHOT$")
FV_SIDE_RX = re.compile(r"^VA-NA-[A-Za-z0-9]+-FV_MODEL_FINAL\[[A-Za-z0-9_]*\]_CLASSHOT$")
_LOCAL = Path(os.environ.get("NVLAX_TRACKING_SIDECARS", r"C:\Users\hmarkovi\Downloads\parametric-dashboards\local_backfill"))
SIDECARS = (("cdyn", _LOCAL / "cdyn_atref", "*_cdyn_atref.csv", CDYN_SIDE_RX),
            ("fv", _LOCAL / "fv_model", "*_fv_model.csv", FV_SIDE_RX))


def _r(x, nd=5):
    return None if x is None or not math.isfinite(x) else round(float(x), nd)


def _finite(series) -> np.ndarray:
    return pd.to_numeric(series, errors="coerce").to_numpy(dtype=float)


# --------------------------------------------------------------------------- sidecars
def merge_sidecars(frame: pd.DataFrame, side: pd.DataFrame) -> pd.DataFrame:
    """Frame plus sidecar columns.  A column present in both keeps the frame's non-empty cells and takes the sidecar for the rest
    (a weekly file that carries a column for recent units only must not hide the back-filled older units)."""
    frame = frame.reset_index(drop=True)
    side = side.reset_index(drop=True)
    shared = [c for c in side.columns if c in frame.columns]
    new = [c for c in side.columns if c not in frame.columns]
    if shared:
        frame = frame.copy()
        for c in shared:
            cur = frame[c]
            empty = cur.isna() | (cur.astype(str).str.strip() == "")
            frame[c] = cur.where(~empty, side[c])
    return pd.concat([frame, side[new]], axis=1) if new else frame


def fv_coverage(frame: pd.DataFrame, prog: np.ndarray, n_programs: int) -> dict[int, list[int]]:
    """{program: [units with FV_MODEL data, units]} from the final frame (sidecars included)."""
    cols = [c for c in frame.columns if FV_SIDE_RX.match(c)]
    if cols:
        sub = frame[cols]
        has = (sub.notna() & (sub.astype(str).apply(lambda s: s.str.strip()) != "")).any(axis=1).to_numpy()
    else:
        has = np.zeros(len(frame), dtype=bool)
    return {p: [int((has & (prog == p)).sum()), int((prog == p).sum())] for p in range(n_programs) if (prog == p).any()}


def attach_sidecars(frame: pd.DataFrame, vid_col: str, prog_col: str, sidecars=SIDECARS) -> tuple[pd.DataFrame, dict]:
    """Columns that exist only in a back-fill sidecar, aligned row by row with `frame` (key: Visual ID + program)."""
    keys = pd.DataFrame({"_vid": frame[vid_col].astype(str).str.strip().str.upper().to_numpy(),
                         "_prog": frame[prog_col].astype(str).str.strip().str.upper().to_numpy()})
    programs = set(keys["_prog"])
    out = pd.DataFrame(index=range(len(frame)))
    info = {"sidecarPrograms": {}}
    for kind, folder, pattern, rx in sidecars:
        files = sorted(Path(folder).glob(pattern)) if Path(folder).is_dir() else []
        parts = []
        for f in files:
            try:
                side = pd.read_csv(f, dtype=str, encoding="utf-8-sig", low_memory=False)
            except Exception:
                continue
            if "VISUAL_ID" not in side or "Program Name_CLASSHOT" not in side:
                continue
            side["_vid"] = side["VISUAL_ID"].astype(str).str.strip().str.upper()
            side["_prog"] = side["Program Name_CLASSHOT"].astype(str).str.strip().str.upper()
            side = side[side["_prog"].isin(programs)]
            cols = [c for c in side.columns if rx.match(c)]   # also columns the frame has: the sidecar fills their empty cells
            if side.empty or not cols:
                continue
            parts.append(side[["_vid", "_prog", *cols]])
            for p in side["_prog"].unique():
                info["sidecarPrograms"].setdefault(kind, []).append(p)
        if not parts:
            continue
        side = pd.concat(parts, ignore_index=True).drop_duplicates(["_vid", "_prog"])
        merged = keys.merge(side, how="left", on=["_vid", "_prog"])
        if len(merged) != len(keys):
            continue
        for c in merged.columns:
            if c not in ("_vid", "_prog") and c not in out:
                out[c] = merged[c].to_numpy()
    return out, info


# --------------------------------------------------------------------------- Pre-Si
def curves_of(vmin_json: dict, model_id: str) -> dict[str, list[tuple[float, float]]]:
    """Pre-Si VF curve per domain of the selected model, duplicate frequencies averaged."""
    out = {}
    for dom, d in vmin_json.items():
        pm = (d.get("presiBy") or {}).get(model_id)
        if not pm:
            continue
        by_f: dict[float, list[float]] = {}
        for f, v in pm["pts"]:
            by_f.setdefault(float(f), []).append(float(v))
        out[dom] = (pm["token"], [(f, sum(v) / len(v)) for f, v in sorted(by_f.items())])
    return out


def load_floors(path: Path, read_xlsx_rows) -> dict[str, float]:
    floors = {}
    try:
        for row in read_xlsx_rows(path, FLOOR_SHEET):
            if str(row.get("B", "")).strip() == FLOOR_LABEL and str(row.get("C", "")).strip() in FLOOR_TO_CURVE:
                floors[FLOOR_TO_CURVE[str(row["C"]).strip()]] = float(row["F"])
    except Exception:
        return {}
    return floors


def resolve_presi_vmin(pts: list[tuple[float, float]], freq: float, floor: float | None) -> tuple[float | None, str]:
    """Curve value (exact / interpolated / extrapolated above the curve end), truncated at 'Vmin floor @sense'.
    Below the curve start nothing is extrapolated: the Pre-Si value is the floor itself (method 'floor')."""
    if not pts:
        return None, "no_curve"
    if freq < pts[0][0] - 1e-9:
        return (floor, "floor") if floor is not None else (None, "no_curve")
    value, method = None, "no_curve"
    for f, v in pts:
        if abs(f - freq) <= 1e-9:
            value, method = v, "exact"
            break
    if value is None and freq > pts[-1][0]:
        tail = pts[-EXTRAP_POINTS:]
        slope = float(np.polyfit([p[0] for p in tail], [p[1] for p in tail], 1)[0]) if len(tail) > 1 else 0.0
        value, method = pts[-1][1] + slope * (freq - pts[-1][0]), "extrapolated"
    if value is None:
        for (fa, va), (fb, vb) in zip(pts, pts[1:]):
            if fa < freq < fb:
                value, method = va + (vb - va) * (freq - fa) / (fb - fa), "interpolated"
                break
    if value is not None and floor is not None and value < floor:
        return floor, "floor"
    return value, method


def gap_of(pre, post):
    if pre is None or post is None or pre <= 0 or post < 0:
        return None
    return (post - pre) / pre


# --------------------------------------------------------------------------- guardband
def parse_fv(value) -> dict[float, float]:
    """`freq^V%freq^V~...` -> {freq: V}; the -9999 sentinel is ignored and a frequency counts only when all segments agree."""
    if not isinstance(value, str) or not value.strip():
        return {}
    seen: dict[float, set] = {}
    for segment in value.split("~"):
        for pair in segment.split("%"):
            pair = pair.strip()
            if not pair:
                continue
            fields = pair.split("^")
            if len(fields) != 2:
                return {}
            try:
                freq, volt = float(fields[0]), float(fields[1])
            except ValueError:
                return {}
            if volt == -9999:
                continue
            if not (math.isfinite(freq) and math.isfinite(volt) and freq > 0 and volt > 0):
                return {}
            seen.setdefault(round(freq, 6), set()).add(fields[1].strip())
    return {f: float(next(iter(v))) for f, v in seen.items() if len(v) == 1}


def _fv_matrix(series: pd.Series, freqs: list[float]) -> np.ndarray:
    codes, uniq = pd.factorize(series.fillna("").astype(str).to_numpy())
    dicts = [parse_fv(u) for u in uniq]
    out = np.full((len(freqs), len(codes)), np.nan)
    for i, f in enumerate(freqs):
        vals = np.array([d.get(round(f, 6), np.nan) for d in dicts], float)
        out[i] = vals[codes]
    return out


def guardband(frame: pd.DataFrame, prog: np.ndarray, vmin_cols: list, resolve_domain) -> tuple[dict, set]:
    """{(program, domain, freq): (median GB mV, n)} and the set of programs with FV data."""
    by_tok: dict[str, list] = defaultdict(list)
    for col, _pu, tok, freq, core in vmin_cols:
        by_tok[tok].append((col, freq, core - 1))   # column suffix is 1-based; vector position p = suffix - 1
    acc: dict[tuple, list] = defaultdict(list)
    with_fv: set = set()
    for tok, items in by_tok.items():
        spec = CORE_FV_MAP.get(tok)
        if not spec:
            continue
        token_fmt, variant, ncore = spec
        disp = resolve_domain(tok)
        series: dict[tuple, np.ndarray] = {}
        for col, freq, core in items:
            y = _finite(frame[col])
            y = np.where((y > VMIN_VALID[0]) & (y < VMIN_VALID[1]), y, np.nan)
            key = (freq, core)
            series[key] = np.where(np.isfinite(series[key]), series[key], y) if key in series else y
        freqs = sorted({f for f, _ in series})
        for core in sorted({c for _, c in series}):
            if core >= ncore:
                continue
            fv_core = ncore - 1 - core
            name = token_fmt.format(core=fv_core) if "{core" in token_fmt else token_fmt
            fv_col = f"VA-NA-{name}-FV_MODEL_FINAL[{variant}]_CLASSHOT"
            if fv_col not in frame:
                continue
            Y = np.vstack([series.get((f, core), np.full(len(frame), np.nan)) for f in freqs])
            carried = np.fmax.accumulate(Y, axis=0)
            C = np.where(np.isfinite(Y), carried, np.nan)
            F = _fv_matrix(frame[fv_col], freqs)
            G = (F - C) * 1000.0
            for i, f in enumerate(freqs):
                ok = np.isfinite(G[i])
                if not ok.any():
                    continue
                for p in np.unique(prog[ok]):
                    sel = ok & (prog == p)
                    acc[(int(p), disp, f)].append(G[i][sel])
                    with_fv.add(int(p))
    return {k: (float(np.median(np.concatenate(v))), int(sum(len(a) for a in v))) for k, v in acc.items()}, with_fv


# --------------------------------------------------------------------------- CDYN
def normalise(y: np.ndarray, x, target, linfit, weak_r2) -> tuple[float, str, float | None]:
    """UPM-target value: log-linear fit like SICC; median when the UPM or the fit is unusable (R2 < weak R2).

    `y` holds every valid unit: the median fallback uses all of them.  `x` is the UPM inside the +-3 sigma window, so only the
    fit is restricted to units with a finite `x`."""
    if x is None or target is None:
        return float(np.median(y)), "m", None
    ok = np.isfinite(x) & np.isfinite(y) & (y > 0)
    fit = linfit(x[ok], np.log(y[ok]))
    if not fit:
        return float(np.median(y)), "m", None
    a, b, r2 = fit
    if np.isfinite(r2) and r2 < weak_r2:
        return float(np.median(y)), "m", float(r2)
    return float(math.exp(a * target + b)), "f", float(r2)


def cdyn_stats(frame, prog, programs, upm_series, model_rows, linfit, weak_r2, s2t_tol) -> list[dict]:
    by_model = {r["domain_source"].strip().casefold(): r for r in model_rows
                if r["parameter"] == "CDYN" and r["variant"].strip().upper() == "V1"}
    out = []
    for p in range(len(programs)):
        mask = prog == p
        if not mask.any():
            continue
        for disp, (model_row, tokens, pu) in CDYN_ROWS.items():
            up = upm_series.get(pu)
            xs, ys, ratios = [], [], []
            for tok in tokens:
                sys_col, tst_col = f"VA-NA-{tok}-CDYN_AT_REF_CLASSHOT", f"VA-NA-{tok}-CDYN_TESTER_AT_REF_CLASSHOT"
                if sys_col not in frame:
                    continue
                y = _finite(frame[sys_col])[mask]
                ok = np.isfinite(y) & (y > 0)
                ys.append(y[ok])
                xs.append(up["x"][mask][ok] if up else None)
                if tst_col in frame:
                    t = _finite(frame[tst_col])[mask]
                    both = ok & np.isfinite(t) & (t > 0)
                    ratios.append(y[both] / t[both])
            n = int(sum(len(a) for a in ys))
            if n == 0:
                continue
            y_all = np.concatenate(ys)
            x_all = np.concatenate(xs) if up and all(a is not None for a in xs) else None
            post, meth, r2 = normalise(y_all, x_all, up["target"] if up else None, linfit, weak_r2)
            row = by_model.get(model_row.casefold())
            pre = row.get("candidate_value") if row else None
            pre = float(pre) if pre is not None and math.isfinite(float(pre)) and float(pre) > 0 else None
            ratio = np.concatenate(ratios) if ratios else np.array([])
            rec = {"d": disp, "p": p, "n": n, "v": _r(post, 4), "med": _r(float(np.median(y_all)), 4), "m": meth,
                   "r2": _r(r2, 3), "pu": pu}
            if pre is not None:
                rec["pr"] = _r(pre, 4)
                rec["rt"] = _r(post / pre, 4)
            if len(ratio):
                rec["s2t"] = _r(float(np.median(ratio)), 4)
                rec["st"] = int(np.ptp(ratio) <= s2t_tol * abs(float(np.median(ratio))))
            out.append(rec)
    return out


def cdyn_flags(cs: list[dict], programs: list[dict], cfg: dict, presi_model: str) -> list[dict]:
    out = []
    for r in cs:
        if programs[r["p"]].get("cross") or r.get("rt") is None or r["n"] < cfg["min_n"]:
            continue
        g = (r["rt"] - 1) * 100
        if abs(g) < cfg["sicc_gap_pct"]:
            continue
        f = issue_detectors._flag(
            1, "CDYN above PreSi" if g > 0 else "CDYN below PreSi", "CDYN", issue_detectors.DIE_BY_PU.get(r["pu"], ""), r["d"],
            "CDYN @ UPM target (system_at_ref)", r["p"], g, "%", f"PreSi V1 {r['pr']}", r["n"],
            3 if abs(g) >= 2.5 * cfg["sicc_gap_pct"] else 2, f"{r['v']} vs PreSi {r['pr']} ({g:+.1f}%)")
        if presi_model:
            f["m"] = presi_model
        out.append(f)
    return out


# --------------------------------------------------------------------------- limiter / corner labels
def top_limiter(ilas: dict, program: int, domain: str, freq: float) -> str:
    counts: dict[str, int] = defaultdict(int)
    cells = ilas.get("cells", [])
    for row in ilas.get("rows", []):
        if len(row) < 6 or row[4] != program:
            continue
        cell = row[0]
        if not isinstance(cell, int) or not 0 <= cell < len(cells):
            continue
        detail = cells[cell]
        if len(detail) < 3 or ilas["doms"][detail[0]] != domain or abs(float(detail[2]) - freq) > 1e-9:
            continue
        mod = row[1]
        if isinstance(mod, int) and 0 <= mod < len(ilas.get("mods", [])):
            counts[ilas["mods"][mod]] += row[5]
    return max(counts, key=counts.get) if counts else ""


def flow_label(release: dict | None, tokens: list[str], freq: float, all_freqs: list[float]) -> str:
    """Release flow label (F1, F4 ...) of a frequency; the position in the measured list when the release is unknown."""
    flows = (release or {}).get("freqs", {})
    for tok in tokens:
        labels = [name for name, fs in flows.get(tok, {}).items() if name != "FMIN" and any(abs(float(x) - freq) <= 1e-9 for x in fs)]
        if labels:
            return min(labels, key=lambda x: int(x[1:]) if x.startswith("F") and x[1:].isdigit() else 999)
    return f"F{all_freqs.index(freq) + 1}"


def pick_corners(recs: list[dict]) -> dict[str, dict]:
    """LFM lowest measured frequency, TFM highest, HFM the one whose raw median Vmin is nearest 0.65 V (tie: higher frequency)."""
    recs = sorted(recs, key=lambda r: r["f"])
    hfm = min(recs, key=lambda r: (abs(r["med"] - HFM_TARGET_V), -r["f"]))
    return {"LFM": recs[0], "HFM": hfm, "TFM": recs[-1]}


# --------------------------------------------------------------------------- main entry
def build(*, frame: pd.DataFrame, prog: np.ndarray, vid_col: str, prog_col: str, programs: list[dict], vmin_cols: list,
          vmin_json: dict, sicc_json: dict, ilas_json: dict, issues: dict, upm_series: dict, presi_models: list[dict],
          presi_default: str, model_paths: dict, resolve_domain, linfit, weak_r2: float, s2t_tol: float, read_xlsx_rows,
          read_model, load_release) -> dict:
    """Tracking rows for every program plus the CDYN statistics / flags.  `frame` / `prog` / `upm_series[*]["x"]` must be aligned."""
    side, info = attach_sidecars(frame, vid_col, prog_col)
    if len(side.columns):
        frame = merge_sidecars(frame, side)
    fv_cov = fv_coverage(frame, prog, len(programs))
    pm = next((m for m in presi_models if m["id"] == presi_default), None)
    model_rows, floors = [], {}
    path = model_paths.get(presi_default)
    if pm and pm.get("kind") == "workbook" and path:
        try:
            model_rows = read_model(path)
        except Exception:
            model_rows = []
        floors = load_floors(path, read_xlsx_rows)
    curves = curves_of(vmin_json, presi_default) if pm else {}
    gb, with_fv = guardband(frame, prog, vmin_cols, resolve_domain)
    cs = cdyn_stats(frame, prog, programs, upm_series, model_rows, linfit, weak_r2, s2t_tol)
    flags = cdyn_flags(cs, programs, issues["cfg"], presi_default)
    s2t_by = {(x["p"], x["dom"]): x.get("med") for x in sicc_json.get("s2tDom", [])}
    cdyn_by = {(r["p"], r["d"]): r for r in cs}
    rows: list[dict] = []
    for p, program in enumerate(programs):
        cross = bool(program.get("cross"))
        release = None
        try:
            release = load_release(program["name"])
        except Exception:
            release = None
        for disp in DOMAIN_ORDER:
            recs = [r for r in issues["vs"] if r["p"] == p and r["d"] == disp]
            if not recs or disp not in vmin_json:
                continue
            all_freqs = sorted({r["f"] for r in recs})
            tokens = vmin_json[disp].get("tokens", [])
            token, pts = curves.get(disp, (None, []))
            for corner, rec in pick_corners(recs).items():
                pre, pre_m = (None, "") if cross or not pts else resolve_presi_vmin(pts, rec["f"], floors.get(token))
                g = gb.get((p, disp, rec["f"]))
                rows.append({"p": p, "s": "Vmin", "d": disp, "c": corner, "fl": flow_label(release, tokens, rec["f"], all_freqs),
                             "f": rec["f"], "pre": _r(pre, 5), "pm": pre_m, "post": rec["v"], "pom": rec.get("m", "m"),
                             "gap": _r(gap_of(pre, rec["v"]), 5), "gmv": _r((rec["v"] - pre) * 1000, 1) if pre is not None else None,
                             "gb": _r(g[0], 1) if g else None, "lim": top_limiter(ilas_json, p, disp, rec["f"]), "n": rec["n"]})
        seen = set()
        for it in issues["ss"]:
            if (it["p"] != p or it.get("q") != "SICC" or it.get("ms") != "system_at_ref" or
                    "SRAM" in str(it.get("k", "")).upper() or it["d"] not in POWER_ORDER or it["d"] in seen):
                continue
            seen.add(it["d"])
            pre = None if cross else it.get("pr")
            rows.append({"p": p, "s": "SICC", "d": it["d"], "pre": _r(pre, 5), "pm": "model" if pre is not None else "",
                         "post": it["v"], "pom": "f" if it.get("r2") is not None else "m", "gap": _r(gap_of(pre, it["v"]), 5),
                         "s2t": _r(s2t_by.get((p, PAYLOAD_NAME.get(it["d"], it["d"]))), 5), "n": it["n"]})
        for disp in CDYN_ROWS:
            r = cdyn_by.get((p, disp))
            if not r:
                continue
            pre = None if cross else r.get("pr")
            if pre is None:
                continue  # No CDYN Pre-Si target in the latest source CSV: omit, do not show a blank comparison row.
            rows.append({"p": p, "s": "CDYN", "d": disp, "pre": _r(pre, 5), "pm": "model" if pre is not None else "",
                         "post": r["v"], "pom": r["m"], "gap": _r(gap_of(pre, r["v"]), 5), "s2t": r.get("s2t"), "n": r["n"]})
    return {"rows": rows, "cs": cs, "flags": flags,
            "info": {"tolerance": TOLERANCE, "gbPrograms": sorted(with_fv), "gbSidecars": info.get("sidecarPrograms", {}),
                     "gbCoverage": {str(p): v for p, v in fv_cov.items()},
                     "preSiModel": presi_default, "floors": len(floors)}}
