"""Build the 100 MHz DOE vs POR Flow Matrix review deck.

Combines: the per-domain DOE vs POR Vmin comparison (build_por_vs_doe_final_summary.py's data), the raw DOE VF
sweep (NVL_100MHz_DOE_Final_Version.csv) and the Flow Matrix email ("RE: Flow Matrix - changes for 100MHz DOE")
into one PowerPoint: an executive summary, the email's open questions answered against the DOE data, a
per-domain summary table, 13 individual POR-vs-DOE VF-curve slides, and 2 combined slides for domains that are
tested together in the POR TP (SAQ+SAC, SAN+SAIOC). Reuses ppt_builder.py's native chart/table primitives.
Stdlib + python-pptx only.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import statistics
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "parametric-tabs"))

from pptx import Presentation  # noqa: E402
from pptx.dml.color import RGBColor  # noqa: E402
from pptx.enum.text import PP_ALIGN  # noqa: E402

import ppt_builder as pb  # noqa: E402
from build_por_vs_doe_final_summary import MAP, read_doe, read_por  # noqa: E402
from build_por_vs_doe_table import FITS_ROOT, latest_fits  # noqa: E402

DEFAULT_TEMPLATE = Path(r"R:\Products\NVL\NVL-AX\Parametric tools automation\2026_42_NVL-AX_Parametric_rollup.pptx")
DEFAULT_DOE = HERE / "data" / "NVL_100MHz_DOE_Final_Version.csv"
DEFAULT_OUT = Path(r"R:\Products\NVL\NVL-AX\Analysis\100MHZ DOE")
DEFAULT_EMAIL_TXT = Path(r"C:\temp\flowmatrix_email\body.txt")

POR_COLOR = "#2A6FDB"
DOE_COLOR = "#E27A27"
PAIR_COLORS = {"SAQ": "#2A6FDB", "SAC": "#E27A27", "SAN": "#7B4FA3", "SAIOC": "#2E9E5B"}
MONO_TOL_V = 0.005   # ignore DOE VF-curve dips smaller than 5 mV as sweep/measurement noise

# verbatim open questions from Hodayah Markovits's "RE: Flow Matrix - changes for 100MHz DOE" email, each paired
# with a comment grounded in the DOE-vs-POR comparison computed by build_por_vs_doe_final_summary.py
FLOW_MATRIX_QA = [
    ("SA-Atom",
     "\u201c...please validate the SA-Atom that I wrote myself. I wanted to improve the LFM, and match to HX "
     "that have SA-Atom separated rail\u201d",
     "DOE is lower than POR at all 4 corners (LFM -7.9, F2 -7.3, HFM -8.4, TFM -19.0 mV) \u2014 consistent with "
     "headroom to lower the LFM as proposed."),
    ("SACD",
     "\u201cSACD - Currently no changes, but might change post DDI\u201d",
     "DOE is lower than POR at both corners (LFM -10.3, HFM -11.1 mV) \u2014 modest headroom already exists "
     "pre-DDI; re-check this comparison once the DDI change lands."),
    ("GT",
     "\u201cGT - can we remove a corner? Or we shouldn't touch this?\u201d",
     "DOE matches POR at the 3 middle corners (F2, F3, F4: Match/Match/Match) and is only lower at F1 (-10.0) "
     "and TFM (-19.0 mV) \u2014 the middle corners track POR closely enough to support removing one of them."),
    ("DPU / VPU",
     "\u201cI wrote the changes for DOU, do I need to specify the VPU values as well?\u201d",
     "DOE only covers the DPU domain itself (lower, -7.4 to -20.4 mV across LFM/HFM/TFM). SAVPU has no DOE "
     "coverage in this run \u2014 any VPU Flow Matrix value must come from POR/other data, not this DOE."),
]


def median_doe_curve(freqs: dict) -> list[tuple[float, float, bool]]:
    """freqs: {freq: [(vmin, at_floor), ...]} -> sorted [(freq, median_vmin, False), ...]"""
    return [(f, statistics.median(v for v, _fl in vals), False) for f, vals in sorted(freqs.items())]


def monotonic_issues(pts) -> list[str]:
    """pts: sorted [(freq, vmin, ...), ...]; flag freq-increasing Vmin drops beyond MONO_TOL_V"""
    issues = []
    for (f0, v0, *_r0), (f1, v1, *_r1) in zip(pts, pts[1:]):
        if v1 < v0 - MONO_TOL_V:
            issues.append(f"{f0:g}\u2192{f1:g} GHz drops {v0:.3f}\u2192{v1:.3f} V ({(v1 - v0) * 1000:+.0f} mV)")
    return issues


def domain_summary(rows_for_domain: list[dict]) -> dict:
    have = [r for r in rows_for_domain if r["Delta_mV"] != ""]
    d = [float(r["Delta_mV"]) for r in have]
    worst = max(have, key=lambda r: abs(float(r["Delta_mV"]))) if have else None
    return {
        "Match": sum(r["Status"] == "Match" for r in rows_for_domain),
        "Lower": sum(r["Status"] == "Lower" for r in rows_for_domain),
        "Higher": sum(r["Status"] == "Higher" for r in rows_for_domain),
        "Missing": sum(r["Status"] == "Missing" for r in rows_for_domain),
        "mean": round(statistics.mean(d), 1) if d else None,
        "max_abs": round(max(abs(x) for x in d), 1) if d else None,
        "worst": f"{worst['Corner']} @ {worst['POR_Freq_GHz']} GHz ({float(worst['Delta_mV']):+.1f} mV)" if worst else "",
    }


def por_series(label: str, pts: list[tuple], color: str = POR_COLOR) -> dict:
    return {"name": label, "color": color, "dash": False, "pts": [(f, v, False) for f, v, _n in pts]}


def doe_series(label: str, pts: list[tuple], color: str = DOE_COLOR, pale: bool = False) -> dict:
    s = {"name": label, "color": color, "dash": True, "pts": pts}
    if pale:
        s["pale"] = True
    return s


def dom_dict(name: str, ylab: str, upm, series: list[dict]) -> dict:
    return {"name": name, "ylab": ylab, "upm": upm, "series": series}


def bullets_slide(prs, title, lines, size=14, color=None):
    s = pb._content_slide(prs, title)
    y = pb.TOP
    for line in lines:
        pb._textbox(s, "\u2022  " + line, pb.LEFT, y, pb.RIGHT - pb.LEFT, 650000, size=size, align=PP_ALIGN.LEFT, color=color)
        y += 700000
    return s


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--por-token", default="25K00")
    ap.add_argument("--doe-csv", default=str(DEFAULT_DOE))
    ap.add_argument("--fits-csv", default=None)
    ap.add_argument("--summary-csv", default=None,
                     help="precomputed NVL_100MHz_DOE_Final_vs_POR_<token>_summary.csv (default: <out-dir>/that file)")
    ap.add_argument("--template", default=str(DEFAULT_TEMPLATE))
    ap.add_argument("-o", "--out-dir", default=str(DEFAULT_OUT))
    a = ap.parse_args()

    out_dir = Path(a.out_dir)
    fits = Path(a.fits_csv) if a.fits_csv else latest_fits(FITS_ROOT)
    por, prog, target = read_por(fits, a.por_token)
    doe = read_doe(Path(a.doe_csv))

    summary_csv = Path(a.summary_csv) if a.summary_csv else out_dir / f"NVL_100MHz_DOE_Final_vs_POR_{a.por_token}_summary.csv"
    if not summary_csv.exists():
        raise SystemExit(f"summary CSV not found: {summary_csv} (run build_por_vs_doe_final_summary.py --por-token {a.por_token} first)")
    detail_rows = list(csv.DictReader(open(summary_csv, newline="")))
    by_domain = defaultdict(list)
    for r in detail_rows:
        by_domain[r["DOE_Domain"]].append(r)

    prs = Presentation(a.template)
    pb._drop_template_slides(prs)

    now = dt.datetime.now()
    t = prs.slides.add_slide(pb._layout(prs, "Title Slide"))
    for ph in t.placeholders:
        if ph.placeholder_format.idx == 0:
            ph.text_frame.text = "100 MHz DOE vs POR \u2014 Flow Matrix Review"
        elif ph.placeholder_format.idx == 1:
            ph.text_frame.text = f"POR: {prog}  |  DOE: {Path(a.doe_csv).name}"
            ph.text_frame.add_paragraph().text = now.strftime("%Y-%m-%d")

    bullets_slide(prs, "Executive summary", [
        "DOE Vmin is systematically LOWER than POR across nearly every HUB/SA and GT corner (deltas from -4 to "
        "-132 mV) \u2014 the DOE data supports headroom to tighten (lower) these Flow Matrix test points.",
        "CDIE domains (Core, CCF, Atom) trend the opposite way: mostly HIGHER than POR at low/mid corners (DOE "
        "needs MORE Vmin there), but LOWER at the top HFM/TFM corners \u2014 a non-monotonic crossover to review "
        "before changing CDIE Flow Matrix points.",
        "SAN has two DOE curves (scan NCLK and array NCLK); the array curve diverges sharply from POR at TFM "
        "(-132 mV) while the scan curve stays close (-22 mV) \u2014 confirm which one should set the Flow Matrix corner.",
        "SAIOC and SAVPU have no DOE coverage in this run \u2014 any Flow Matrix change there is not backed by this DOE.",
        "GT tracks POR almost exactly at the three middle corners (Match, Match, Match) with only the LFM and TFM "
        "corners lower \u2014 data supports the \u201ccan we remove a corner?\u201d question for GT.",
    ])

    s = pb._content_slide(prs, "Flow Matrix review \u2014 open questions vs DOE data")
    y = pb.TOP
    for dom_name, ask, answer in FLOW_MATRIX_QA:
        pb._textbox(s, dom_name, pb.LEFT, y, pb.RIGHT - pb.LEFT, 260000, size=13, bold=True, align=PP_ALIGN.LEFT)
        y += 300000
        pb._textbox(s, ask, pb.LEFT + 200000, y, pb.RIGHT - pb.LEFT - 200000, 380000, size=11, align=PP_ALIGN.LEFT)
        y += 400000
        pb._textbox(s, answer, pb.LEFT + 200000, y, pb.RIGHT - pb.LEFT - 200000, 420000, size=11, align=PP_ALIGN.LEFT,
                    color=RGBColor(0x0B, 0x6F, 0x2A))
        y += 460000
    pb._note(s, "quotes from \u201cRE: Flow Matrix \u2013 changes for 100MHz DOE\u201d (Hodayah Markovits)")

    head = ["Group", "DOE domain", "POR domain", "Corners", "Match", "Lower", "Higher", "Missing",
             "Mean \u0394 (mV)", "Max |\u0394| (mV)", "Worst corner"]
    rows = []
    for dname, (grp, pu, pdom) in MAP.items():
        rs = by_domain.get(dname, [])
        if not rs:
            continue
        ds = domain_summary(rs)
        rows.append({"c": [grp, dname, f"{pu}/{pdom}", str(len(rs)), str(ds["Match"]), str(ds["Lower"]), str(ds["Higher"]),
                            str(ds["Missing"]), f"{ds['mean']:+.1f}" if ds["mean"] is not None else "",
                            f"{ds['max_abs']:.1f}" if ds["max_abs"] is not None else "", ds["worst"]]})
    pb._table_slides(prs, "DOE vs POR \u2014 summary per domain", {"head": head, "rows": rows}, pt=10)

    for dname, (grp, pu, pdom) in MAP.items():
        por_pts = por.get((pu, pdom), [])
        doe_freqs = doe.get(dname, {})
        if not por_pts and not doe_freqs:
            continue
        doe_pts = median_doe_curve(doe_freqs)
        dom = dom_dict(dname, "Vmin [V]", target.get((pu, pdom)), [
            por_series(f"POR ({pdom})", por_pts),
            doe_series("DOE (100 MHz sweep, median)", doe_pts),
        ])
        ds2 = pb._content_slide(prs, f"{dname} \u2014 POR vs DOE VF curve")
        pb._vf_chart(ds2, dom, pb.LEFT, pb.TOP, pb.RIGHT - pb.LEFT, pb.BOTTOM - pb.TOP)
        bits = [f"Group {grp}"]
        if by_domain.get(dname):
            ds = domain_summary(by_domain[dname])
            bits.append(f"vs POR: {ds['Match']} match, {ds['Lower']} lower, {ds['Higher']} higher, {ds['Missing']} missing"
                        + (f", worst {ds['worst']}" if ds["worst"] else ""))
        mono = monotonic_issues(doe_pts)
        if mono:
            bits.append("non-monotonic DOE VF: " + "; ".join(mono))
        pb._note(ds2, " \u2014 ".join(bits))

    def combined_slide(title, items):
        series = []
        for it in items:
            pts = por.get((it["pu"], it["pdom"]), [])
            if pts:
                series.append(por_series(f"POR {it['label']}", pts, it["color"]))
            for k, (doe_label, dname) in enumerate(it.get("doe", [])):
                freqs = doe.get(dname, {})
                if freqs:
                    series.append(doe_series(doe_label, median_doe_curve(freqs), it["color"], pale=(k > 0)))
        dom = dom_dict(title, "Vmin [V]", None, series)
        s2 = pb._content_slide(prs, f"{title} \u2014 combined (tested together in POR)")
        pb._vf_chart(s2, dom, pb.LEFT, pb.TOP, pb.RIGHT - pb.LEFT, pb.BOTTOM - pb.TOP)
        pb._note(s2, "domains tested together in the POR TP; colour = domain, solid+marker = POR, dashed = DOE")
        return s2

    combined_slide("SAQ + SAC", [
        {"label": "SAQ", "pu": "U1PU2", "pdom": "SAQ", "color": PAIR_COLORS["SAQ"], "doe": [("DOE SAQ", "SAQ_QCLK")]},
        {"label": "SAC", "pu": "U1PU2", "pdom": "SAC", "color": PAIR_COLORS["SAC"], "doe": [("DOE SAC", "SAC_CCLK")]},
    ])
    combined_slide("SAN + SAIOC", [
        {"label": "SAN", "pu": "U1PU2", "pdom": "SAN", "color": PAIR_COLORS["SAN"],
         "doe": [("DOE SAN (scan)", "SAN_NCLK_SCN"), ("DOE SAN (array)", "SAN_NCLK_ARR")]},
        {"label": "SAIOC", "pu": "U1PU2", "pdom": "SAIOC", "color": PAIR_COLORS["SAIOC"], "doe": []},
    ])

    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"NVL_100MHz_DOE_vs_POR_{a.por_token}_FlowMatrix_Review.pptx"
    try:
        prs.save(str(out))
    except PermissionError:
        out = out.with_name(out.stem + now.strftime("_%Y%m%d_%H%M%S") + ".pptx")
        prs.save(str(out))
    print(f"-> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
