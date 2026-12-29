from __future__ import annotations

import argparse
import glob
import html
import re
from pathlib import Path

import numpy as np
import pandas as pd


TP_DIR = r"R:\Products\NVL\NVL-AX\Weekly data pull\By-Class-TP-final"
S2T_XLSX = r"R:\Products\NVL\NVL-AX\Parametric tools automation\WW46 S2T multipliers.xlsx"
DEFAULT_OUT = r"R:\Products\NVL\NVL-AX\Weekly data pull\NVLAX_SICC_TP_Control_Report"

ATREF_RE = re.compile(r"^VA-NA-(?P<token>[A-Z0-9]+)-SICC_(?P<measure>SYSTEM|TESTER)_AT_REF(_CLASSHOT)?$", re.I)
RAW_RE = re.compile(r"(?:^SICC-U1PU\d+_[A-Z0-9]+-V[12]_value$)|(?:^.*PP_SICC.*CLASSHOT.*$)", re.I)

DOMAIN_RULES = (
    (r"^IA[A-Z]?\d*$", "Core"),
    (r"^AT(?:S?RAM)?[A-Z]?\d*$", "Atom"),
    (r"^CCF[A-Z]?\d*$", "Ring"),
    (r"^GT$", "GT"),
    (r"^SAAT[A-Z]?\d*$", "SA-Atom"),
    (r"^LPATOM[A-Z]?\d*$", "HUB-Atom"),
    (r"^NPU$", "NPU"),
    (r"^HUB", "HUB"),
    (r"^SA", "SA"),
)


def parse_args():
    p = argparse.ArgumentParser(description="NVLAX TP-to-TP SICC control chart report")
    p.add_argument("--tp-dir", default=TP_DIR)
    p.add_argument("--s2t-xlsx", default=S2T_XLSX)
    p.add_argument("--output-dir", default=DEFAULT_OUT)
    return p.parse_args()


def collapse_numeric(value):
    if pd.isna(value):
        return np.nan
    parts = re.split(r"~", str(value).strip())
    vals = []
    for part in parts:
        try:
            vals.append(float(part))
        except Exception:
            pass
    if not vals:
        return np.nan
    uniq = sorted(set(vals))
    return float(np.mean(uniq))


def domain_from_token(token: str) -> str:
    token = str(token).upper()
    for pattern, domain in DOMAIN_RULES:
        if re.match(pattern, token):
            return domain
    return token


def find_fem_column(columns: list[str], domain: str) -> str | None:
    cdie_exact = [c for c in columns if c == "UPM_0107_DPMH156P48ULVTINVD4_FULLDIE_0950_MED_SORT_U1.U5"]
    if cdie_exact:
        if domain == "Core":
            return cdie_exact[0]
        if domain not in {"GT", "HUB", "HUB-Atom"}:
            return cdie_exact[0]
    gt_exact = [c for c in columns if c == "UPM_2007_DPMH130P48ULVTINVD4_FULLDIE_0950_MED_SORT_U1.U4"]
    if gt_exact and domain == "GT":
        return gt_exact[0]
    hub_cols = [c for c in columns if "SORT_U1.U2" in c and "FEM_CALC_UPM_FEM" in c and "FULLDIE" in c]
    if hub_cols and domain in {"HUB", "HUB-Atom", "SA-Atom", "SA"}:
        preferred = [c for c in hub_cols if "0950MV" in c]
        return (preferred or hub_cols)[0]
    if domain == "Core":
        matches = [c for c in columns if "UPM_0107" in c and "FULLDIE" in c and "SORT_U1.U5" in c]
        if matches:
            return sorted(matches)[0]
    if domain == "GT":
        matches = [c for c in columns if "UPM_2007" in c and "FULLDIE" in c and "SORT_U1.U4" in c]
        if matches:
            return sorted(matches)[0]
    return None


def robust_sigma(values):
    values = np.asarray(values, dtype=float)
    values = values[np.isfinite(values)]
    if len(values) < 2:
        return np.nan
    med = np.median(values)
    mad = np.median(np.abs(values - med))
    return 1.4826 * mad


def fit_log_residual(x, y):
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    ok = np.isfinite(x) & np.isfinite(y) & (x > 0) & (y > 0)
    x, y = x[ok], y[ok]
    if len(x) < 20:
        return np.nan, np.nan, len(x)
    med_x, med_y = np.median(x), np.median(y)
    sx = robust_sigma(x)
    sy = robust_sigma(y)
    if not np.isfinite(sx) or not np.isfinite(sy):
        return np.nan, np.nan, len(x)
    keep = (np.abs(x - med_x) <= 7 * sx) & (np.abs(np.log(y) - np.log(med_y)) <= 7 * sy)
    x, y = x[keep], y[keep]
    if len(x) < 20:
        return np.nan, np.nan, len(x)
    slope, intercept = np.polyfit(x, np.log(y), 1)
    target_x = float(np.median(x))
    normalized = float(np.exp(intercept + slope * target_x))
    return normalized, target_x, len(x)


def load_s2t(path):
    if not path or not Path(path).exists():
        return {}
    try:
        import openpyxl
        ws = openpyxl.load_workbook(path, data_only=True).worksheets[0]
        rows = [r for r in ws.iter_rows(values_only=True) if any(v is not None for v in r)]
        if len(rows) < 2:
            return {}
        groups = [str(v) for v in rows[0][1:] if v is not None]
        return {str(r[0]): {g: float(r[i + 1]) for i, g in enumerate(groups) if r[i + 1] is not None} for r in rows[1:]}
    except Exception:
        return {}


def load_organized_tps(tp_dir):
    files = sorted(glob.glob(str(Path(tp_dir) / "NVLAX*.csv")))
    frames = []
    audit = []
    for fp in files:
        pf = Path(fp)
        header = pd.read_csv(pf, nrows=0, low_memory=False).columns.tolist()
        atref_cols = [c for c in header if ATREF_RE.match(c)]
        raw_cols = [c for c in header if RAW_RE.match(c)]
        fem_cd = [c for c in header if c == "UPM_0105_DPMH156P48ULVTINVD4_FULLDIE_0950_MED_SORT_U1.U5" or c == "UPM_0107_DPMH156P48ULVTINVD4_FULLDIE_0950_MED_SORT_U1.U5"]
        fem_gt = [c for c in header if c == "UPM_2007_DPMH130P48ULVTINVD4_FULLDIE_0950_MED_SORT_U1.U4"]
        fem_hub = [c for c in header if "SORT_U1.U2" in c and "FEM_CALC_UPM_FEM" in c and "FULLDIE" in c]
        id_cols = [c for c in header if c in ("VISUAL_ID", "LOTFROMFS", "Program Name_CLASSHOT", "LOTS End Date Time_CLASSHOT", "LOTS End WW_CLASSHOT")]
        usecols = list(dict.fromkeys(id_cols + atref_cols + raw_cols + fem_cd + fem_gt + fem_hub))
        if not usecols:
            continue
        df = pd.read_csv(pf, usecols=[c for c in usecols if c in header], low_memory=False)
        df["SourceTPPrefix"] = pf.stem
        df["SourceFile"] = pf.name
        frames.append(df)
        audit.append({"source_file": pf.name, "rows": len(df), "atref_columns": len(atref_cols), "raw_columns": len(raw_cols), "fem_columns": len(set(fem_cd + fem_gt + fem_hub))})
    if not frames:
        raise RuntimeError("No NVLAX TP CSV files found")
    return pd.concat(frames, ignore_index=True), pd.DataFrame(audit)


def build_unit_data(df):
    records = []
    columns = df.columns.tolist()
    for at_col in [c for c in columns if ATREF_RE.match(c)]:
        m = ATREF_RE.match(at_col)
        token = m.group("token")
        measure = m.group("measure").lower()
        domain = domain_from_token(token)
        fem_col = find_fem_column(columns, domain)
        for i, row in df.iterrows():
            y = collapse_numeric(row[at_col])
            fem = row[fem_col] if fem_col else np.nan
            fem = pd.to_numeric(pd.Series([fem]), errors="coerce").iloc[0]
            tp = row.get("Program Name_CLASSHOT")
            tp = str(tp).strip() if pd.notna(tp) else "UNKNOWN"
            records.append({"visual_id": row.get("VISUAL_ID"), "test_program": tp,
                            "lot": row.get("LOTFROMFS"), "source_prefix": row.get("SourceTPPrefix"),
                            "end_date": row.get("LOTS End Date Time_CLASSHOT"), "workweek": row.get("LOTS End WW_CLASSHOT"),
                            "domain": domain, "token": token, "measure": measure,
                            "sicc": y, "fem": fem, "fem_column": fem_col,
                            "source_file": row.get("SourceFile")})

    raw_records = []
    raw_cols = [c for c in columns if re.search(r"VA-IN-NA.*PP_SICC|^SICC-U1PU", c, re.I)]
    for raw_col in raw_cols:
        token_match = re.search(r"_([A-Z0-9]+)-V[12]_value$", raw_col, re.I)
        token = token_match.group(1) if token_match else "RAW"
        domain = domain_from_token(token)
        fem_col = find_fem_column(columns, domain)
        for i, row in df.iterrows():
            y = pd.to_numeric(pd.Series([row[raw_col]]), errors="coerce").iloc[0]
            fem = row[fem_col] if fem_col else np.nan
            tp = row.get("Program Name_CLASSHOT")
            tp = str(tp).strip() if pd.notna(tp) else "UNKNOWN"
            raw_records.append({"visual_id": row.get("VISUAL_ID"), "test_program": tp,
                               "lot": row.get("LOTFROMFS"), "source_prefix": row.get("SourceTPPrefix"),
                               "end_date": row.get("LOTS End Date Time_CLASSHOT"), "workweek": row.get("LOTS End WW_CLASSHOT"),
                               "domain": domain, "token": token, "measure": "raw",
                               "sicc": y, "fem": fem, "fem_column": fem_col,
                               "source_file": row.get("SourceFile")})

    unit_df = pd.DataFrame(records + raw_records)
    if unit_df.empty:
        raise RuntimeError("No SICC records discovered")
    unit_df["end_date"] = pd.to_datetime(unit_df["end_date"], errors="coerce", utc=True)
    unit_df["workweek"] = pd.to_numeric(unit_df["workweek"], errors="coerce")
    unit_df["sicc"] = pd.to_numeric(unit_df["sicc"], errors="coerce")
    unit_df["fem"] = pd.to_numeric(unit_df["fem"], errors="coerce")

    # Remove only unit-level 7-sigma outliers separately in FEM and SICC.
    keep_parts = []
    excluded = []
    for keys, group in unit_df.groupby(["test_program", "domain", "measure", "token"], dropna=False):
        y = group["sicc"]
        x = group["fem"]
        keep = np.ones(len(group), dtype=bool)
        if y.notna().sum() >= 25:
            ym = y.median(); ys = robust_sigma(y)
            if np.isfinite(ys) and ys > 0:
                keep &= y.isna() | ((y >= ym - 7 * ys) & (y <= ym + 7 * ys))
        if x.notna().sum() >= 25:
            xm = x.median(); xs = robust_sigma(x)
            if np.isfinite(xs) and xs > 0:
                keep &= x.isna() | ((x >= xm - 7 * xs) & (x <= xm + 7 * xs))
        kept = group.iloc[np.where(keep)[0]].copy()
        dropped = group.iloc[np.where(~keep)[0]].copy()
        kept["excluded_7sigma"] = False
        dropped["excluded_7sigma"] = True
        keep_parts.append(kept)
        excluded.append(dropped)
    unit_df = pd.concat(keep_parts, ignore_index=True)
    excluded_df = pd.concat(excluded, ignore_index=True) if excluded else pd.DataFrame(columns=unit_df.columns)
    return unit_df, excluded_df


def build_tp_summary(unit_df):
    rows = []
    for (domain, measure, test_program), group in unit_df.groupby(["domain", "measure", "test_program"], dropna=False):
        y = pd.to_numeric(group["sicc"], errors="coerce")
        x = pd.to_numeric(group["fem"], errors="coerce")
        ok = y.notna() & (y > 0)
        normalized = np.nan
        target_fem = np.nan
        slope = np.nan
        intercept = np.nan
        r2 = np.nan
        if ok.sum() >= 20:
            xx = x[ok].to_numpy(dtype=float)
            yy = y[ok].to_numpy(dtype=float)
            paired = np.isfinite(xx) & np.isfinite(yy) & (xx > 0) & (yy > 0)
            if paired.sum() >= 20:
                xx, yy = xx[paired], yy[paired]
                target_fem = float(np.median(xx))
                fit = np.polyfit(xx, np.log(yy), 1)
                slope, intercept = float(fit[0]), float(fit[1])
                pred = intercept + slope * xx
                ss_res = float(np.sum((np.log(yy) - pred) ** 2))
                ss_tot = float(np.sum((np.log(yy) - np.mean(np.log(yy))) ** 2))
                r2 = 1 - ss_res / ss_tot if ss_tot > 0 else np.nan
                normalized = float(np.exp(intercept + slope * target_fem))
        raw_median = float(y[ok].median()) if ok.any() else np.nan
        rows.append({"domain": domain, "measure": measure, "test_program": test_program,
                     "workweek": int(pd.to_numeric(group["workweek"], errors="coerce").median()) if group["workweek"].notna().any() else np.nan,
                     "end_date": group["end_date"].max(), "unit_count": int(ok.sum()),
                     "raw_median": raw_median, "normalized_value": normalized,
                     "target_fem": target_fem, "fit_slope": slope, "fit_intercept": intercept,
                     "fit_r2": r2, "median_fem": float(x.median()) if x.notna().any() else np.nan,
                     "source_files": "; ".join(sorted(group["source_file"].dropna().astype(str).unique()))})
    summary = pd.DataFrame(rows)
    if not summary.empty:
        summary.sort_values(["domain", "measure", "workweek", "test_program"], inplace=True)
    return summary


def s2t_row_for_domain(domain):
    return {"Atom": "AT", "SA-Atom": "ATSRAM", "Core": "IA", "Ring": "CCF", "GT": "GT", "HUB-Atom": "LPATOM", "NPU": "NPU"}.get(domain)


def build_shift_table(summary, s2t=None):
    rows = []
    for (domain, measure), group in summary.groupby(["domain", "measure"]):
        group = group.sort_values(["workweek", "test_program"])
        for (_, prev), (_, cur) in zip(group.iloc[:-1].iterrows(), group.iloc[1:].iterrows()):
            a, b = prev["normalized_value"], cur["normalized_value"]
            if not np.isfinite(a) or not np.isfinite(b) or a <= 0:
                continue
            delta_abs = b - a
            delta_pct = 100 * delta_abs / a
            prev_units, cur_units = int(prev["unit_count"]), int(cur["unit_count"])
            status = "No relevant shift"
            if abs(delta_pct) >= 5:
                status = "Relevant shift"
            elif abs(delta_pct) >= 2:
                status = "Watch"

            s2t_row = s2t_row_for_domain(domain)
            s2t_before = np.nan
            s2t_after = np.nan
            s2t_comment = ""
            if s2t and s2t_row:
                before_map = s2t.get(s2t_row, {})
                after_map = s2t.get(s2t_row, {})
                s2t_before = float(before_map.get("AX", np.nan))
                s2t_after = float(after_map.get("AX", np.nan))
                if np.isfinite(s2t_before) and np.isfinite(s2t_after) and s2t_before != s2t_after:
                    direction = "increased" if s2t_after > s2t_before else "decreased"
                    s2t_comment = f"S2T multiplier {direction}: {s2t_before:.4g} -> {s2t_after:.4g}"

            rows.append({"domain": domain, "measure": measure,
                         "from_test_program": prev["test_program"], "to_test_program": cur["test_program"],
                         "from_workweek": prev["workweek"], "to_workweek": cur["workweek"],
                         "from_value": a, "to_value": b, "delta_abs": delta_abs,
                         "delta_pct": delta_pct, "status": status,
                         "s2t_before": s2t_before, "s2t_after": s2t_after,
                         "s2t_comment": s2t_comment,
                         "from_units": prev_units, "to_units": cur_units,
                         "low_confidence": prev_units < 20 or cur_units < 20})
    return pd.DataFrame(rows)


def html_escape(value):
    return html.escape("" if value is None or (isinstance(value, float) and not np.isfinite(value)) else str(value))


def build_html(output_dir, summary, shifts, audit, unit_df, s2t):
    try:
        import plotly.graph_objects as go
        import plotly.offline as pyo
    except Exception:
        go = None
        pyo = None

    sections = []
    if go is not None:
        for (domain, measure), group in summary.groupby(["domain", "measure"]):
            group = group.sort_values(["workweek", "test_program"])
            vals = pd.to_numeric(group["normalized_value"], errors="coerce")
            sig = robust_sigma(vals.dropna())
            center = float(np.nanmedian(vals)) if vals.notna().any() else np.nan
            fig = go.Figure()
            fig.add_trace(go.Scatter(x=group["test_program"], y=vals, mode="lines+markers",
                                     name="FEM-normalized", line=dict(color="#1f77b4", width=2),
                                     marker=dict(size=9), text=[f"n={int(n)}" for n in group["unit_count"]],
                                     hovertemplate="TP=%{x}<br>Normalized=%{y:.4f}<br>%{text}<extra></extra>"))
            fig.add_trace(go.Scatter(x=group["test_program"], y=group["raw_median"], mode="lines+markers",
                                     name="Raw median", line=dict(color="#7f8c8d", dash="dot"), marker=dict(size=7)))
            if np.isfinite(center):
                fig.add_hline(y=center, line_color="#2ca02c", line_dash="dash", annotation_text="median")
            if np.isfinite(center) and np.isfinite(sig):
                fig.add_hline(y=center + 2 * sig, line_color="#ffbf00", line_dash="dot", annotation_text="+2 sigma")
                fig.add_hline(y=center - 2 * sig, line_color="#ffbf00", line_dash="dot", annotation_text="-2 sigma")
                fig.add_hline(y=center + 3 * sig, line_color="#d62728", line_dash="dot", annotation_text="+3 sigma")
                fig.add_hline(y=center - 3 * sig, line_color="#d62728", line_dash="dot", annotation_text="-3 sigma")
            fig.update_layout(title=f"{domain} — {measure}", height=520, template="plotly_white",
                              xaxis_title="Test program", yaxis_title="FEM-normalized SICC",
                              xaxis_tickangle=-35, legend=dict(orientation="h", y=-0.25))
            div = pyo.plot(fig, output_type="div", include_plotlyjs=(domain == summary["domain"].iloc[0] and measure == summary["measure"].iloc[0]))
            sections.append(f"<section><h2>{html_escape(domain)} / {html_escape(measure)}</h2>{div}</section>")

    summary_cols = [c for c in ["domain", "measure", "test_program", "workweek", "unit_count", "raw_median", "normalized_value", "target_fem", "fit_slope", "fit_intercept", "fit_r2", "median_fem"] if c in summary.columns]
    shift_cols = list(shifts.columns) if not shifts.empty else ["domain", "measure", "from_test_program", "to_test_program", "delta_pct", "status"]

    def table(frame, cols):
        if frame.empty:
            return "<p>No rows.</p>"
        head = "".join(f"<th>{html_escape(c)}</th>" for c in cols)
        body = []
        for _, row in frame.iterrows():
            vals = []
            for c in cols:
                v = row[c]
                if isinstance(v, (float, np.floating)) and np.isfinite(v):
                    vals.append(f"<td>{v:.4f}</td>" if c not in {"unit_count", "workweek", "from_units", "to_units"} else f"<td>{int(v)}</td>")
                else:
                    vals.append(f"<td>{html_escape(v)}</td>")
            body.append("<tr>" + "".join(vals) + "</tr>")
        return f"<div class='tw'><table><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table></div>"

    html_doc = """<!doctype html><html><head><meta charset='utf-8'><title>NVLAX TP-to-TP SICC Control Report</title>
<style>body{font-family:Segoe UI,Arial,sans-serif;margin:24px;color:#1f2937;background:#f8fafc}h1,h2{margin:8px 0 12px}section{background:#fff;border:1px solid #dbe3ef;border-radius:10px;padding:16px;margin:18px 0}.tw{overflow:auto}table{border-collapse:collapse;width:100%;font-size:12px}th,td{border:1px solid #d9e1eb;padding:6px 8px;text-align:left;white-space:nowrap}th{background:#eff6ff}.note{color:#475569}</style></head><body>
<h1>NVLAX TP-to-TP SICC Control Report</h1><p class='note'>Unit-level source: organized NVLAX TP CSV files. FEM-normalized metric uses TP-specific robust linear fit in log(SICC) versus die FEM. 7σ unit outliers are removed independently in FEM and SICC.</p>
<section><h2>Executive shift summary</h2>""" + table(shifts, shift_cols) + "</section>" + "".join(sections) + """
<section><h2>TP summary</h2>""" + table(summary, summary_cols) + """
</section><section><h2>Source audit</h2>""" + table(audit, list(audit.columns)) + """
</section></body></html>"""
    out = output_dir / "NVLAX_SICC_TP_Control_Report.html"
    out.write_text(html_doc, encoding="utf-8")
    return out


def main():
    args = parse_args()
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    df, source_audit = load_organized_tps(args.tp_dir)
    unit_df, excluded_df = build_unit_data(df)
    summary = build_tp_summary(unit_df)
    s2t = load_s2t(args.s2t_xlsx)
    shifts = build_shift_table(summary, s2t)

    unit_df.to_csv(out_dir / "unit_sicc_tp_control.csv", index=False)
    excluded_df.to_csv(out_dir / "excluded_7sigma_units.csv", index=False)
    summary.to_csv(out_dir / "tp_sicc_control_summary.csv", index=False)
    shifts.to_csv(out_dir / "tp_sicc_control_shifts.csv", index=False)
    source_audit.to_csv(out_dir / "source_tp_audit.csv", index=False)
    html_out = build_html(out_dir, summary, shifts, source_audit, unit_df, s2t)

    print(f"Unit records: {len(unit_df):,}")
    print(f"Excluded 7-sigma units: {len(excluded_df):,}")
    print(f"TP summary rows: {len(summary):,}")
    print(f"Shift rows: {len(shifts):,}")
    print(f"HTML report: {html_out}")


if __name__ == "__main__":
    raise SystemExit(main())
