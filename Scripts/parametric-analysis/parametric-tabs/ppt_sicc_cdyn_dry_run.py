"""DRY RUN - SICC and CDYN slides for the NVLAX Parametric report PPT export (review only).

Reads the D0 payload of a built report (no production script is changed, nothing is published) and writes, into a local
review folder only:
  * sample deck  (rollup template, same layout/fonts/colours as the tracking slides)
  * audit CSV    (every program x domain: Pre-Si, raw, tester @ ref, system @ ref, S2T, coverage flags)
  * coverage CSV (which programs have SICC / CDYN data)

Slides (selected program):
  A  SICC   table  : Pre-Si | Raw | Tester @ ref | System @ ref | Gap | S2T | Next steps | Help needed
  B  SICC   charts : Pre-Si vs Raw vs Tester @ ref vs System @ ref per domain (CPU/SA scale and GT/NPU scale)
  C  CDYN   table  : Pre-Si | Tester @ ref (primary, gap coloured) | Gap | System @ ref (small, grey) | S2T | n
  D  CDYN   trend  : per domain across the TPs that have CDYN: Pre-Si, Tester @ ref, System @ ref

Tester @ ref CDYN in the tracking rows is derived as System @ ref / S2T (the S2T is static per domain, so this is exact up to
rounding).  The production implementation should read the CDYN_TESTER_AT_REF column directly.

Usage:  python ppt_sicc_cdyn_dry_run.py [--html FILE] [--program NAME] [--out DIR]
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from pptx import Presentation                                    # noqa: E402
from pptx.chart.data import CategoryChartData                    # noqa: E402
from pptx.dml.color import RGBColor                              # noqa: E402
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION, XL_MARKER_STYLE   # noqa: E402
from pptx.enum.text import PP_ALIGN                              # noqa: E402
from pptx.util import Emu, Pt                                    # noqa: E402

import ppt_builder                                               # noqa: E402  (read-only reuse of the helpers)
import tracking_slides as ts                                     # noqa: E402

ROOT = HERE.parents[2]
TEMPLATE = Path(r"R:\Products\NVL\NVL-AX\Parametric tools automation\2026_42_NVL-AX_Parametric_rollup.pptx")
CANDIDATES = [ROOT / "full_1219_cap10000", ROOT / "local_review" / "full_scratch", ROOT / "Published"]
SICC_ORDER = ["CR", "Ring", "Atom", "SA-Atom", "NPU", "GT", "DE", "Media", "IPU"]
CDYN_ORDER = ["CR", "Atom", "GT", "SA-Atom"]
C_PRESI, C_RAW, C_TESTER, C_SYSTEM = "00A651", "7F7F7F", "1F77B4", "D62728"
GREY_TXT = RGBColor(0x7F, 0x7F, 0x7F)

SICC_COLS = ["Domain", "Pre-Si", "Tester @ ref", "System @ ref", "Gap [%]", "S2T", "Next steps", "Help needed"]
SICC_W = [1100000, 1100000, 1300000, 1300000, 950000, 800000, 3000000, 1688560]
S2T_MIN = 0.5   # below this the S2T is a SRAM-like / non-tester-equivalent factor: tester @ ref is not shown (as in the reference deck)
CDYN_COLS = ["Domain", "Pre-Si [nF]", "Tester @ ref [nF]", "Gap [%]", "System @ ref [nF]", "S2T", "Units", "Next steps", "Help needed"]
CDYN_W = [1100000, 1000000, 1350000, 850000, 1250000, 700000, 700000, 2700000, 1688560]


# ------------------------------------------------------------------ input
def newest_report(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit)
    found = [p for d in CANDIDATES if d.exists() for p in d.rglob("*parametric_tabs*.html") if "ALL" in p.name or "LATEST" in p.name]
    if not found:
        raise SystemExit("no built report found; pass --html")
    return max(found, key=lambda p: p.stat().st_mtime)


def load_d0(path: Path) -> dict:
    text = path.read_text(encoding="utf-8", errors="replace")
    mark = "const D0 = "
    data, _ = json.JSONDecoder().raw_decode(text, text.index(mark) + len(mark))
    return data


def _num(x):
    return float(x) if isinstance(x, (int, float)) else None


def build_records(d0: dict) -> tuple[list[dict], list[dict]]:
    """SICC and CDYN records per (program, domain)."""
    programs = d0["programs"]
    rows = d0["tracking"]["rows"]
    stats: dict[tuple, dict] = {}
    for it in d0["issues"]["ss"]:
        if it.get("q") != "SICC" or "SRAM" in str(it.get("k", "")).upper():
            continue
        stats.setdefault((it["p"], it["d"], it["ms"]), it)   # first non-SRAM item per measure, as the tracking rows do
    sicc, cdyn = [], []
    for r in rows:
        if r["s"] == "SICC":
            g = lambda ms: (stats.get((r["p"], r["d"], ms)) or {}).get("v")
            system, s2t = r.get("post"), r.get("s2t")
            tester = system / s2t if system and s2t and s2t >= S2T_MIN else None   # derived; production reads the tester column
            sicc.append({"p": r["p"], "program": programs[r["p"]]["name"], "d": r["d"], "pre": r.get("pre"), "raw": g("raw_V1"),
                         "tester": tester, "system": system, "gap_system": r.get("gap"),
                         "gap_tester": (tester / r["pre"] - 1) if tester and r.get("pre") else None,
                         "s2t": r.get("s2t"), "n": r.get("n"), "cross": programs[r["p"]].get("cross", False)})
        elif r["s"] == "CDYN":
            system, s2t, pre = r.get("post"), r.get("s2t"), r.get("pre")
            tester = system / s2t if system and s2t else None   # derived; production reads CDYN_TESTER_AT_REF directly
            cdyn.append({"p": r["p"], "program": programs[r["p"]]["name"], "d": r["d"], "pre": pre, "tester": tester,
                         "system": system, "gap_tester": (tester / pre - 1) if tester and pre else None,
                         "gap_system": r.get("gap"), "s2t": s2t, "n": r.get("n"), "method": r.get("pom")})
    return sicc, cdyn


# ------------------------------------------------------------------ audit
def write_audit(out: Path, d0: dict, sicc: list[dict], cdyn: list[dict]) -> None:
    fields = ["metric", "program", "domain", "pre_si", "raw", "tester_at_ref", "system_at_ref", "gap_tester", "gap_system", "s2t",
              "units", "tester_source", "flags"]
    with open(out / "sicc_cdyn_audit.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(fields)
        for metric, recs in (("SICC", sicc), ("CDYN", cdyn)):
            for r in recs:
                flags = [n for n, v in (("no Pre-Si", r.get("pre")), ("no tester", r.get("tester")), ("no S2T", r.get("s2t"))) if v is None]
                w.writerow([metric, r["program"], r["d"], r.get("pre"), r.get("raw"), r.get("tester"), r.get("system"),
                            r.get("gap_tester"), r.get("gap_system"), r.get("s2t"), r.get("n"),
                            "measured" if metric == "SICC" else "derived system/S2T", ";".join(flags)])
    sc, cc = {r["p"] for r in sicc}, {r["p"] for r in cdyn}
    with open(out / "sicc_cdyn_coverage.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["program", "tag", "cross_product", "units", "sicc_rows", "cdyn_rows"])
        for i, p in enumerate(d0["programs"]):
            w.writerow([p["name"], p.get("tag"), p.get("cross"), p.get("units"),
                        sum(r["p"] == i for r in sicc), sum(r["p"] == i for r in cdyn)])


# ------------------------------------------------------------------ slide pieces
def _order(recs, order):
    rank = {d: i for i, d in enumerate(order)}
    return sorted(recs, key=lambda r: rank.get(r["d"], 99))


def _header(table, cols):
    for c, h in enumerate(cols):
        ts._cell(table.cell(0, c), h, size=11, bold=True, color=ts.WHITE, fill=ts.HEADER_BLUE)


def _sicc_table_slide(prs, recs, program, model, tol):
    slide = ppt_builder._content_slide(prs, "Parametric dashboard - SICC")
    ts._title(slide)
    recs = _order(recs, SICC_ORDER)
    shape, table = ts._new_table(slide, len(recs) + 1, SICC_W, ts.SICC_TOP, ts.SICC_HEADER_H, ts.SICC_ROW_H)
    _header(table, SICC_COLS)
    for r, rec in enumerate(recs, start=1):
        vals = [rec["d"], ts.fmt(rec.get("pre"), 3), ts.fmt(rec.get("tester"), 3),
                ts.fmt(rec.get("system"), 3), ts.fmt_gap(rec.get("gap_system")), ts.fmt(rec.get("s2t"), 3), "", ""]
        for c, text in enumerate(vals):
            if c == 0:
                ts._cell(table.cell(r, c), text, size=10, bold=True, color=ts.DOMAIN_BLUE)
            else:
                ts._cell(table.cell(r, c), text, size=10, fill=ts._gap_fill(rec.get("gap_system"), tol) if c == 3 else ts.WHITE)
    ts._legend(slide, "system @ ref")
    ts._note(slide, ts.SICC_TOP + ts.SICC_HEADER_H + ts.SICC_ROW_H * len(recs) + 64008, sum(SICC_W))
    ts._footnote(slide, f"Post-Si: {program}; Pre-Si: {model} model. SICC V1 at the UPM target. Gap = (System @ ref - Pre-Si) / Pre-Si, "
                        f"green within +/-{tol * 100:g}%. S2T = System @ ref / Tester @ ref; tester not shown where S2T < {S2T_MIN} (SRAM-like factor).")


def _bar_chart(slide, recs, x, y, w, h, title):
    cd = CategoryChartData(number_format="0.00")
    cd.categories = [r["d"] for r in recs]
    cols = []
    for name, key, color in (("Pre-Si", "pre", C_PRESI), ("Tester @ ref", "tester", C_TESTER), ("System @ ref", "system", C_SYSTEM)):
        vals = [_num(r.get(key)) for r in recs]
        if any(v is not None for v in vals):
            cd.add_series(name, vals)
            cols.append(color)
    chart = slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Emu(x), Emu(y), Emu(w), Emu(h), cd).chart
    chart.font.size = Pt(10)
    chart.has_title = True
    chart.chart_title.text_frame.text = title
    chart.chart_title.text_frame.paragraphs[0].runs[0].font.size = Pt(12)
    chart.chart_title.text_frame.paragraphs[0].runs[0].font.bold = True
    chart.has_legend = True
    chart.legend.position = XL_LEGEND_POSITION.BOTTOM
    chart.legend.include_in_layout = False
    chart.value_axis.has_major_gridlines = True
    chart.value_axis.major_gridlines.format.line.color.rgb = RGBColor(0xD9, 0xD9, 0xD9)
    chart.value_axis.tick_labels.font.size = Pt(10)
    chart.category_axis.has_major_gridlines = False
    plot = chart.plots[0]
    plot.gap_width = 60
    plot.has_data_labels = True
    plot.data_labels.number_format = "0.0"
    plot.data_labels.number_format_is_linked = False
    plot.data_labels.font.size = Pt(8)
    plot.data_labels.position = XL_LABEL_POSITION.OUTSIDE_END
    for ser, color in zip(plot.series, cols):
        ser.format.fill.solid()
        ser.format.fill.fore_color.rgb = RGBColor.from_string(color)


def _sicc_chart_slide(prs, recs, program):
    slide = ppt_builder._content_slide(prs, "SICC - tester and system @ ref vs Pre-Si")
    recs = _order(recs, SICC_ORDER)
    small = [r for r in recs if r["d"] not in ("GT", "NPU")]
    large = [r for r in recs if r["d"] in ("GT", "NPU")]
    left, top, height = ppt_builder.LEFT, 1500000, 4500000
    total = ppt_builder.RIGHT - left
    _bar_chart(slide, small, left, top, int(total * 0.64), height, "SICC V1 @ UPM target - CPU and SA domains")
    _bar_chart(slide, large, left + int(total * 0.66), top, int(total * 0.34), height, "SICC V1 - NPU and GT")
    ppt_builder._textbox(slide, f"Post-Si: {program}. Values normalised to the PRQ UPM target.", 285436, ppt_builder.NOTE_Y, 11300000, 261610,
                         size=11, bold=True, align=PP_ALIGN.LEFT)


def _cdyn_table_slide(prs, recs, program, model, tol):
    slide = ppt_builder._content_slide(prs, "Parametric dashboard - CDYN (tester @ ref)")
    ts._title(slide)
    recs = _order(recs, CDYN_ORDER)
    shape, table = ts._new_table(slide, len(recs) + 1, CDYN_W, ts.SICC_TOP, ts.SICC_HEADER_H, ts.SICC_ROW_H)
    _header(table, CDYN_COLS)
    for r, rec in enumerate(recs, start=1):
        vals = [rec["d"], ts.fmt(rec.get("pre"), 2), ts.fmt(rec.get("tester"), 2), ts.fmt_gap(rec.get("gap_tester")),
                ts.fmt(rec.get("system"), 2), ts.fmt(rec.get("s2t"), 2), str(rec.get("n") or ""), "", ""]
        for c, text in enumerate(vals):
            if c == 0:
                ts._cell(table.cell(r, c), text, size=10, bold=True, color=ts.DOMAIN_BLUE)
            elif c == 2:
                ts._cell(table.cell(r, c), text, size=11, bold=True, fill=ts._gap_fill(rec.get("gap_tester"), tol))
            elif c in (4, 5):
                ts._cell(table.cell(r, c), text, size=8, color=GREY_TXT)   # secondary: system @ ref and its S2T multiplier
            else:
                ts._cell(table.cell(r, c), text, size=10)
    ts._legend(slide, "tester @ ref")
    ts._note(slide, ts.SICC_TOP + ts.SICC_HEADER_H + ts.SICC_ROW_H * len(recs) + 64008, sum(CDYN_W))
    ts._footnote(slide, f"Post-Si: {program}; Pre-Si: {model} model. CDYN V1 at the UPM target (median where the UPM fit is weak). "
                        f"Gap = (Tester @ ref - Pre-Si) / Pre-Si, green within +/-{tol * 100:g}%. System @ ref = Tester @ ref x S2T (shown for reference).")


def _line_chart(slide, label, cats, series, x, y, w, h):
    cd = CategoryChartData(number_format="0.0")
    cd.categories = cats
    for name, vals, _ in series:
        cd.add_series(name, vals)
    chart = slide.shapes.add_chart(XL_CHART_TYPE.LINE_MARKERS, Emu(x), Emu(y), Emu(w), Emu(h), cd).chart
    chart.font.size = Pt(9)
    chart.has_title = True
    chart.chart_title.text_frame.text = f"{label} CDYN [nF]"
    chart.chart_title.text_frame.paragraphs[0].runs[0].font.size = Pt(12)
    chart.chart_title.text_frame.paragraphs[0].runs[0].font.bold = True
    chart.has_legend = True
    chart.legend.position = XL_LEGEND_POSITION.BOTTOM
    chart.legend.include_in_layout = False
    chart.value_axis.major_gridlines.format.line.color.rgb = RGBColor(0xD9, 0xD9, 0xD9)
    chart.category_axis.tick_labels.font.size = Pt(8)
    for ser, (_, _, (color, width, marker)) in zip(chart.plots[0].series, series):
        ser.smooth = False
        ser.format.line.color.rgb = RGBColor.from_string(color)
        ser.format.line.width = Pt(width)
        ser.marker.style = marker
        ser.marker.size = 5 if marker != XL_MARKER_STYLE.NONE else 2
        if marker != XL_MARKER_STYLE.NONE:
            ser.marker.format.fill.solid()
            ser.marker.format.fill.fore_color.rgb = RGBColor.from_string(color)
            ser.marker.format.line.color.rgb = RGBColor.from_string(color)


def _cdyn_trend_slide(prs, recs, selected):
    slide = ppt_builder._content_slide(prs, "CDYN - tester @ ref vs Pre-Si across TPs")
    names = list(dict.fromkeys(r["program"] for r in sorted(recs, key=lambda r: r["p"])))
    labels = [n[12:15] if len(n) >= 15 else n for n in names]
    if len(set(labels)) != len(labels):
        labels = names
    left, top = ppt_builder.LEFT, 1500000
    gap = 120000
    w = (ppt_builder.RIGHT - left - gap) // 2
    h = (4500000 - gap) // 2
    for i, dom in enumerate(CDYN_ORDER):
        by = {r["program"]: r for r in recs if r["d"] == dom}
        pick = lambda key: [_num((by.get(n) or {}).get(key)) for n in names]
        series = [("Pre-Si", pick("pre"), (C_PRESI, 1.75, XL_MARKER_STYLE.NONE)),
                  ("Tester @ ref", pick("tester"), (C_TESTER, 2.5, XL_MARKER_STYLE.CIRCLE)),
                  ("System @ ref", pick("system"), (C_SYSTEM, 1.0, XL_MARKER_STYLE.NONE))]
        _line_chart(slide, dom, labels, series, left + (i % 2) * (w + gap), top + (i // 2) * (h + gap), w, h)
    ppt_builder._textbox(slide, f"TPs with CDYN data ({len(names)}); selected program: {selected}. Tester @ ref = System @ ref / S2T.",
                         285436, ppt_builder.NOTE_Y, 11300000, 261610, size=11, bold=True, align=PP_ALIGN.LEFT)


# ------------------------------------------------------------------ main
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--html")
    ap.add_argument("--program")
    ap.add_argument("--out")
    args = ap.parse_args()

    html = newest_report(args.html)
    print("input:", html, dt.datetime.fromtimestamp(html.stat().st_mtime))
    d0 = load_d0(html)
    sicc, cdyn = build_records(d0)
    cdyn_progs = sorted({r["p"] for r in cdyn})
    names = [p["name"] for p in d0["programs"]]
    if args.program:
        sel = names.index(args.program)
    else:
        sel = max(cdyn_progs, key=lambda p: (d0["programs"][p].get("tag") == "official", p))   # newest program that has CDYN
    program = names[sel]
    model = d0["tracking"].get("preSiModel", "")
    tol = float(d0["tracking"].get("tolerance") or 0.10)
    out = Path(args.out) if args.out else ROOT / "local_review" / f"ppt_sicc_cdyn_dry_run_{dt.date.today():%Y%m%d}"
    out.mkdir(parents=True, exist_ok=True)
    write_audit(out, d0, sicc, cdyn)

    prs = Presentation(str(TEMPLATE))
    ppt_builder._drop_template_slides(prs)
    _sicc_table_slide(prs, [r for r in sicc if r["p"] == sel], program, model, tol)
    _sicc_chart_slide(prs, [r for r in sicc if r["p"] == sel], program)
    _cdyn_table_slide(prs, [r for r in cdyn if r["p"] == sel], program, model, tol)
    _cdyn_trend_slide(prs, [r for r in cdyn if not r.get("cross")], program)
    deck = out / "SICC_CDYN_dry_run.pptx"
    prs.save(str(deck))
    print("selected program:", program, "| SICC rows", sum(r["p"] == sel for r in sicc), "| CDYN rows", sum(r["p"] == sel for r in cdyn))
    print("programs with CDYN:", len(cdyn_progs), "of", len(names))
    print("deck:", deck)
    print("out:", out)


if __name__ == "__main__":
    main()
