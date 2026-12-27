"""Build a full NVLAX 25M0+25M1 vs NVLS 03U3 PowerPoint, including VF curves and tracking tables.

This review-only runner reuses the published dashboard payload for full VF-curve slides, then reruns the dashboard
builder on the two weekly AX source CSVs as one pooled cohort. It never publishes or changes source workbooks.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from pptx.util import Pt

HERE = Path(__file__).resolve().parent
PD_ROOT = HERE.parents[2]
PUBLISHED_HTML = Path(r"R:\Products\NVL\NVL-AX\Parametric tools automation\Published\NVLAX_Parametric_Tracking_LATEST.html")
TEMPLATE = Path(r"R:\Products\NVL\NVL-AX\Parametric tools automation\2026_42_NVL-AX_Parametric_rollup.pptx")
WEEKLY_DIR = Path(r"R:\Products\NVL\NVL-AX\Weekly data pull\By-Class-TP-final")
MODEL = Path(r"R:\Products\NVL\NVL-AX\PreSi models\Copy of NVL_AX_PARAMETRIC_DATA_26WW46.xlsx")
OUTPUT_ROOT = Path(r"R:\Products\NVL\NVL-AX\Parametric tools automation\Parametric dashboard")
POOL_NAME = "NVLAX 25M0 + 25M1 (pooled)"
SOURCE_FILES = {
    "25M0": WEEKLY_DIR / "NVLAX62A0H25M0.csv",
    "25M1": WEEKLY_DIR / "NVLAX62A0H25M1.csv",
}
PRESI_EXPECTED = {
    ("DE", "V1"): 0.287,
    ("Qclk", "V1"): 1.32,
    ("CCLK", "V1"): 1.72,
    ("Nclk", "V1"): 0.3,
    ("Ring", "V1"): 1.40,
    ("Ring Total", "V1"): 2.54,
    ("VPU", "V1"): 5.388,
}
DOMAIN_ORDER = ["CR", "Atom", "Ring", "GT", "SA-Atom", "SAC", "SACD", "SADPU", "SAIOC", "SAME", "SAN", "SAPS", "SAQ"]

csv.field_size_limit(2**31 - 1)
sys.path.insert(0, str(HERE))
import build_nvls_nvlax_rollup as rollup  # noqa: E402
import tracking_slides  # noqa: E402


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _program_index(data: dict, pattern: str, label: str) -> int:
    hits = [i for i, program in enumerate(data["programs"]) if re.fullmatch(pattern, program["name"])]
    if len(hits) != 1:
        raise ValueError(f"Expected exactly one {label} program matching {pattern!r}; found {len(hits)}.")
    return hits[0]


def _source_headers(paths: list[Path]) -> list[list[str]]:
    headers = []
    for path in paths:
        if not path.is_file():
            raise FileNotFoundError(f"Weekly source CSV not found: {path}")
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            header = next(csv.reader(handle), None)
        if not header or len(header) != len(set(header)):
            raise ValueError(f"Missing or duplicate CSV headers in {path}")
        if "Program Name_CLASSHOT" not in header or "VISUAL_ID" not in header:
            raise ValueError(f"Required program/Visual ID columns are missing in {path}")
        headers.append(header)
    return headers


def combine_source_csvs(source_programs: list[str], merged_path: Path) -> dict:
    """Stream exact selected program rows into a combined CSV; preserve source TP names for sidecar joins."""
    paths = [SOURCE_FILES["25M0"], SOURCE_FILES["25M1"]]
    headers = _source_headers(paths)
    union = list(headers[0]) + [col for header in headers[1:] for col in header if col not in headers[0]]
    if "Program Name_CLASSHOT" not in union:
        raise ValueError("The source files do not contain Program Name_CLASSHOT")
    wanted = set(source_programs)
    seen_programs = set()
    per_source = {}
    merged_path.parent.mkdir(parents=True, exist_ok=True)
    with merged_path.open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=union, extrasaction="ignore")
        writer.writeheader()
        for path in paths:
            count = 0
            with path.open("r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle)
                if reader.fieldnames != _source_headers([path])[0]:
                    raise ValueError(f"CSV header changed during read: {path}")
                for row in reader:
                    program = (row.get("Program Name_CLASSHOT") or "").strip()
                    if program not in wanted:
                        continue
                    if not (row.get("VISUAL_ID") or "").strip():
                        raise ValueError(f"Blank VISUAL_ID in selected source row from {path}")
                    writer.writerow(row)
                    count += 1
                    seen_programs.add(program)
            per_source[path.name] = count
    missing = sorted(wanted - seen_programs)
    if missing:
        merged_path.unlink(missing_ok=True)
        raise ValueError("No source rows found for selected program(s): " + ", ".join(missing))
    return {"source_rows": per_source, "selected_programs": sorted(seen_programs), "merged_rows": sum(per_source.values()),
            "merged_csv": str(merged_path)}


def _parse_embedded_data(path: Path) -> dict:
    text = path.read_text(encoding="utf-8", errors="replace")
    marker = "const D0 = "
    if text.count(marker) != 1:
        raise ValueError(f"Expected exactly one embedded dashboard payload in {path}")
    start = text.index(marker) + len(marker)
    data, _ = json.JSONDecoder().raw_decode(text, start)
    return data


def build_pooled_payload(source_programs: list[str], work_dir: Path) -> tuple[dict, dict, Path]:
    merged = work_dir / "NVLAX_25M0_25M1_pooled_source.csv"
    source_info = combine_source_csvs(source_programs, merged)
    output_dir = work_dir / "pooled_dashboard"
    command = [sys.executable, str(HERE / "build_parametric_tabs.py"), "--input-csv", str(merged),
               "--pool-programs", ",".join(source_programs), "--pool-name", POOL_NAME,
               "--max-units", "0", "--output-dir", str(output_dir), "--template", str(HERE / "report_template.html")]
    result = subprocess.run(command, cwd=HERE, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    html_files = sorted(output_dir.glob("*_parametric_tabs.html"))
    if len(html_files) != 1:
        raise RuntimeError(f"Expected one pooled dashboard HTML output, found {len(html_files)}.\n{result.stdout}\n{result.stderr}")
    pooled = _parse_embedded_data(html_files[0])
    if pooled.get("presiModel") != "NVLAX PreSi WW46" or pooled.get("tracking", {}).get("preSiModel") != "WW46":
        raise ValueError("The pooled builder did not select the expected WW46 Pre-Si model")
    if len(pooled.get("programs", [])) != 1 or not pooled.get("tracking", {}).get("rows"):
        raise ValueError("The pooled dashboard output is missing its single-cohort tracking rows")
    source_info["pooled_source_sha256"] = _hash(merged)
    source_info["builder_generated_html"] = html_files[0].name
    return pooled, source_info


def _fmt(value, places=3, suffix="") -> str:
    if value is None:
        return "n/a"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "n/a"
    return f"{number:.{places}f}{suffix}" if math.isfinite(number) else "n/a"


def _fmt_voltage(value, method="") -> str:
    shown = _fmt(value, 3)
    return f"{shown} ({method})" if method and shown != "n/a" else shown


def _fmt_gap(value) -> str:
    return _fmt(float(value) * 100, 1, "%") if value is not None else "n/a"


def _interp_with_method(points: list[tuple[float, float]], frequency: float) -> tuple[float | None, str]:
    pts = sorted((float(f), float(v)) for f, v in points if f is not None and v is not None)
    if not pts or frequency < pts[0][0] - 1e-9 or frequency > pts[-1][0] + 1e-9:
        return None, "outside measured range"
    for f, value in pts:
        if abs(frequency - f) <= 1e-9:
            return value, "exact"
    value = rollup._interp(pts, frequency)
    return (value, "interpolated") if value is not None else (None, "outside measured range")


def _nvls_vmin_map(data: dict, nvls_idx: int) -> dict[str, list[tuple[float, float]]]:
    result = {}
    for domain, dom in data.get("vmin", {}).items():
        rows = rollup.vmin_rows(data, dom, {nvls_idx})
        result[domain] = [(row["f"], row["v"]) for row in rows]
    return result


def _tracking_records(pooled: dict, published: dict, nvls_idx: int) -> dict:
    rows = [row for row in pooled["tracking"]["rows"] if row.get("p") == 0]
    nvls_rows = [row for row in published.get("tracking", {}).get("rows", []) if row.get("p") == nvls_idx]
    nvls_sicc = {row["d"]: row.get("post") for row in nvls_rows if row.get("s") == "SICC"}
    nvls_cdyn = {row["d"]: row.get("post") for row in nvls_rows if row.get("s") == "CDYN"}
    nvls_vmin = _nvls_vmin_map(published, nvls_idx)
    vmin, sicc, cdyn = [], [], []
    for row in rows:
        section = row.get("s")
        if section == "Vmin":
            val, method = _interp_with_method(nvls_vmin.get(row["d"], []), float(row["f"]))
            vmin.append({**row, "nvls": val, "nvls_method": method, "nvls_interp": method == "interpolated"})
        elif section == "SICC":
            sicc.append({**row, "nvls": nvls_sicc.get(row["d"])})
        elif section == "CDYN":
            cdyn.append({**row, "nvls": nvls_cdyn.get(row["d"])})
    return {"Vmin": vmin, "SICC": sicc, "CDYN": cdyn}


def _supplement_values() -> list[dict]:
    from tracking_rollup_preview import read_model
    rows = read_model(MODEL)
    normalized = {}
    for row in rows:
        if row.get("parameter") != "SICC":
            continue
        key = (str(row.get("domain_source", "")).casefold(), str(row.get("variant", "")).upper())
        if row.get("candidate_value") is not None:
            normalized[key] = float(row["candidate_value"])
    checked = []
    for (domain, variant), expected in PRESI_EXPECTED.items():
        actual = normalized.get((domain.casefold(), variant))
        if actual is None or not math.isclose(actual, expected, rel_tol=0, abs_tol=1e-9):
            raise ValueError(f"WW46/Moshe Pre-Si check failed for {domain} {variant}: expected {expected}, found {actual}")
        checked.append({"domain": domain, "variant": variant, "value": actual})
    return checked


def _write_tracking_csv(path: Path, records: dict) -> int:
    fields = ["Section", "Domain", "Corner", "Flow", "FrequencyGHz", "PreSi", "PreSiMethod", "PostSiNVLAX", "PostSiNVLS",
              "NVLSFrequencyMethod", "GapFraction", "GBmV", "Limiter", "S2T", "N"]
    count = 0
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for section in ("Vmin", "SICC", "CDYN"):
            for row in records[section]:
                writer.writerow({"Section": section, "Domain": row.get("d"), "Corner": row.get("c", ""), "Flow": row.get("fl", ""),
                                 "FrequencyGHz": row.get("f", ""), "PreSi": row.get("pre", ""), "PreSiMethod": row.get("pm", ""),
                                 "PostSiNVLAX": row.get("post", ""), "PostSiNVLS": row.get("nvls", ""),
                                 "NVLSFrequencyMethod": row.get("nvls_method", ""), "GapFraction": row.get("gap", ""),
                                 "GBmV": row.get("gb", ""), "Limiter": row.get("lim", ""), "S2T": row.get("s2t", ""), "N": row.get("n", "")})
                count += 1
    return count


def build_deck(published: dict, pooled: dict, nvls_idx: int, ax_indices: list[int], output_dir: Path,
               template: Path, source_info: dict) -> tuple[Path, dict]:
    records = _tracking_records(pooled, published, nvls_idx)
    deck = rollup.Deck(published, ax_indices, nvls_idx, nvls_idx, nvls_idx, "WW46", template)
    deck.hx = []  # this comparison is strictly NVLAX versus the requested NVLS 03U3 program
    deck.title_slide()
    title_slide = deck.prs.slides[0]
    for placeholder in title_slide.placeholders:
        if placeholder.placeholder_format.idx == 1:
            source_rows = source_info.get("source_rows", {})
            source_detail = ", ".join(f"{name} {count} rows" for name, count in source_rows.items())
            paragraph = placeholder.text_frame.add_paragraph()
            paragraph.text = f"Tracking tables rebuilt from current weekly CSVs: {source_detail}"
            paragraph.font.size = Pt(11)
            break
    deck.summary_slides()
    published_at = str(published.get("_build", {}).get("published", "published dashboard"))[:16].replace("T", " ")
    source_detail = ", ".join(f"{name}: {count}" for name, count in source_info.get("source_rows", {}).items())
    note = (f"VF/summary: published dashboard {published_at}; tracking tables: current weekly CSVs ({source_detail}). "
            "Pre-Si WW46; Moshe supplement fills blanks only. NVLS * = in-range interpolation; no extrapolation. Gap/GB/Limiter: NVLAX only.")
    # the tracking tables follow the data overview, ahead of the VF-curve slides
    pages = tracking_slides.add_tracking_slides(deck.prs, rollup.pb._content_slide, records, ax_label="NVLAX", cmp_label="NVLS",
                                                footnote=note, domain_order=DOMAIN_ORDER)
    curve_log = []
    for domain in rollup.DOMAINS:
        if domain in published.get("vmin", {}):
            deck.domain_slide(domain, curve_log)
    output_dir.mkdir(parents=True, exist_ok=True)
    ppt_path = deck.save(output_dir)
    csv_path = output_dir / "tracking_dashboard_rows.csv"
    csv_rows = _write_tracking_csv(csv_path, records)
    return ppt_path, {"table_pages": pages, "table_row_counts": {key: len(records[key]) for key in records},
                      "csv_rows": csv_rows, "curve_domain_slides": len(curve_log), "curve_log": curve_log,
                      "tracking_csv": str(csv_path)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html", type=Path, default=PUBLISHED_HTML, help="Published report HTML providing NVLS 03U3 and curve slide data")
    parser.add_argument("--template", type=Path, default=TEMPLATE)
    parser.add_argument("--out-root", type=Path, default=OUTPUT_ROOT)
    args = parser.parse_args()
    published = rollup.load_d0(args.html)
    ax_indices = [_program_index(published, r"NVLAX62A0H25M00S\d+", "25M0"),
                  _program_index(published, r"NVLAX62A0H25M10S\d+", "25M1")]
    nvls_idx = _program_index(published, r"NVLS763C0H03U30S645", "NVLS 03U3")
    source_programs = [published["programs"][idx]["name"] for idx in ax_indices]
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_dir = args.out_root / f"tracking_ppt_dry_run_{timestamp}"
    if output_dir.exists():
        raise FileExistsError(f"Dry-run output directory already exists: {output_dir}")
    output_dir.mkdir(parents=True)
    import tempfile
    with tempfile.TemporaryDirectory(prefix="nvlax_tracking_ppt_") as work:
        pooled, source_info = build_pooled_payload(source_programs, Path(work))
        supplement = _supplement_values()
        ppt_path, deck_info = build_deck(published, pooled, nvls_idx, ax_indices, output_dir, args.template, source_info)
    manifest = {
        "created_local": datetime.now().isoformat(timespec="seconds"),
        "mode": "dry-run; no publish; no input/model modifications",
        "presentation_scope": "full rollup deck with VF curves plus Parametric dashboard Vmin/SICC/CDYN tables",
        "ax_programs_pooled": source_programs,
        "nvls_program": published["programs"][nvls_idx]["name"],
        "presi_model": "WW46",
        "vf_chart_source": "published dashboard D0 (not rebuilt from the current weekly CSVs)",
        "vf_chart_source_build": published.get("_build", {}).get("published"),
        "tracking_table_source": "fresh pooled builder run from current M0 and M1 weekly CSVs plus FV/CDYN sidecars",
        "presi_sicc_values_verified": supplement,
        "source_inputs": {**source_info, "published_html": str(args.html), "template": str(args.template),
                          "model": str(MODEL), "model_sha256": _hash(MODEL), "supplement": str(PD_ROOT / "local_review" / "presi_sicc_mapping" / "presi_sicc_supplement.csv"),
                          "supplement_sha256": _hash(PD_ROOT / "local_review" / "presi_sicc_mapping" / "presi_sicc_supplement.csv"),
                          "weekly_csv_sha256": {str(path): _hash(path) for path in SOURCE_FILES.values()}},
        "pptx": str(ppt_path),
        "pptx_sha256": _hash(ppt_path),
        **deck_info,
    }
    manifest_path = output_dir / "run_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"pptx": str(ppt_path), "manifest": str(manifest_path), "rows": manifest["table_row_counts"],
                      "pages": manifest["table_pages"], "curve_domain_slides": manifest["curve_domain_slides"],
                      "presi_sicc_values_verified": supplement}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
