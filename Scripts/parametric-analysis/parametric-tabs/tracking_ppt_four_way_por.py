"""Build a four-cohort NVLAX POR PowerPoint from the published dashboard payload.

The deck compares pooled NVLAX 25M0+25M1 against the latest published NVLHX,
NVLS 03U, and NVLP class TPs. Source tables are not modified or republished.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import sys
from datetime import datetime
from pathlib import Path

from pptx.chart.data import XyChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION, XL_MARKER_STYLE
from pptx.enum.text import PP_ALIGN
from pptx.util import Emu, Inches, Pt

HERE = Path(__file__).resolve().parent
PD_ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
import build_nvls_nvlax_rollup as rollup  # noqa: E402
import tracking_ppt_dry_run as prior  # noqa: E402

PUBLISHED_HTML = Path(r"R:\Products\NVL\NVL-AX\Parametric tools automation\Published\NVLAX_Parametric_Tracking_LATEST.html")
TEMPLATE = Path(r"R:\Products\NVL\NVL-AX\Parametric tools automation\Parametric dashboard\2026_46_NVL-AX_Parametric_rollup.pptx")
OUTPUT_ROOT = Path(r"R:\Products\NVL\NVL-AX\Parametric tools automation\Parametric dashboard")
AX_PATTERNS = (r"NVLAX62A0H25M00S\d+", r"NVLAX62A0H25M10S\d+")
REF_PATTERNS = (
    ("NVLHX", r"NVLHX66C0H13K00S\d+"),
    ("NVLS 03U", r"NVLS763C0H03U30S\d+"),
    ("NVLP", r"NVLPM69B0H37C00S\d+"),
)
LABELS = ["NVLAX 25M0+25M1 pooled", "NVLHX", "NVLS 03U", "NVLP"]
COLORS = ["#1f77b4", "#9467bd", "#ff7f0e", "#2ca02c"]
MARKERS = [XL_MARKER_STYLE.CIRCLE, XL_MARKER_STYLE.DIAMOND, XL_MARKER_STYLE.TRIANGLE, XL_MARKER_STYLE.SQUARE]
DOMAINS = ["CR", "Atom", "Ring", "GT", "SA-Atom", "SAC", "SACD", "SADPU", "SAN", "SAIOC", "SAME", "SAPS", "SAQ"]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _program_index(data: dict, pattern: str, label: str) -> int:
    hits = [i for i, program in enumerate(data["programs"]) if __import__("re").fullmatch(pattern, program["name"])]
    if len(hits) != 1:
        raise ValueError(f"Expected exactly one {label} TP matching {pattern!r}; found {len(hits)}")
    return hits[0]


def _display_name(name: str) -> str:
    return rollup.Deck._short_name(name)


def _points(payload: dict, key: str, program_idx: int | None = None, limit: int = 2500) -> list[tuple[float, float]]:
    entry = payload.get("sicc", {}).get("series", {}).get(key)
    if not entry:
        return []
    out: list[tuple[float, float]] = []
    for point in entry.get("d", []):
        if len(point) < 3 or (program_idx is not None and point[1] != program_idx):
            continue
        try:
            y, x = float(point[0]), float(point[2])
        except (TypeError, ValueError):
            continue
        if math.isfinite(x) and math.isfinite(y) and y > 0:
            out.append((x, y))
            if len(out) >= limit:
                break
    return out


def _add_scatter(slide, key: str, title: str, payloads: list[dict], indices: list[int | None], x: float, y: float,
                 w: float, h: float) -> int:
    chart_data = XyChartData()
    counts = []
    for label, payload, index in zip(LABELS, payloads, indices):
        pts = _points(payload, key, index)
        counts.append(len(pts))
        series = chart_data.add_series(label)
        for upm, sicc in pts:
            series.add_data_point(upm, sicc)
    if not any(counts):
        return 0
    shape = slide.shapes.add_chart(XL_CHART_TYPE.XY_SCATTER, Inches(x), Inches(y), Inches(w), Inches(h), chart_data)
    chart = shape.chart
    chart.has_legend = True
    chart.legend.position = XL_LEGEND_POSITION.BOTTOM
    chart.legend.include_in_layout = False
    chart.category_axis.has_major_gridlines = True
    chart.value_axis.has_major_gridlines = True
    chart.category_axis.minimum_scale = 0.6
    chart.category_axis.maximum_scale = 1.1
    chart.category_axis.major_unit = 0.1
    chart.category_axis.tick_labels.font.size = Pt(8)
    chart.value_axis.tick_labels.font.size = Pt(8)
    for series, color, marker in zip(chart.series, COLORS, MARKERS):
        series.marker.style = marker
        series.marker.size = 3
        series.format.line.fill.background()
        series.format.fill.solid()
        series.format.fill.fore_color.rgb = RGBColor.from_string(color.lstrip("#"))
    rollup.pb._textbox(slide, title, int(Inches(x)), int(Inches(y - 0.28)), int(Inches(w)), int(Inches(0.26)),
                       size=10, bold=True, align=PP_ALIGN.CENTER)
    rollup.pb._textbox(slide, "UPM normalized to PRQ target", int(Inches(x)), int(Inches(y + h)), int(Inches(w)), int(Inches(0.18)),
                       size=8, align=PP_ALIGN.CENTER)
    return sum(counts)


def _add_four_way_scatter_chapter(prs, datasets: list[dict], indices: list[int | None]) -> dict:
    definitions = [
        ("CDIE domains", [
            ("Core", "system_at_ref|IA* (all cores)"),
            ("Atom", "system_at_ref|AT* (all atoms)"),
            ("Ring", "system_at_ref|CCFA"),
            ("SA-Atom", "system_at_ref|LPATOMB"),
        ], [(0.45, 2.0), (6.85, 2.0), (0.45, 4.65), (6.85, 4.65)], (6.0, 2.2)),
        ("GT and HUB", [
            ("GT", "system_at_ref|GT"),
            ("HUB / NPU", "system_at_ref|NPU"),
        ], [(0.6, 2.2), (6.8, 2.2)], (5.9, 4.2)),
    ]
    result = {}
    for title, items, positions, size in definitions:
        slide = rollup.pb._content_slide(prs, f"SICC system at ref vs UPM — {title}")
        total = 0
        for (domain, key), (x, y) in zip(items, positions):
            total += _add_scatter(slide, key, f"{domain}: SICC system at ref vs UPM", datasets, indices, x, y, *size)
        rollup.pb._note(slide, "Native Excel-linked XY charts; each series is the system-at-ref SICC against normalized per-unit UPM")
        result[title] = {"charts": len(items), "points": total}
    return result


def _summary_slide(prs, pooled: dict, published: dict, ax_indices: list[int], ref_indices: list[int], ref_names: list[str]) -> None:
    slide = rollup.pb._content_slide(prs, "POR cohort overview")
    rows = []
    ax_units = pooled.get("overview", {}).get("units", [])
    ax_total = sum(u.get("rows", 0) for u in ax_units if u.get("p") == 0)
    ax_good = sum(u.get("good", 0) for u in ax_units if u.get("p") == 0)
    rows.append({"c": [LABELS[0], "NVLAX62A0H25M00S648 + NVLAX62A0H25M10S649", str(ax_total), str(ax_good)]})
    for idx, name, full_name in zip(ref_indices, LABELS[1:], ref_names):
        units = [u for u in published.get("overview", {}).get("units", []) if u.get("p") == idx]
        total = sum(u.get("rows", 0) for u in units)
        good = sum(u.get("good", 0) for u in units)
        rows.append({"c": [name, full_name, str(total), str(good)]})
    rollup.pb._add_table(slide, ["Cohort", "Exact TP(s)", "Units / rows", "Good ES units"], rows,
                         rollup.pb.LEFT, rollup.pb.TOP, rollup.pb.RIGHT - rollup.pb.LEFT, 14)
    names = ["NVLAX 25M0 + 25M1 pooled", *ref_names]
    body = slide.shapes.add_textbox(Emu(381000), Emu(4300000), Emu(11000000), Emu(1200000))
    body.text_frame.text = "\n".join(f"• {label}: {name}" for label, name in zip(LABELS, names))
    body.text_frame.paragraphs[0].font.size = Pt(13)


def _tracking_records(pooled: dict, published: dict, indices: list[int | None]) -> dict[str, list[dict]]:
    out = {"Vmin": [], "SICC": [], "CDYN": []}
    pool_rows = [r for r in pooled.get("tracking", {}).get("rows", []) if r.get("p") == 0]
    pub_rows = published.get("tracking", {}).get("rows", [])
    vmin_maps = []
    for idx in indices[1:]:
        vmap = {}
        for domain, dom in published.get("vmin", {}).items():
            vmap[domain] = [(r["f"], r["v"]) for r in rollup.vmin_rows(published, dom, {idx})]
        vmin_maps.append(vmap)
    for row in pool_rows:
        section = row.get("s")
        vals = [row.get("post")]
        methods = ["pooled"]
        if section == "Vmin":
            for vmap in vmin_maps:
                val, method = prior._interp_with_method(vmap.get(row["d"], []), float(row["f"]))
                vals.append(val)
                methods.append(method)
        else:
            for idx in indices[1:]:
                match = next((r for r in pub_rows if r.get("p") == idx and r.get("s") == section and r.get("d") == row.get("d")), None)
                vals.append(match.get("post") if match else None)
                methods.append("exact" if match else "not available")
        out[section].append({**row, "cohort_values": vals, "comparison_methods": methods})
    return out


def _tracking_slides(prs, records: dict[str, list[dict]], ref_names: list[str], published_stamp: str) -> dict:
    heads = LABELS
    summary = {"Vmin": 0, "SICC_CDYN": 0}
    foot = f"Published dashboard source: {published_stamp}. NVLAX cohort is pooled from current 25M0 and 25M1 weekly CSV rows; comparison values come from the dashboard payload. * Vmin values are interpolated in-range only."
    vrows = records["Vmin"]
    for page_no, start in enumerate(range(0, len(vrows), 16), 1):
        page = vrows[start:start + 16]
        slide = rollup.pb._content_slide(prs, f"Four-way POR tracking — Vmin ({page_no})")
        rows = []
        for r in page:
            desc = " / ".join(x for x in (r.get("c") or "", r.get("fl") or "", f"{r.get('f', 0):.3f} GHz") if x)
            rows.append({"c": [r.get("d", ""), desc, *[prior._fmt(v, 3) for v in r["cohort_values"]],
                               prior._fmt(r.get("pre"), 3), prior._fmt_gap(r.get("gap")), prior._fmt(r.get("gb"), 1), r.get("lim") or "n/a"]})
        headers = ["Domain", "Corner / Flow / Freq", *heads, "Pre-Si AX", "Gap AX", "GB AX mV", "AX limiter"]
        rollup.pb._add_table(slide, headers, rows, rollup.pb.LEFT, rollup.pb.TOP,
                             rollup.pb.RIGHT - rollup.pb.LEFT, 8.5)
        rollup.pb._textbox(slide, foot, rollup.pb.LEFT, rollup.pb.BOTTOM - 250000,
                           rollup.pb.RIGHT - rollup.pb.LEFT, 200000, size=8, align=PP_ALIGN.LEFT)
        summary["Vmin"] += 1
    other = [(s, r) for s in ("SICC", "CDYN") for r in records[s]]
    if other:
        slide = rollup.pb._content_slide(prs, "Four-way POR tracking — SICC and CDYN")
        rows = []
        for section, r in other:
            rows.append({"c": [section, r.get("d", ""), *[prior._fmt(v, 3) for v in r["cohort_values"]],
                               prior._fmt(r.get("pre"), 3), prior._fmt_gap(r.get("gap")), prior._fmt(r.get("s2t"), 3)]})
        headers = ["Metric", "Domain", *heads, "Pre-Si AX", "Gap AX", "S2T AX"]
        rollup.pb._add_table(slide, headers, rows, rollup.pb.LEFT, rollup.pb.TOP,
                             rollup.pb.RIGHT - rollup.pb.LEFT, 10)
        rollup.pb._textbox(slide, foot, rollup.pb.LEFT, rollup.pb.BOTTOM - 250000,
                           rollup.pb.RIGHT - rollup.pb.LEFT, 200000, size=8, align=PP_ALIGN.LEFT)
        summary["SICC_CDYN"] = 1
    return summary


def _vf_slides(prs, datasets: list[dict], indices: list[int | None], ref_names: list[str], pid: str) -> list[dict]:
    curves = []
    for domain in rollup.DOMAINS:
        source = datasets[0] if domain in datasets[0].get("vmin", {}) else None
        if source is None:
            continue
        dom = source["vmin"][domain]
        series = []
        for label, data, idx, color in zip(LABELS, datasets, indices, COLORS):
            d = data.get("vmin", {}).get(domain)
            if not d:
                continue
            rows = rollup.vmin_rows(data, d, {idx})
            if rows:
                series.append({"name": label, "color": color, "dash": False,
                               "pts": [[r["f"], r["v"], r.get("median", False), r.get("extrap", False)] for r in rows]})
        _token, pre = rollup.presi_points(datasets[0], dom, pid)
        if series and pre:
            series.append({"name": f"VF PreSi {pid}", "color": rollup.C_PRESI, "dash": True,
                           "pts": [[p[0], p[1], False, False] for p in pre]})
        title_dom = {"name": domain, "ylab": "Vmin @ UPM target [V]" if dom.get("upm") else "Median Vmin [V]",
                     "upm": dom.get("upm"), "series": series, "pu": dom.get("pu"), "die": dom.get("die"), "target": dom.get("target")}
        slide = rollup.pb._content_slide(prs, f"{domain} VF curve — four-cohort POR")
        rollup._set_key_message(slide, "")
        rollup.pb._vf_chart(slide, title_dom, rollup.pb.LEFT, rollup.pb.TOP,
                            rollup.pb.RIGHT - rollup.pb.LEFT, rollup.pb.BOTTOM - rollup.pb.TOP)
        rollup.pb._note(slide, f"{dom.get('pu')} / {dom.get('die')}; UPM {dom.get('upm')}; target {dom.get('target')}; all four cohorts shown where data are available")
        curves.append({"domain": domain, "series": len(series), "point_count": sum(len(s["pts"]) for s in series)})
    return curves


def _write_tracking_csv(path: Path, records: dict[str, list[dict]]) -> int:
    headers = ["Section", "Domain", "Corner", "Flow", "FrequencyGHz", *LABELS, "PreSiAX", "GapAX", "GBAXmV", "LimiterAX", "S2TAX"]
    count = 0
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        for section in ("Vmin", "SICC", "CDYN"):
            for row in records[section]:
                values = row["cohort_values"]
                writer.writerow({"Section": section, "Domain": row.get("d"), "Corner": row.get("c", ""), "Flow": row.get("fl", ""),
                                 "FrequencyGHz": row.get("f", ""), **dict(zip(LABELS, values)), "PreSiAX": row.get("pre", ""),
                                 "GapAX": row.get("gap", ""), "GBAXmV": row.get("gb", ""), "LimiterAX": row.get("lim", ""), "S2TAX": row.get("s2t", "")})
                count += 1
    return count


def build_deck(published: dict, pooled: dict, ax_indices: list[int], ref_indices: list[int], ref_names: list[str],
               output_dir: Path, source_info: dict) -> tuple[Path, dict]:
    idxs: list[int | None] = [0, *ref_indices]
    datasets = [pooled, published, published, published]
    names = [published["programs"][i]["name"] for i in ref_indices]
    records = _tracking_records(pooled, published, idxs)
    prs = rollup.Presentation(str(TEMPLATE))
    rollup.pb._drop_template_slides(prs)
    title = prs.slides.add_slide(rollup.pb._layout(prs, "Title Slide"))
    for placeholder in title.placeholders:
        if placeholder.placeholder_format.idx == 0:
            placeholder.text_frame.text = "NVLAX 25M0+25M1 vs NVLHX / NVLS 03U / NVLP — POR"
        elif placeholder.placeholder_format.idx == 1:
            placeholder.text_frame.text = f"Built {datetime.now():%Y-%m-%d} | Dashboard source {published.get('_build', {}).get('published', 'current published payload')} | PreSi WW46"
    _summary_slide(prs, pooled, published, ax_indices, ref_indices, names)
    stamp = str(published.get("_build", {}).get("published", "current published payload"))[:16].replace("T", " ")
    tracking_pages = _tracking_slides(prs, records, names, stamp)
    scatter_pages = _add_four_way_scatter_chapter(prs, datasets, idxs)
    curve_pages = _vf_slides(prs, datasets, idxs, names, "WW46")
    output_dir.mkdir(parents=True, exist_ok=True)
    out = output_dir / f"2026_52_NVL-AX_25M0-25M1_NVLHX_NVLS03U_NVLP_POR_{datetime.now():%Y%m%d_%H%M%S}.pptx"
    prs.save(out)
    csv_path = output_dir / "tracking_four_way_rows.csv"
    csv_count = _write_tracking_csv(csv_path, records)
    return out, {"slide_count": len(prs.slides), "tracking_pages": tracking_pages, "sicc_upm_pages": scatter_pages,
                 "vf_curve_slides": curve_pages, "tracking_csv": str(csv_path), "tracking_csv_rows": csv_count}


def main() -> int:
    import argparse
    import tempfile
    global TEMPLATE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html", type=Path, default=PUBLISHED_HTML)
    parser.add_argument("--template", type=Path, default=TEMPLATE)
    parser.add_argument("--out-root", type=Path, default=OUTPUT_ROOT)
    args = parser.parse_args()
    TEMPLATE = args.template
    published = rollup.load_d0(args.html)
    ax_indices = [_program_index(published, pattern, f"NVLAX M{index}") for index, pattern in enumerate(AX_PATTERNS)]
    ref_indices = [_program_index(published, pattern, label) for label, pattern in REF_PATTERNS]
    source_programs = [published["programs"][i]["name"] for i in ax_indices]
    ref_names = [published["programs"][i]["name"] for i in ref_indices]
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_dir = args.out_root / f"four_way_por_{stamp}"
    if output_dir.exists():
        raise FileExistsError(output_dir)
    with tempfile.TemporaryDirectory(prefix="nvlax_four_way_") as work:
        pooled, source_info = prior.build_pooled_payload(source_programs, Path(work))
        pptx, deck_info = build_deck(published, pooled, ax_indices, ref_indices, ref_names, output_dir, source_info)
    manifest = {
        "created_local": datetime.now().isoformat(timespec="seconds"),
        "mode": "review-only; no publish; no input/model modifications",
        "cohorts": dict(zip(LABELS, [source_programs, *[[name] for name in ref_names]])),
        "dashboard_build": published.get("_build", {}),
        "published_html": str(args.html),
        "published_html_sha256": _sha256(args.html),
        "weekly_csv_sha256": {str(p): _sha256(p) for p in prior.SOURCE_FILES.values()},
        "pooled_ax_source": source_info,
        "pptx": str(pptx),
        "pptx_sha256": _sha256(pptx),
        **deck_info,
    }
    manifest_path = output_dir / "run_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"pptx": str(pptx), "manifest": str(manifest_path), "cohorts": manifest["cohorts"],
                      "slide_count": deck_info["slide_count"], "tracking_csv_rows": deck_info["tracking_csv_rows"],
                      "scatter_chapter": deck_info["sicc_upm_pages"]}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
