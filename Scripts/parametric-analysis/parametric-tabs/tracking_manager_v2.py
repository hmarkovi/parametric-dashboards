"""Manager tracking dashboard v2 for one exact TP: slide-6 layout, one view, local dry run.

Reads (never writes) the validated 25M10 dry-run table, the source-cohort builder payload, the Pre-Si
workbook, the weekly source CSV and the locally back-filled system CDYN sidecar. All Post-Si values come
from the same UPM-normalised statistics as the NVLAX Parametric report; CDYN is normalised with the same
log-linear UPM fit as SICC (median when the fit is weak, like Vmin). Nothing here touches POR data, the
published HTML, the history or the live site.
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import math
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

import build_parametric_tabs as dashboard
import tracking_25m_dry_run as prior
import tracking_manager_review as manager
import tracking_visual_review as v1
from tracking_rollup_preview import file_hash

LOCAL = Path(r"C:\Users\hmarkovi\Downloads\parametric-dashboards\local_review")
OUTPUT = LOCAL / "25m10_visual_review_v2_r2"
REFRESHED_REPORT = LOCAL / "25m10_cohort_refresh_20261217" / "NVLAX62A0H25M1_parametric_tabs.html"
SIDECAR = Path(r"C:\Users\hmarkovi\Downloads\parametric-dashboards\local_backfill\cdyn_atref\NVLAX62A0H25M1_cdyn_atref.csv")
TOLERANCE = 0.10  # provisional slide-6 +/-10% rule
DOMAIN_ORDER = ["CR", "Atom", "Ring", "GT", "SA-Atom", "SAC", "SACD", "SADPU", "SAIOC", "SAME", "SAN", "SAPS", "SAQ", "SAVPU"]
POWER_ORDER = ["CR", "Atom", "Ring", "GT", "SA-Atom", "NPU", "DE", "SACD", "SAC", "Media", "IPU", "SAPS", "SAQ", "SAN", "SAIOC"]
PAYLOAD_NAME = {"CR": "Core"}  # S2T domain names in the builder payload
CDYN_DISPLAY = {"Core": "CR", "SACD": "DE"}  # CDYN_MODEL_ROWS key -> table domain
DOMAIN_PU = {"CR": "U1PU5", "Atom": "U1PU5", "Ring": "U1PU5", "GT": "U1PU4"}  # every other domain: HUB / SA (U1PU2)
EXTRAP_POINTS = 4  # last curve points used for the slope above the curve end
FLOOR_SHEET = "Parametric_Dashboard"
FLOOR_LABEL = "Vmin floor @sense"
# Pre-Si workbook floor row (column C) -> Pre-Si VF curve token
FLOOR_TO_CURVE = {"Core": "CR", "Ring": "CCF", "ATOM": "AT", "IceAtomQuad": "SAAT", "GT": "GT", "QCLK": "SAQ", "CCLK": "SAC",
                  "NCLK": "SAN", "MEDIA": "SAME", "IPUPS": "SAPS", "IPUIS": "SAPIS", "DE": "SACD", "DPU_CLK": "SADPU"}


# --------------------------------------------------------------------------- Pre-Si Vmin
def load_curves(model: Path) -> dict[str, list[tuple[float, float]]]:
    """All dense VF blocks of the workbook, sorted by frequency, duplicate frequencies averaged (GT droops removed first)."""
    curves = {}
    for token, points in dashboard.read_presi_vf_blocks(model).items():
        if token == "GT":
            points = dashboard.drop_droops(points)
        by_freq: dict[float, list[float]] = {}
        for freq, volt in points:
            by_freq.setdefault(freq, []).append(volt)
        curves[token] = [(f, sum(v) / len(v)) for f, v in sorted(by_freq.items())]
    return curves


def load_floors(model: Path) -> dict[str, float]:
    """'Vmin floor @sense' rows of the workbook Parametric_Dashboard tab (typical column), keyed by VF curve token."""
    floors = {}
    for row in dashboard.read_xlsx_rows(model, FLOOR_SHEET):
        if str(row.get("B", "")).strip() == FLOOR_LABEL and str(row.get("C", "")).strip() in FLOOR_TO_CURVE:
            floors[FLOOR_TO_CURVE[str(row["C"]).strip()]] = float(row["F"])
    missing = set(FLOOR_TO_CURVE.values()) - set(floors)
    if missing:
        raise ValueError(f"'{FLOOR_LABEL}' missing in the Pre-Si workbook for: {sorted(missing)}")
    return floors


def resolve_presi_vmin(curves: dict, post_token: str, freq: float, floors: dict) -> tuple[float | None, str]:
    """Curve value (exact / interpolated / extrapolated above the curve end), truncated at 'Vmin floor @sense'.

    Below the curve start nothing is extrapolated: the Pre-Si value is the floor itself (method 'floor').
    """
    token = dashboard.POSTSI_TO_PRESI.get(post_token)
    pts = curves.get(token) if token else None
    if not pts:
        return None, "no_curve"
    floor = floors.get(token)
    if freq < pts[0][0] - 1e-9:
        return (floor, "floor") if floor is not None else (None, "no_curve")
    value, method = None, "no_curve"
    for f, v in pts:
        if abs(f - freq) <= 1e-9:
            value, method = v, "exact"
            break
    if value is None and freq > pts[-1][0]:
        tail = pts[-EXTRAP_POINTS:]
        slope = float(np.polyfit([p[0] for p in tail], [p[1] for p in tail], 1)[0])
        value, method = pts[-1][1] + slope * (freq - pts[-1][0]), "extrapolated"
    if value is None:
        for (fa, va), (fb, vb) in zip(pts, pts[1:]):
            if fa < freq < fb:
                value, method = va + (vb - va) * (freq - fa) / (fb - fa), "interpolated"
                break
    if value is not None and floor is not None and value < floor:
        return floor, "floor"
    return value, method


def gap_of(pre: float | None, post: float | None) -> float | None:
    if pre is None or post is None or pre <= 0 or post < 0:
        return None
    return (post - pre) / pre


# --------------------------------------------------------------------------- CDYN
def numeric(series: pd.Series) -> np.ndarray:
    return pd.to_numeric(series, errors="coerce").to_numpy(dtype=float)


def upm_x(frame: pd.DataFrame, pu: str) -> tuple[np.ndarray | None, float | None, str | None]:
    """Normalised UPM per unit with the builder's +/-3 sigma outlier window (same rule as the report)."""
    rule = dashboard.UPM_RULES[pu]
    col = rule["candidates"][0]
    if col not in frame:
        return None, None, None
    raw = numeric(frame[col])
    x = raw / rule["divisor"] if rule["divisor"] else raw
    ok = np.isfinite(x)
    if not ok.any():
        return None, None, col
    med, sd = float(np.median(x[ok])), float(np.std(x[ok]))
    keep = ok & (x >= med - dashboard.UPM_SIGMA * sd) & (x <= med + dashboard.UPM_SIGMA * sd)
    return np.where(keep, x, np.nan), rule["target"], col


def normalise(y: np.ndarray, x: np.ndarray | None, target: float | None) -> tuple[float, str, float | None]:
    """UPM-target value: log-linear fit like SICC; median when the UPM or the fit is unusable (R2 < WEAK_R2)."""
    if x is None or target is None:
        return float(np.median(y)), "median (UPM unavailable)", None
    ok = np.isfinite(x) & np.isfinite(y) & (y > 0)
    fit = dashboard.linfit(x[ok], np.log(y[ok]))
    if not fit:
        return float(np.median(y)), "median (too few points)", None
    a, b, r2 = fit
    if np.isfinite(r2) and r2 < dashboard.WEAK_R2:
        return float(np.median(y[ok])), f"median (weak R2 {r2:.2f})", float(r2)
    return float(math.exp(a * target + b)), "UPM fit", float(r2)


def load_frame(source: Path, program: str, sidecar: Path) -> tuple[pd.DataFrame, dict]:
    header = list(pd.read_csv(source, nrows=0).columns)
    upm_cols = [r["candidates"][0] for r in dashboard.UPM_RULES.values()]
    bin_col = next((c for c in manager.BIN_COLS if c in header), None)
    func_col = next((c for c in manager.FUNC_BIN_COLS if c in header), None)
    flag_col = next((c for c in manager.BIN14_COLS if c in header), None)
    tester = [c for c in header if manager.CDYN_COL_RX.fullmatch(c)]
    need = ["VISUAL_ID", "LOTFROMFS", "Program Name_CLASSHOT", *upm_cols, *tester, *[c for c in (bin_col, func_col, flag_col) if c]]
    frame = pd.read_csv(source, usecols=[c for c in dict.fromkeys(need) if c in header], dtype=str, low_memory=False)
    frame = frame[frame["Program Name_CLASSHOT"].str.strip() == program].reset_index(drop=True)
    frame = frame[~dashboard.bin14_mask(frame, bin_col, func_col, flag_col)].reset_index(drop=True)
    frame["_vid"] = frame["VISUAL_ID"].str.strip().str.upper()
    frame["_lot"] = frame["LOTFROMFS"].str.strip().str.upper()
    side = pd.read_csv(sidecar, dtype=str, encoding="utf-8-sig")
    side["_vid"] = side["VISUAL_ID"].str.strip().str.upper()
    side["_lot"] = side["LOTFROMFS"].str.strip().str.upper()
    sys_cols = [c for c in side.columns if c.endswith("CDYN_AT_REF_CLASSHOT") and "TESTER" not in c]
    side_tst = [c for c in side.columns if "CDYN_TESTER_AT_REF_CLASSHOT" in c]
    side = side.drop_duplicates(["_vid", "_lot"])[["_vid", "_lot", *sys_cols, *side_tst]]
    side = side.rename(columns={c: c + "|sidecar" for c in side_tst})
    merged = frame.merge(side, on=["_vid", "_lot"], how="left")
    # sanity: the sidecar's tester value must equal the weekly tester value for the same unit
    diffs = []
    for c in side_tst:
        if c in merged:
            a, b = numeric(merged[c]), numeric(merged[c + "|sidecar"])
            ok = np.isfinite(a) & np.isfinite(b) & (a > 0)
            if ok.any():
                diffs.append(float(np.max(np.abs(a[ok] - b[ok]) / a[ok])))
    info = {"analysis_units": len(frame), "units_with_system_cdyn": int(merged[sys_cols[0]].notna().sum()) if sys_cols else 0,
            "system_columns": len(sys_cols), "max_tester_mismatch_vs_weekly": max(diffs) if diffs else None}
    return merged, info


def build_cdyn(frame: pd.DataFrame, model_rows: list[dict]) -> tuple[list[dict], list[dict]]:
    by_model = {r["domain_source"].strip().casefold(): r for r in model_rows
                if r["parameter"] == "CDYN" and r["variant"].strip().upper() == "V1"}
    rows, notes = [], []
    for key, (model_row, tokens) in manager.CDYN_MODEL_ROWS.items():
        domain = CDYN_DISPLAY.get(key, key)
        pu = DOMAIN_PU.get(domain, "U1PU2")
        x, target, col = upm_x(frame, pu)
        ys, xs, ratios, n_units = [], [], [], 0
        for tok in tokens:
            sys_col = f"VA-NA-{tok}-CDYN_AT_REF_CLASSHOT"
            tst_col = f"VA-NA-{tok}-CDYN_TESTER_AT_REF_CLASSHOT"
            if sys_col not in frame:
                continue
            y = numeric(frame[sys_col])
            ok = np.isfinite(y) & (y > 0)
            ys.append(y[ok])
            xs.append(x[ok] if x is not None else None)
            n_units = max(n_units, int(ok.sum()))
            if tst_col in frame:
                t = numeric(frame[tst_col])
                both = ok & np.isfinite(t) & (t > 0)
                ratios.append(y[both] / t[both])
        pre_row = by_model.get(model_row.casefold())
        pre = prior_float(pre_row.get("candidate_value")) if pre_row else None
        if not ys or sum(len(a) for a in ys) == 0:
            rows.append({"section": "CDYN", "domain": domain, "pre": pre, "pre_method": "model" if pre is not None else "blank",
                         "post": None, "post_method": "no system CDYN data", "s2t": None, "n": 0})
            continue
        y_all = np.concatenate(ys)
        x_all = np.concatenate(xs) if all(a is not None for a in xs) else None
        post, method, r2 = normalise(y_all, x_all, target)
        ratio = np.concatenate(ratios) if ratios else np.array([])
        rows.append({"section": "CDYN", "domain": domain, "pre": pre, "pre_method": "model" if pre is not None else "blank",
                     "post": post, "post_method": method, "r2": r2, "n": int(len(y_all)),
                     "s2t": float(np.median(ratio)) if len(ratio) else None,
                     "s2t_static": bool(len(ratio) and np.ptp(ratio) <= dashboard.S2T_STATIC_TOL * abs(np.median(ratio))),
                     "median": float(np.median(y_all)), "upm_column": col, "upm_target": target})
    return rows, notes


def prior_float(value) -> float | None:
    try:
        f = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) and f > 0 else None


# --------------------------------------------------------------------------- table model
def build_rows(input_dir: Path, payload: dict, program_index: int, curves: dict, floors: dict, cdyn_rows: list[dict]) -> list[dict]:
    with (input_dir / "tracking_table_25M10_manager_preview.csv").open(encoding="utf-8-sig", newline="") as fh:
        original = list(csv.DictReader(fh))
    vs = {(r["d"], round(float(r["f"]), 6)): r for r in payload["issues"]["vs"] if r["p"] == program_index}
    out: list[dict] = []
    token_of = v1.DOMAIN_TOKEN
    for r in original:
        if r["Parameter"] != "Vmin":
            continue
        m = v1.FREQ_RX.fullmatch(r["Description"])
        if not m:
            raise ValueError("Unexpected Vmin description")
        freq, corner, flow = float(m.group(1)), m.group(2), m.group(3)
        domain = r["Domain"]
        stat = vs.get((domain, round(freq, 6)))
        if stat is not None:
            post, post_method = float(stat["v"]), "UPM fit" if stat.get("m") == "f" else "median (weak fit / no UPM)"
        else:
            post, post_method = prior_float(r["Post-Si actual"]), "median, not UPM-normalised (no report statistic)"
        pre, pre_method = resolve_presi_vmin(curves, token_of.get(domain, domain), freq, floors)
        out.append({"section": "Vmin", "domain": domain, "desc": f"{freq:g}G {corner} [V]", "flow": flow, "freq": freq, "corner": corner,
                    "pre": pre, "pre_method": pre_method, "post": post, "post_method": post_method,
                    "limiter": "" if r["Limiting module"] in ("", "N/A") else r["Limiting module"],
                    "gb": _gb(r["Total guardband [mV]"]), "s2t": None})
    s2t = {x["dom"]: x for x in payload["sicc"]["s2tDom"] if x["p"] == program_index}
    for item in payload["issues"]["ss"]:
        if item["p"] != program_index or item.get("ms") != "system_at_ref" or not item.get("d"):
            continue
        dom = item["d"]
        if dom not in POWER_ORDER:
            continue
        pre = prior_float(item.get("pr"))
        out.append({"section": "SICC", "domain": dom, "desc": "System @ref, V1 [A]", "pre": pre,
                    "pre_method": "model" if pre is not None else "blank", "post": float(item["v"]),
                    "post_method": "UPM fit" if item.get("r2") is not None else "median", "limiter": "", "gb": None,
                    "s2t": (s2t.get(PAYLOAD_NAME.get(dom, dom)) or {}).get("med")})
    for c in cdyn_rows:
        if c.get("pre") is None:
            continue  # CDYN comparison is included only when present in the latest PreSi CSV.
        out.append({**c, "desc": "System @ref, V1 [nF]", "limiter": "", "gb": None})
    for r in out:
        r["gap"] = gap_of(r.get("pre"), r.get("post"))
        r["gap_mv"] = (r["post"] - r["pre"]) * 1000 if r["section"] == "Vmin" and r.get("gap") is not None else None
        r["socket"] = "Class"
    return out


def _gb(text: str) -> float | None:
    try:
        return float(str(text).strip())
    except ValueError:
        return None


# --------------------------------------------------------------------------- HTML
def num(value, digits: int) -> str:
    if value is None:
        return ""
    return f"{value:.{digits}f}".rstrip("0").rstrip(".") if abs(value) < 100 else f"{value:.1f}"


def gap_cell(row: dict) -> str:
    g = row.get("gap")
    if g is None:
        return "<td class='gap'></td>"
    state = "hi" if g > TOLERANCE else "lo" if g < -TOLERANCE else "ok"
    half = min(abs(g) / 0.25, 1.0) * 50
    pos = f"left:50%;width:{half:.1f}%" if g >= 0 else f"right:50%;width:{half:.1f}%"
    text = f"{g * 100:+.1f}%"
    mv = f" <small>{row['gap_mv']:+.0f} mV</small>" if row.get("gap_mv") is not None else ""
    return (f"<td class='gap {state}'><span class='track'><i class='bar' style='{pos}'></i></span>"
            f"<b>{text}</b>{mv}</td>")


def pre_cell(row: dict) -> str:
    method = row["pre_method"]
    if row["pre"] is None:
        label = "Pre-Si blank" if method == "blank" else "No Pre-Si"
        return f"<td class='n pre none'>{label}</td>"
    d = 4 if row["section"] == "Vmin" else 3
    mark = {"floor": "<sup title='Truncated at the Pre-Si Vmin floor @sense (no extrapolation below the curve)'>fl</sup>",
            "extrapolated": "<sup title='Above the Pre-Si curve end: linear extension of the last curve segment'>ex</sup>"}.get(method, "")
    cls = " est" if method in ("floor", "extrapolated") else ""
    return f"<td class='n pre{cls}'>{num(row['pre'], d)}{mark}</td>"


def post_cell(row: dict) -> str:
    if row["post"] is None:
        return "<td class='n post none'>No data</td>"
    d = 4 if row["section"] == "Vmin" else 3
    return f"<td class='n post' title='{html.escape(row['post_method'])}'>{num(row['post'], d)}</td>"


def render_html(rows: list[dict], meta: dict) -> str:
    esc = html.escape
    counts = Counter()
    for r in rows:
        g = r.get("gap")
        counts["none" if g is None else "hi" if g > TOLERANCE else "lo" if g < -TOLERANCE else "ok"] += 1
    def manual(key: str) -> str:
        k = esc(key, quote=True)
        return (f"<td class='txt'><input class='note' data-k='{k}' data-f='next' aria-label='Next steps'></td>"
                f"<td class='txt'><input class='note' data-k='{k}' data-f='help' aria-label='Help needed'></td>")

    left = []
    vmin = [r for r in rows if r["section"] == "Vmin"]
    for dom in DOMAIN_ORDER:
        group = [r for r in vmin if r["domain"] == dom]
        for i, r in enumerate(group):
            first = " first" if i == 0 else ""
            dom_cell = f"<td class='dom' rowspan='{len(group)}'>{esc(dom)}</td>" if i == 0 else ""
            left.append(f"<tr class='r{first}'>{dom_cell}<td class='desc'>{esc(r['desc'])}</td><td class='soc'>Class</td>"
                        f"{pre_cell(r)}{post_cell(r)}{gap_cell(r)}<td class='n gb'>{num(r['gb'], 1)}</td>"
                        f"<td class='lim'>{esc(r['limiter'])}</td>{manual(f'Vmin|{dom}|{r['corner']}')}</tr>")
    right = []
    for section, title in (("SICC", "SICC &middot; leakage, system @ref, V1 [A]"), ("CDYN", "CDYN &middot; capacitance, system @ref, V1 [nF]")):
        right.append(f"<tr class='grp'><td colspan='8'>{title}</td></tr>")
        part = {r["domain"]: r for r in rows if r["section"] == section}
        for dom in POWER_ORDER:
            r = part.get(dom)
            if r is None:
                continue
            s2t = "" if r.get("s2t") is None else f"{r['s2t']:.4g}"
            right.append(f"<tr class='r first'><td class='dom'>{esc(dom)}</td><td class='soc'>Class</td>{pre_cell(r)}{post_cell(r)}"
                         f"{gap_cell(r)}<td class='n s2t'>{s2t}</td>{manual(f'{section}|{dom}')}</tr>")
    head_v = ("<tr><th>Domain</th><th>Description</th><th>Socket</th><th>Pre-Si</th><th>Post-Si</th><th>Gap vs Pre-Si</th>"
              "<th>Total GB [mV]</th><th>Limiting module</th><th>Next steps</th><th>Help needed</th></tr>")
    head_p = ("<tr><th>Domain</th><th>Socket</th><th>Pre-Si</th><th>Post-Si</th><th>Gap vs Pre-Si</th><th title='System at ref / tester at ref'>S2T</th>"
              "<th>Next steps</th><th>Help needed</th></tr>")
    summary = (f"<b>{len(rows)}</b> parameters &middot; <span class='hi'>{counts['hi']} above +10%</span> &middot; "
               f"<span class='ok'>{counts['ok']} within &plusmn;10%</span> &middot; <span class='lo'>{counts['lo']} below &minus;10%</span> &middot; "
               f"<span class='none'>{counts['none']} not comparable (no Pre-Si)</span>")
    return PAGE.format(program=esc(meta["program"]), model=esc(meta["model_id"]), summary=summary, head_v=head_v, head_p=head_p,
                       body_v="".join(left), body_p="".join(right), stamp=esc(meta["stamp"]), script=NOTES_SCRIPT)


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>NVLAX {program} | Parametric dashboard</title>
<style>
:root{{--rh:clamp(17px,calc((100vh - 150px) / 45),24px);--red:#e00000;--blue:#1f77b4;--line:#ccd5e1;--head:#eef2f7;--group:#dfe8f4;--muted:#8393a8}}
*{{box-sizing:border-box}}
body{{margin:0;background:#f5f7fa;color:#1d2733;font:12px/1.25 "Segoe UI",Arial,sans-serif}}
header{{background:#0b3a6f;color:#fff;padding:8px 16px;display:flex;align-items:baseline;gap:16px;flex-wrap:wrap}}
header h1{{margin:0;font-size:15px;font-weight:600}}header span{{font-size:11px;opacity:.85}}
.bar2{{display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap;padding:6px 16px;background:#fff;border-bottom:1px solid var(--line);font-size:11px}}
.bar2 .hi{{color:var(--red);font-weight:600}}.bar2 .lo{{color:var(--blue);font-weight:600}}.bar2 .ok{{color:#1d2733}}.bar2 .none{{color:var(--muted)}}
.legend span{{margin-right:14px;white-space:nowrap}}.legend i{{display:inline-block;width:14px;height:7px;vertical-align:middle;margin-right:4px}}
main{{display:grid;grid-template-columns:minmax(0,1.38fr) minmax(0,1fr);gap:12px;padding:10px 16px 14px;align-items:start}}
@media (max-width:1500px){{main{{grid-template-columns:minmax(0,1fr)}}}}
.panel{{overflow-x:auto;background:#fff;border:1px solid var(--line)}}
table{{border-collapse:collapse;width:100%}}
th{{position:sticky;top:0;background:var(--head);border:1px solid var(--line);padding:3px 7px;text-align:left;font-weight:600;white-space:nowrap;z-index:1}}
td{{border:1px solid var(--line);padding:0 7px;height:var(--rh);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:180px}}
tr.first td{{border-top:2px solid #b9c6d8}}
td.dom{{font-weight:600;background:#fafbfd}}td.desc,td.soc{{color:#4b5b6e}}td.n{{text-align:right;font-variant-numeric:tabular-nums}}
td.none{{color:var(--muted);background:repeating-linear-gradient(135deg,#fff 0 4px,#eef1f5 4px 8px);text-align:center;font-size:11px}}
td.est{{font-style:italic;color:#a15c00}}sup{{font-size:8px;margin-left:1px;font-style:normal}}
td.post{{font-weight:600}}td.lim{{color:#4b5b6e;max-width:150px}}td.txt{{width:150px;min-width:150px;padding:0}}td.s2t{{color:#4b5b6e}}
input.note{{display:block;width:100%;height:calc(var(--rh) - 1px);border:0;background:transparent;padding:0 6px;font:inherit;color:#1d2733;outline:none}}
input.note:hover{{background:#f3f7fc}}input.note:focus{{background:#fff8dc;box-shadow:inset 0 0 0 1px #d9a400}}input.note.filled{{background:#fffbea}}
.tools{{display:inline-flex;gap:8px;align-items:center;margin-left:6px}}.tools button{{font:inherit;padding:1px 8px;border:1px solid var(--line);background:#fff;cursor:pointer}}.tools button:hover{{background:var(--head)}}#st{{color:var(--muted)}}
tr.grp td{{background:var(--group);font-weight:600;height:calc(var(--rh) + 2px);border-top:2px solid #b9c6d8}}
td.gap{{position:relative;min-width:150px;width:150px;padding:0 7px 0 66px}}
td.gap .track{{position:absolute;left:6px;top:50%;width:56px;height:8px;margin-top:-4px;background:
 linear-gradient(90deg,transparent 29%,#d5dce6 29% 30%,transparent 30% 49.5%,#7d8da3 49.5% 50.5%,transparent 50.5% 69.5%,#d5dce6 69.5% 70.5%,transparent 70.5%)}}
td.gap .bar{{position:absolute;top:1px;bottom:1px;background:#a9bbd0}}
td.gap.hi .bar{{background:var(--red)}}td.gap.lo .bar{{background:var(--blue)}}
td.gap.hi b{{color:var(--red)}}td.gap.lo b{{color:var(--blue)}}td.gap.ok b{{font-weight:500}}
td.gap small{{color:var(--muted);margin-left:3px}}
footer{{padding:0 16px 14px;color:var(--muted);font-size:11px}}
</style></head><body data-program="{program}">
<header><h1>NVLAX Parametric Dashboard &middot; {program}</h1><span>Pre-Si model {model} &middot; Post-Si UPM-normalised &middot; Dry run, not published</span></header>
<div class="bar2"><div>{summary}</div><div class="legend"><span><i style="background:#e00000"></i>more than 10% above Pre-Si</span>
<span><i style="background:#1f77b4"></i>more than 10% below Pre-Si</span><span><i style="background:#a9bbd0"></i>within &plusmn;10% (provisional)</span>
<span><sup>fl</sup> truncated at Vmin floor @sense &nbsp;<sup>ex</sup> above curve end, extended</span>
<span class="tools"><button id="exp" type="button">Export notes (CSV)</button><span id="st">Notes auto-save in this browser</span></span></div></div>
<main>
<section class="panel"><table><thead>{head_v}</thead><tbody>{body_v}</tbody></table></section>
<section class="panel"><table><thead>{head_p}</thead><tbody>{body_p}</tbody></table></section>
</main>
<footer>{stamp}</footer>
<script>{script}</script>
</body></html>"""

NOTES_SCRIPT = """(function () {
  var KEY = 'nvlax-tracking-notes:' + document.body.dataset.program, store = {}, st = document.getElementById('st');
  try { store = JSON.parse(localStorage.getItem(KEY) || '{}'); } catch (e) { store = {}; }
  var inputs = document.querySelectorAll('input.note');
  function mark(el) { el.classList.toggle('filled', el.value !== ''); el.title = el.value; }
  inputs.forEach(function (el) {
    var saved = store[el.dataset.k];
    if (saved && saved[el.dataset.f]) el.value = saved[el.dataset.f];
    mark(el);
    el.addEventListener('input', function () {
      var rec = store[el.dataset.k] || (store[el.dataset.k] = {});
      rec[el.dataset.f] = el.value;
      if (!rec.next && !rec.help) delete store[el.dataset.k];
      mark(el);
      try { localStorage.setItem(KEY, JSON.stringify(store)); st.textContent = 'Saved ' + new Date().toLocaleTimeString(); }
      catch (e) { st.textContent = 'Cannot save in this browser - use Export'; }
    });
  });
  function q(v) { return '"' + String(v == null ? '' : v).replace(/"/g, '""') + '"'; }
  document.getElementById('exp').addEventListener('click', function () {
    var lines = [['Section', 'Domain', 'Corner', 'Next steps', 'Help needed'].map(q).join(',')];
    Object.keys(store).forEach(function (k) {
      var p = k.split('|');
      lines.push([p[0], p[1], p[2] || '', store[k].next, store[k].help].map(q).join(','));
    });
    var a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob(['\\ufeff' + lines.join('\\r\\n')], { type: 'text/csv' }));
    a.download = 'tracking_notes_' + document.body.dataset.program + '.csv';
    a.click();
  });
})();
"""

CSV_FIELDS = ["section", "domain", "desc", "socket", "pre", "pre_method", "post", "post_method", "gap", "gap_mv", "s2t", "gb", "limiter", "n"]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input-dir", type=Path, default=v1.INPUT)
    ap.add_argument("--output-dir", type=Path, default=OUTPUT)
    ap.add_argument("--sidecar", type=Path, default=SIDECAR)
    ap.add_argument("--report", type=Path, default=REFRESHED_REPORT,
                    help="Source-cohort report built from the CURRENT weekly CSV (build_parametric_tabs.py --program ...)")
    args = ap.parse_args()
    meta_in = json.loads((args.input_dir / "tracking_table_25M10_review_metadata.json").read_text(encoding="utf-8"))
    snapshot_sources = {str(manager.SOURCE), meta_in["source_cohort_stats_report"]}
    for path, digest in meta_in["source_sha256"].items():
        if path not in snapshot_sources and file_hash(Path(path)) != digest:
            raise ValueError(f"A model/FV input changed since the prior dry run: {path}")
    builder_report = args.report
    manifest = json.loads((builder_report.parent / "run_manifest.json").read_text(encoding="utf-8"))
    stamp = datetime.fromtimestamp(manager.SOURCE.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    if manifest.get("programFilter") != manager.PROGRAM or manifest.get("modified") != stamp:
        raise ValueError(f"Cohort report was not built from the current source ({manifest.get('modified')} vs {stamp}); rebuild it")
    payload, program_index, _ = manager.load_builder_payload(builder_report)
    curves = load_curves(manager.MODEL)
    floors = load_floors(manager.MODEL)
    frame, side_info = load_frame(manager.SOURCE, manager.PROGRAM, args.sidecar)
    cdyn_rows, _ = build_cdyn(frame, prior.read_model(manager.MODEL))
    rows = build_rows(args.input_dir, payload, program_index, curves, floors, cdyn_rows)
    dest = args.output_dir
    paths = {k: dest / n for k, n in (("html", "tracking_dashboard_v2.html"), ("csv", "tracking_dashboard_v2.csv"),
                                       ("meta", "tracking_dashboard_v2_metadata.json"))}
    if any(p.exists() for p in paths.values()):
        raise FileExistsError("Output already exists; choose a fresh directory")
    dest.mkdir(parents=True, exist_ok=True)
    meta = {"program": manager.PROGRAM, "model_id": "WW46", "stamp": "Gap = (Post-Si - Pre-Si) / Pre-Si; the 10% limit is the slide-6 rule and still provisional. "
            "Post-Si Vmin / SICC come from the NVLAX Parametric source-cohort report (UPM fit); CDYN is system CDYN at ref normalised the same way. "
            "Pre-Si Vmin is truncated at the workbook 'Vmin floor @sense' (never extrapolated below the curve). Hover Post-Si for the method. "
            "Next steps and Help needed are editable and auto-save in this browser; use Export notes to keep a copy."}
    paths["html"].write_text(render_html(rows, meta), encoding="utf-8")
    with paths["csv"].open("x", encoding="utf-8-sig", newline="") as fh:
        wr = csv.DictWriter(fh, fieldnames=CSV_FIELDS, extrasaction="ignore")
        wr.writeheader()
        wr.writerows({k: ("" if r.get(k) is None else r.get(k)) for k in CSV_FIELDS} | {"desc": r.get("desc", "")} for r in rows)
    result = {**meta, "rows": len(rows), "sources": {str(p): file_hash(p) for p in (manager.SOURCE, manager.MODEL, builder_report, args.sidecar)},
              "cdyn_sidecar": side_info, "presi_vmin_floors": floors, "presi_vmin_methods": dict(Counter(r["pre_method"] for r in rows if r["section"] == "Vmin")),
              "postsi_methods": {f"{k[0]}: {k[1]}": v for k, v in Counter((r["section"], r["post_method"]) for r in rows).items()},
              "curve_ranges": {t: [pts[0][0], pts[-1][0], len(pts)] for t, pts in curves.items()},
              "rows_detail": rows}
    paths["meta"].write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print(json.dumps({"outputs": {k: str(v) for k, v in paths.items()}, "rows": len(rows), "presi_vmin_methods": result["presi_vmin_methods"],
                      "cdyn_sidecar": side_info}, indent=2))


if __name__ == "__main__":
    main()
