"""Generate a review-only 25M rollup; never publishes or updates source data."""
from __future__ import annotations

import argparse
import csv
import html
import json
import math
import re
import statistics
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

import build_parametric_tabs as dashboard
from tracking_rollup_preview import file_hash, parse_fv_segments, read_model

csv.field_size_limit(2**31 - 1)
PROGRAM = "NVLAX62A0H25M10S649"
ROOT = Path(r"R:\Products\NVL\NVL-AX\Parametric tools automation\Parametric dashboard")
SOURCE = Path(r"R:\Products\NVL\NVL-AX\Weekly data pull\By-Class-TP-final\NVLAX62A0H25M1.csv")
FV_INPUT = ROOT / "fv_model_25m10_aqua_raw.csv"
MODEL = Path(r"R:\Products\NVL\NVL-AX\PreSi models\Copy of NVL_AX_PARAMETRIC_DATA_26WW46.xlsx")
REPORT = Path(r"R:\Products\NVL\NVL-AX\Parametric tools automation\Published\NVLAX_Parametric_Tracking_LATEST.html")
RELEASE = Path(r"R:\Products\NVL\NVL-AX\Parametric tools automation\release_flow_cache\NVLAX62A0H25M10S649.json")
UPS_COLS = [f"VA-IN-NA-GSDS_D_S::UPSVFPASSFLOW_U1PU{p}_CLASSHOT" for p in (2, 4, 5)]
# Candidate mappings only. Reverse vector ordering is supported by the 25M10
# guardband evidence, not by an authoritative AQUA core-order specification.
MAPPING = {
    "AT": ("ATA{core:02d}", "SSE", 4), "CR": ("IAA{core:02d}", "SSE", 4),
    "CCF": ("CCFA", "SSE", 1), "GT": ("GT", "GTVPG", 1),
    "GTVPG": ("GT", "GTVPG", 1), "SAAT": ("LPATOMB", "SSE", 1),
    "SAC": ("CCLK", "SSE", 1), "SACD": ("DE", "SSE", 1),
    "SAIOC": ("IOCCLK", "SSE", 1), "SAME": ("MEDIA", "SSE", 1),
    "SAN": ("NCLK", "SSE", 1), "SAPS": ("IPU", "SSE", 1),
    "SAQ": ("QCLK", "SSE", 1), "SADPU": ("NPU", "SSE", 1),
    # SAVPU has no validated matching FV token; keep all observed frequencies visible.
    "SAVPU": (None, None, 1),
}
REPORT_DOM = {"AT": "Atom", "CR": "CR", "CCF": "Ring", "SAAT": "SA-Atom"}


def key(row: dict) -> tuple[str, str, str]:
    return tuple((row.get(k) or "").strip() for k in ("VISUAL_ID", "Lot_CLASSHOT", "Program Name_CLASSHOT"))


def parse_ups(value: str) -> dict:
    out = {}
    for domain_group in value.split("_"):
        if not domain_group:
            continue
        if ":" not in domain_group:
            raise ValueError("Invalid UPS domain group")
        domain, pairs = domain_group.split(":", 1)
        points = {}
        for pair in pairs.split("%"):
            parts = pair.split("^")
            if len(parts) != 2:
                raise ValueError("Invalid UPS frequency pair")
            try:
                freq = Decimal(parts[0])
                vals = [Decimal(x) for x in parts[1].split("V")]
            except InvalidOperation as exc:
                raise ValueError("Non-numeric UPS value") from exc
            if not freq.is_finite() or freq <= 0 or any(not v.is_finite() for v in vals) or freq in points:
                raise ValueError("Invalid or duplicated UPS point")
            points[freq] = [v if v > 0 else None for v in vals]
        if domain in out:
            raise ValueError("Duplicated UPS domain")
        out[domain] = points
    return out


def fv_consensus(value: str, frequency: Decimal) -> tuple[Decimal | None, str]:
    if not value:
        return None, "fv_missing"
    try:
        segments = parse_fv_segments(value)
    except ValueError:
        return None, "fv_invalid"
    values = {segment[frequency] for segment in segments if frequency in segment}
    if not values:
        return None, "fv_frequency_missing"
    if len(values) != 1:
        return None, "fv_segments_conflict"
    return next(iter(values)), "candidate"


def read_source(path: Path) -> tuple[set, list[dict]]:
    identities = set()
    values = defaultdict(list)
    with path.open(encoding="utf-8-sig", newline="") as f:
        r = csv.DictReader(f)
        if not r.fieldnames or len(set(r.fieldnames)) != len(r.fieldnames):
            raise ValueError("Source headers missing or duplicated")
        cdyn = [col for col in r.fieldnames if "CDYN" in col.upper()]
        for row in r:
            if row.get("Program Name_CLASSHOT") != PROGRAM:
                raise ValueError("Unexpected TP in source; refusing to mix TPs")
            k = key(row)
            if not all(k) or k in identities:
                raise ValueError("Source row key missing or duplicated")
            identities.add(k)
            for col in cdyn:
                try:
                    x = float(row[col])
                    if math.isfinite(x) and x > 0:
                        values[col].append(x)
                except (TypeError, ValueError):
                    continue
    return identities, [{"token": col, "n": len(v), "median_unfiltered": statistics.median(v),
                          "status": "unverified units, operating point, population and model match"}
                         for col, v in values.items() if v]


def read_report(path: Path) -> tuple[dict, list, list]:
    content = path.read_text(encoding="utf-8")
    marker = "const D0 = "
    if content.count(marker) != 1:
        raise ValueError("Expected exactly one dashboard data payload")
    payload, _ = json.JSONDecoder().raw_decode(content[content.index(marker) + len(marker):])
    found = [(i, p) for i, p in enumerate(payload["programs"]) if p["name"] == PROGRAM]
    if len(found) != 1:
        raise ValueError("TP not uniquely identified in existing report")
    index, program = found[0]
    default_model = next((m for m in payload.get("presiModels", []) if m.get("default")), None)
    if not default_model or default_model.get("id") != "WW46" or default_model.get("vfFile") != MODEL.name:
        raise ValueError("Published statistics do not identify the expected WW46 workbook as their default model")
    return program, [r for r in payload["issues"]["vs"] if r["p"] == index], [r for r in payload["issues"]["ss"] if r["p"] == index]


def parse_vf_blocks(cells_iter) -> dict:
    """Use exact workbook numbers; do not interpolate or round for matching."""
    out = {}
    token, collecting = None, False
    for cells in cells_iter:
        a, b = cells.get("A", "").strip(), cells.get("B", "").strip()
        match = re.match(r"Clkd Name\s+(\S+)", a, re.IGNORECASE)
        if match:
            token, collecting = dashboard.PRESI_CLK_TO_TOKEN.get(match[1].lower()), False
            continue
        if a.lower() == "vsense":
            collecting = token is not None and token not in out
            if collecting:
                out[token] = []
            continue
        if not collecting or not a and not b:
            continue
        try:
            voltage, freq = Decimal(a), Decimal(b)
        except InvalidOperation:
            collecting = False
            continue
        if voltage.is_finite() and freq.is_finite():
            out[token].append((freq, voltage))
    return out


def collect_fv(path: Path, keys: set) -> tuple[list[dict], dict]:
    summary = defaultdict(lambda: {"raw": [], "gb": [], "status": Counter()})
    matched, seen = set(), set()
    counts = Counter()
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ValueError("FV source headers missing or duplicated")
        for row in reader:
            k = key(row)
            if not all(k) or k in seen:
                raise ValueError("FV row key missing or duplicated")
            seen.add(k)
            if k not in keys:
                counts["extra_aqua_rows"] += 1
                continue
            matched.add(k)
            for source_col in UPS_COLS:
                text = row.get(source_col, "")
                if not text:
                    counts["missing_ups_strings"] += 1
                    continue
                try:
                    domains = parse_ups(text)
                except ValueError:
                    counts["invalid_ups_strings"] += 1
                    continue
                for domain, points in domains.items():
                    token, variant, cores = MAPPING.get(domain, (None, None, None))
                    for freq, vals in points.items():
                        ncores = cores if cores is not None else len(vals)
                        for core in range(ncores):
                            pos = ncores - 1 - core if ncores > 1 else 0
                            fvcol = f"VA-NA-{token.format(core=core)}-FV_MODEL_FINAL[{variant}]_CLASSHOT" if token else ""
                            group = summary[(domain, core, freq, fvcol)]
                            if len(vals) != ncores:
                                group["status"]["unexpected_ups_core_count"] += 1
                                continue
                            raw = vals[pos] if pos < len(vals) else None
                            if raw is None:
                                group["status"]["raw_missing"] += 1
                                continue
                            group["raw"].append(raw)
                            if not fvcol:
                                group["status"]["mapping_unavailable"] += 1
                                continue
                            fv, status = fv_consensus(row.get(fvcol, ""), freq)
                            group["status"][status] += 1
                            if fv is not None:
                                group["gb"].append((fv - raw) * 1000)
    if matched != keys:
        raise ValueError(f"FV data missing {len(keys - matched)} source units; cannot claim full cohort coverage")
    out = []
    for (domain, core, freq, fvcol), d in sorted(summary.items()):
        raw, gb = d["raw"], d["gb"]
        out.append({"domain": domain, "fv_core": core if MAPPING.get(domain, (None, None, 1))[2] == 4 else "",
                    "frequency_ghz": str(freq), "fv_source_column": fvcol,
                    "raw_count": len(raw), "raw_median_v": str(statistics.median(raw)) if raw else "",
                    "gb_count": len(gb), "gb_median_mv": str(statistics.median(gb)) if gb else "",
                    "gb_min_mv": str(min(gb)) if gb else "", "gb_max_mv": str(max(gb)) if gb else "",
                    "status_counts": dict(d["status"]), "mapping_status": "candidate_not_approved" if fvcol else "unmapped"})
    return out, {"matched_source_keys": len(matched), "extra_aqua_rows": counts["extra_aqua_rows"], **counts}


def render(rows: list[dict], cdyn: list[dict], model_rows: list[dict], program: dict, vstats: list, sstats: list,
           coverage: dict, release: dict, vf: dict) -> str:
    e = lambda x: html.escape(str(x), quote=True)
    def table(headers, data):
        return "<div class='scroll'><table><thead><tr>" + "".join("<th>" + e(x) + "</th>" for x in headers) + "</tr></thead><tbody>" + "".join("<tr>" + "".join("<td>" + e(v) + "</td>" for v in row) + "</tr>" for row in data) + "</tbody></table></div>"
    vmap = {(r["d"], Decimal(str(r["f"]))): r for r in vstats}
    def vrow(r):
        domain, freq = r["domain"], Decimal(r["frequency_ghz"])
        stat = vmap.get((REPORT_DOM.get(domain, domain), freq), {})
        token = dashboard.POSTSI_TO_PRESI.get(domain)
        exact = [v for f, v in vf.get(token, []) if Decimal(str(f)) == freq] if token else []
        pre = exact[0] if len(set(exact)) == 1 else "N/A"
        labels = [corner for corner, fs in release.get("freqs", {}).get(domain, {}).items() if any(Decimal(str(f)) == freq for f in fs)]
        return (domain, r["fv_core"], ", ".join(labels) or "unmapped", r["frequency_ghz"], pre,
                stat.get("v", "N/A"), stat.get("n", ""), stat.get("m", ""),
                r["gb_median_mv"] or "N/A", r["gb_count"], r["gb_min_mv"], r["gb_max_mv"], r["fv_source_column"] or "unmapped", r["status_counts"], "", "")
    metric_rows = [(r["d"], r.get("ms", ""), r.get("v", "N/A"), r.get("n", ""), r.get("pr", "N/A"), r.get("k", "")) for r in sstats]
    model_data = [(x["parameter"], x["domain_source"], x["variant"], x["conditions"], x["candidate_value"] if x["candidate_value"] is not None else "N/A", x["cell"], x["target_status"]) for x in model_rows]
    return """<!doctype html><html lang='en'><meta charset='utf-8'><title>25M10 tracking dry run</title><style>body{font:14px Segoe UI,sans-serif;color:#142c46;margin:28px}h1{font-size:25px}h2{margin-top:32px}.notice{background:#fff3cd;border-left:5px solid #cb9000;padding:14px}.scroll{overflow:auto;max-height:70vh}table{border-collapse:collapse;min-width:1100px}th,td{border:1px solid #cbd6e2;padding:7px;vertical-align:top}th{background:#143553;color:white;position:sticky;top:0}tr:nth-child(even){background:#f2f7fa}small{color:#53677a}</style><h1>NVLAX 25M10 tracking table — dry run</h1><div class='notice'><b>Review only.</b> Domain/core mappings and guardbands are hypotheses, not approved values. Model approval, matching conditions, LFM/HFM/TFM, limiting module and color thresholds remain unverified. No interpolation or publication is performed.</div>""" + f"<p>Exact TP: <b>{e(PROGRAM)}</b> · AQUA/source matching keys: {coverage['matched_source_keys']} · extra AQUA rows not included: {coverage['extra_aqua_rows']} · published report units: {program['units']}, embedded units: {program.get('shown', 'unknown')} (different source population). Next steps and Help needed are blank.</p>" + "<h2>Vmin and candidate guardband</h2><p>Post-Si values below are existing dashboard issue statistics (UPM fit or median, see method), not recalculated from the AQUA subset. Report N counts measurements, not necessarily distinct units. GB uses the 2,009-key AQUA subset; raw core order is a hypothesis. Pre-Si only shows exact workbook-frequency matches; no interpolation. Ranges expose nonconstant GB.</p>" + table(("UPS domain", "FV core", "TP corner", "GHz", "Pre-Si exact V (candidate)", "Report Post-Si V", "Report N", "Method", "Candidate GB median mV", "GB N", "GB min", "GB max", "Candidate FV source", "Coverage/status", "Next steps", "Help needed"), map(vrow, rows)) + "<h2>SICC — existing report statistics</h2><p>Different population from the AQUA subset; Pre-Si and measurement compatibility remain under review.</p>" + table(("Domain", "Measurement", "Report Post-Si", "N", "Report model value", "Source token"), metric_rows) + "<h2>WW46 workbook candidate targets: SICC and CDYN</h2>" + table(("Parameter", "Model domain", "Variant", "Conditions", "Candidate value", "Workbook cell", "Status"), model_data) + "<h2>CDYN — independent Post-Si token inventory</h2><p>Unfiltered raw token medians are shown separately for inspection only; no unit, UPM normalization, bin selection, or Pre-Si match is assumed.</p>" + table(("Exact source token", "Nonempty positive count", "Raw median", "Status"), [(x["token"], x["n"], x["median_unfiltered"], x["status"]) for x in cdyn]) + "</html>"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT)
    args = parser.parse_args()
    output = args.output_dir
    paths = [output / "tracking_25m10_dry_run.html", output / "tracking_25m10_guardband_candidates.csv", output / "tracking_25m10_dry_run_metadata.json"]
    if any(p.exists() for p in paths):
        raise FileExistsError("A dry-run output already exists; choose a fresh output directory")
    keys, cdyn = read_source(SOURCE)
    program, vstats, sstats = read_report(REPORT)
    rows, coverage = collect_fv(FV_INPUT, keys)
    release = json.loads(RELEASE.read_text(encoding="utf-8"))
    if release.get("program") != PROGRAM:
        raise ValueError("Release cache program mismatch")
    model_rows = read_model(MODEL)
    vf = parse_vf_blocks(dashboard.read_xlsx_rows(MODEL, dashboard.PRESI_WB_VF_SHEET))
    page = render(rows, cdyn, model_rows, program, vstats, sstats, coverage, release, vf)
    output.mkdir(parents=True, exist_ok=True)
    with paths[1].open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        for row in rows:
            writer.writerow({**row, "status_counts": json.dumps(row["status_counts"], sort_keys=True)})
    metadata = {"program": PROGRAM, "coverage": coverage, "source_files": {str(p): file_hash(p) for p in (SOURCE, FV_INPUT, MODEL, REPORT, RELEASE)},
                "source_program_status": program, "guardband_rows": len(rows), "cdyn_token_rows": len(cdyn),
                "mapping_status": "candidate_not_approved", "report_and_aqua_cohorts_differ": True,
                "latest_release_and_model_approval": "not verified", "corner_labels": "released cache Fn only; LFM/HFM/TFM unverified"}
    paths[2].write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    paths[0].write_text(page, encoding="utf-8")
    print(json.dumps({"outputs": [str(p) for p in paths], "coverage": coverage, "gb_rows": len(rows), "cdyn_tokens": len(cdyn)}, indent=2))


if __name__ == "__main__":
    main()