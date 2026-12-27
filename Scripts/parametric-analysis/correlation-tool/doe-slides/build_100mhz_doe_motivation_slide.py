import argparse
import html
import json
import re
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.dml.color import RGBColor
from pptx.util import Inches, Pt


PPTX_TEMPLATE = Path(r"R:\Products\NVL\NVL-AX\Analysis\100MHZ DOE\NVL_100MHz_DOE_vs_POR_25K00__Review1.pptx")
HTML_SOURCE = Path(r"R:\Products\NVL\NVL-AX\Analysis\100MHZ DOE\NVL_100MHz_DOE_all_domains_vf_curve_optimizer.html")
OUTPUT_PPTX = Path(r"R:\Products\NVL\NVL-AX\Analysis\100MHZ DOE\NVL_100MHz_DOE_Motivation_OneSlide.pptx")


NAVY = RGBColor(24, 54, 93)
BLUE = RGBColor(57, 125, 180)
ORANGE = RGBColor(230, 126, 34)
GREEN = RGBColor(56, 142, 60)
LIGHT_BLUE = RGBColor(235, 244, 250)
LIGHT_ORANGE = RGBColor(253, 242, 230)
LIGHT_GREY = RGBColor(245, 247, 249)
MID_GREY = RGBColor(105, 115, 125)
DARK = RGBColor(31, 36, 46)
WHITE = RGBColor(255, 255, 255)


def parse_html_data(path):
    text = path.read_text(encoding="utf-8", errors="replace")
    match = re.search(r'<script id="vf-data" type="application/json">(.*?)</script>', text, re.S)
    if not match:
        raise RuntimeError("Could not find <script id=\"vf-data\"> in HTML")
    raw = html.unescape(match.group(1)).strip()
    return json.loads(raw)


def find_gt_domain(data):
    for domain in data["domains"]:
        name = str(domain.get("name", ""))
        if re.search(r"(^|[_ -])GT($|[_ -])", name, re.I) or name.upper() == "GT":
            return domain
    raise RuntimeError("Could not find GT domain in embedded HTML data")


def inspect_ppt(path):
    prs = Presentation(str(path))
    print(f"PPT slides={len(prs.slides)} size_in={prs.slide_width/914400:.3f}x{prs.slide_height/914400:.3f}")
    for si, slide in enumerate(prs.slides, 1):
        print(f"\nSLIDE {si}")
        for ji, shape in enumerate(slide.shapes):
            text = getattr(shape, "text", "").replace("\n", " | ")[:500]
            print(
                ji,
                getattr(shape, "shape_type", ""),
                f"x={shape.left/914400:.3f} y={shape.top/914400:.3f}",
                f"w={shape.width/914400:.3f} h={shape.height/914400:.3f}",
                text,
            )


def interpolate_penalty_stats(domain, selected_freq_values, exclude_floor=True):
    freqs = list(domain["frequencies"])
    selected = {i for i, f in enumerate(freqs) if float(f) in {float(x) for x in selected_freq_values}}
    # Endpoints are always forced on in the HTML tool.
    selected.add(0)
    selected.add(len(freqs) - 1)

    all_freq_means = []
    penalty_by_freq = []
    for i, freq in enumerate(freqs):
        vals = []
        if i in selected:
            penalty_by_freq.append(0.0)
            all_freq_means.append(0.0)
            continue

        lo = max((j for j in selected if j < i), default=None)
        hi = min((j for j in selected if j > i), default=None)
        if lo is None or hi is None:
            penalty_by_freq.append(None)
            all_freq_means.append(None)
            continue

        for unit in domain["units"]:
            vmin = unit.get("vmin") or []
            if i >= len(vmin) or vmin[i] is None:
                continue
            if exclude_floor and i < len(unit.get("atFloor", [])) and unit["atFloor"][i]:
                continue
            vlo = vmin[lo]
            vhi = vmin[hi]
            if vlo is None or vhi is None:
                continue
            frac = (float(freq) - float(freqs[lo])) / (float(freqs[hi]) - float(freqs[lo]))
            interp = vlo + frac * (vhi - vlo)
            vals.append(interp - vmin[i])

        if vals:
            mean = float(sum(vals) / len(vals))
            penalty_by_freq.append(mean)
            all_freq_means.append(mean)
        else:
            penalty_by_freq.append(None)
            all_freq_means.append(None)

    means = [v for v in all_freq_means if v is not None]
    return {
        "general_mean": float(sum(means) / len(means)) if means else None,
        "general_max": float(max(abs(v) for v in means)) if means else None,
        "selected_freq_values": [freqs[i] for i in sorted(selected)],
        "freq_means": penalty_by_freq,
    }


def remove_all_slides(prs):
    for slide_id in list(prs.slides._sldIdLst):
        r_id = slide_id.rId
        prs.part.drop_rel(r_id)
        prs.slides._sldIdLst.remove(slide_id)


def set_shape_text(shape, text, size=18, bold=False, color=DARK,
                   align=PP_ALIGN.LEFT, font="Aptos"):
    tf = shape.text_frame
    tf.clear()
    tf.margin_left = Inches(0.08)
    tf.margin_right = Inches(0.08)
    tf.margin_top = Inches(0.04)
    tf.margin_bottom = Inches(0.04)
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.text = text
    p.alignment = align
    for run in p.runs:
        run.font.name = font
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.color.rgb = color


def add_text(slide, text, x, y, w, h, size=18, bold=False,
             color=DARK, align=PP_ALIGN.LEFT, margin=0.06):
    shape = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = shape.text_frame
    tf.clear()
    tf.margin_left = Inches(margin)
    tf.margin_right = Inches(margin)
    tf.margin_top = Inches(margin)
    tf.margin_bottom = Inches(margin)
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.text = text
    p.alignment = align
    for run in p.runs:
        run.font.name = "Aptos"
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.color.rgb = color
    return shape


def add_round_rect(slide, x, y, w, h, fill, line=None, radius=True):
    kind = MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE
    shape = slide.shapes.add_shape(kind, Inches(x), Inches(y), Inches(w), Inches(h))
    shape.fill.solid()
    shape.fill.fore_color.rgb = fill
    if line is None:
        shape.line.fill.background()
    else:
        shape.line.color.rgb = line
    return shape


def median_curve(domain):
    freqs = np.asarray(domain["frequencies"], dtype=float)
    all_v = []
    for unit in domain["units"]:
        vals = [None if v is None else float(v) for v in unit.get("vmin", [])]
        all_v.append(vals)
    med = []
    for i in range(len(freqs)):
        vals = [row[i] for row in all_v if i < len(row) and row[i] is not None]
        med.append(float(np.median(vals)) if vals else np.nan)
    return freqs, np.asarray(med)


def interp_curve(freqs, actual, selected_freq_values):
    out = np.full(len(freqs), np.nan)
    selected = [float(x) for x in selected_freq_values]
    for i, f in enumerate(freqs):
        if f in selected:
            out[i] = actual[i]
            continue
        left = [x for x in selected if x < f]
        right = [x for x in selected if x > f]
        if not left or not right:
            continue
        lo = float(left[-1])
        hi = float(right[0])
        ilo = int(np.where(freqs == lo)[0][0])
        iho = int(np.where(freqs == hi)[0][0])
        frac = (f - lo) / (hi - lo)
        out[i] = actual[ilo] + frac * (actual[iho] - actual[ilo])
    return out


def create_charts(domain, chart1_path, chart2_path):
    freqs = np.asarray(domain["frequencies"], dtype=float)
    candidate = [0.1, 0.4, 0.6, 1.3, 2.0, 2.2, 2.9]
    final = [0.1, 0.4, 0.6, 1.3, 2.2, 2.9]

    cand_stats = interpolate_penalty_stats(domain, candidate)
    final_stats = interpolate_penalty_stats(domain, final)

    # Chart 1: absolute mean interpolation error by frequency.
    fig, ax = plt.subplots(figsize=(6.2, 3.0), dpi=180)
    cand_abs = np.abs(np.asarray([0 if v is None else v for v in cand_stats["freq_means"]], dtype=float)) * 1000
    final_abs = np.abs(np.asarray([0 if v is None else v for v in final_stats["freq_means"]], dtype=float)) * 1000
    ax.plot(freqs, cand_abs, color="#397DB4", lw=2.2, marker="o", ms=3.0, label="6-point set — with 2.0 GHz")
    ax.plot(freqs, final_abs, color="#E67E22", lw=2.2, marker="o", ms=3.0, label="5-point set — 2.0 GHz removed")
    ax.axhline(0, color="#9AA3AD", lw=0.8)
    ax.set_xlim(freqs.min(), freqs.max())
    ax.set_ylim(bottom=0)
    ax.set_xlabel("Frequency (GHz)", fontsize=9)
    ax.set_ylabel("Absolute mean interpolation penalty (mV)", fontsize=9)
    ax.grid(axis="y", color="#D8DEE6", lw=0.7)
    ax.spines[["top", "right"]].set_visible(False)
    ax.tick_params(labelsize=8)
    ax.legend(loc="upper left", frameon=False, fontsize=8)
    ax.text(0.98, 0.93, "Worst-case mean penalty\nunchanged: 8.7 mV",
            transform=ax.transAxes, ha="right", va="top", fontsize=8,
            bbox=dict(boxstyle="round,pad=0.25", facecolor="#F1F4F7", edgecolor="none"))
    fig.tight_layout(pad=0.7)
    fig.savefig(chart1_path, bbox_inches="tight", facecolor="white")
    plt.close(fig)

    # Chart 2: dense DOE VF data and median curves for both point sets.
    fig, ax = plt.subplots(figsize=(6.2, 3.0), dpi=180)
    freqs, med = median_curve(domain)
    all_v = []
    for unit in domain["units"]:
        vals = np.asarray([np.nan if v is None else float(v) for v in unit.get("vmin", [])], dtype=float)
        all_v.append(vals)
    for vals in all_v:
        if len(vals) == len(freqs):
            ax.plot(freqs, vals, color="#9EB8D2", lw=0.45, alpha=0.16, zorder=1)
    cand_interp = interp_curve(freqs, med, candidate)
    final_interp = interp_curve(freqs, med, final)
    ax.scatter(freqs, med, s=12, color="#1F5A91", alpha=0.85, zorder=4, label="Median 100 MHz DOE VF")
    ax.plot(freqs, cand_interp, color="#397DB4", lw=2.4, zorder=3, label="Interpolated — 6 points")
    ax.plot(freqs, final_interp, color="#E67E22", lw=2.4, zorder=3, linestyle="--", label="Interpolated — 5 points")
    for f in candidate:
        idx = np.where(np.isclose(freqs, f))[0]
        if len(idx):
            ax.scatter([f], [med[idx[0]]], s=38, color="#397DB4", edgecolor="white", lw=0.8, zorder=6)
    for f in final:
        idx = np.where(np.isclose(freqs, f))[0]
        if len(idx):
            ax.scatter([f], [med[idx[0]]], s=24, color="#E67E22", edgecolor="white", lw=0.7, zorder=7)
    ax.set_xlim(freqs.min(), freqs.max())
    ax.set_xlabel("Frequency (GHz)", fontsize=9)
    ax.set_ylabel("Vmin (V)", fontsize=9)
    ax.grid(color="#D8DEE6", lw=0.7)
    ax.spines[["top", "right"]].set_visible(False)
    ax.tick_params(labelsize=8)
    ax.legend(loc="lower right", frameon=False, fontsize=7)
    fig.tight_layout(pad=0.7)
    fig.savefig(chart2_path, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def build_slide():
    data = parse_html_data(HTML_SOURCE)
    gt = find_gt_domain(data)

    chart_dir = OUTPUT_PPTX.parent
    chart1 = chart_dir / "NVL_100MHz_DOE_Motivation_InterpolationError.png"
    chart2 = chart_dir / "NVL_100MHz_DOE_Motivation_GT_VFCurve.png"
    create_charts(gt, chart1, chart2)

    prs = Presentation(str(PPTX_TEMPLATE))
    remove_all_slides(prs)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    for shape in list(slide.shapes):
        if getattr(shape, "is_placeholder", False):
            slide.shapes._spTree.remove(shape._element)

    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = WHITE

    add_text(slide, "100 MHz DOE: A Better Test-Point Decision", 0.45, 0.20, 12.2, 0.55,
             size=26, bold=True, color=NAVY)
    add_text(slide,
             "Dense VF characterization identifies test points that protect battery life, performance and test time",
             0.45, 0.73, 12.2, 0.38, size=13, bold=False, color=MID_GREY)

    # Left motivation card.
    add_round_rect(slide, 0.45, 1.25, 3.15, 4.85, LIGHT_GREY)
    add_text(slide, "WHY THE DOE", 0.72, 1.43, 2.60, 0.35,
             size=14, bold=True, color=NAVY)

    motivation = [
        ("BATTERY LIFE", "Lower and more realistic\nworking voltages", GREEN),
        ("PERFORMANCE", "Preserve or improve\nhigh-frequency margins", BLUE),
        ("TEST TIME", "Remove redundant VF\ncorners without added error", ORANGE),
    ]
    y0 = 1.90
    for i, (head, body, color) in enumerate(motivation):
        cy = y0 + i * 1.18
        badge = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(0.72), Inches(cy), Inches(0.52), Inches(0.52))
        badge.fill.solid()
        badge.fill.fore_color.rgb = color
        badge.line.fill.background()
        add_text(slide, str(i + 1), 0.72, cy, 0.52, 0.52,
                 size=16, bold=True, color=WHITE, align=PP_ALIGN.CENTER)
        add_text(slide, head, 1.38, cy - 0.05, 1.86, 0.28,
                 size=12, bold=True, color=color)
        add_text(slide, body, 1.38, cy + 0.24, 1.86, 0.52,
                 size=11, bold=False, color=DARK)

    add_round_rect(slide, 0.72, 5.45, 2.60, 0.42, WHITE, line=RGBColor(210, 215, 220), radius=True)
    add_text(slide, "One dense DOE  →  all products", 0.78, 5.45, 2.48, 0.42,
             size=10, bold=True, color=NAVY, align=PP_ALIGN.CENTER)

    # Chart 1 card.
    add_round_rect(slide, 3.78, 1.25, 4.45, 3.05, WHITE, line=RGBColor(215, 220, 226))
    add_text(slide, "1  Interpolation error — GT", 3.98, 1.35, 4.05, 0.30,
             size=12, bold=True, color=NAVY)
    slide.shapes.add_picture(str(chart1), Inches(3.98), Inches(1.68), width=Inches(4.05), height=Inches(2.38))

    # Chart 2 card.
    add_round_rect(slide, 8.38, 1.25, 4.50, 3.05, WHITE, line=RGBColor(215, 220, 226))
    add_text(slide, "2  VF curve — 100 MHz DOE GT", 8.58, 1.35, 4.10, 0.30,
             size=12, bold=True, color=NAVY)
    slide.shapes.add_picture(str(chart2), Inches(8.58), Inches(1.68), width=Inches(4.10), height=Inches(2.38))

    # Tool description and value flow.
    add_round_rect(slide, 3.78, 4.48, 9.10, 1.62, LIGHT_BLUE)
    add_text(slide, "VF CURVE TESTING-POINT OPTIMIZER", 4.02, 4.68, 4.00, 0.32,
             size=12, bold=True, color=NAVY)
    add_text(slide,
             "HTML tool: compares candidate VF sets and identifies the fewest test points that preserve interpolation accuracy.",
             4.02, 5.02, 4.20, 0.78, size=9.5, color=DARK)

    # Flow strip.
    flow_x = 8.55
    flow_items = [("DENSE\nDOE", NAVY), ("OPTIMIZE\nPOINTS", BLUE), ("TEST\nFEWER", GREEN), ("ALL-PRODUCT\nGAIN", ORANGE)]
    for i, (txt, color) in enumerate(flow_items):
        x = flow_x + i * 0.98
        box = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE,
                                     Inches(x), Inches(4.82), Inches(0.82), Inches(0.72))
        box.fill.solid()
        box.fill.fore_color.rgb = color
        box.line.fill.background()
        set_shape_text(box, txt, size=7.8, bold=True, color=WHITE,
                       align=PP_ALIGN.CENTER)
        if i < len(flow_items) - 1:
            add_text(slide, "→", x + 0.82, 4.82, 0.16, 0.72,
                     size=14, bold=True, color=MID_GREY, align=PP_ALIGN.CENTER)

    add_text(slide,
             "The tool is a strong base to synchronize with PNP and align scenarios, test corners and performance goals.",
             3.78, 6.31, 9.10, 0.55, size=14, bold=True, color=WHITE,
             align=PP_ALIGN.CENTER)
    banner = slide.shapes[-1]
    banner.fill if hasattr(banner, "fill") else None
    # Add explicit banner behind the text.
    banner_shape = add_round_rect(slide, 3.78, 6.31, 9.10, 0.55, NAVY)
    slide.shapes._spTree.remove(banner._element)
    slide.shapes._spTree.insert(-1, banner_shape._element)
    add_text(slide,
             "The tool is a strong base to synchronize with PNP and align scenarios, test corners and performance goals.",
             3.78, 6.31, 9.10, 0.55, size=13.5, bold=True, color=WHITE,
             align=PP_ALIGN.CENTER)

    prs.save(str(OUTPUT_PPTX))
    print(f"Wrote {OUTPUT_PPTX}")
    print(f"Chart1 {chart1}")
    print(f"Chart2 {chart2}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--inspect-only", action="store_true")
    args = ap.parse_args()

    inspect_ppt(PPTX_TEMPLATE)

    data = parse_html_data(HTML_SOURCE)
    gt = find_gt_domain(data)
    print("\nHTML domains:")
    for domain in data["domains"]:
        print(domain["name"], "frequencies=", len(domain["frequencies"]), "units=", len(domain["units"]))

    candidate_6 = [0.1, 0.4, 0.6, 1.3, 2.0, 2.2, 2.9]
    final_5 = [0.1, 0.4, 0.6, 1.3, 2.2, 2.9]
    print("\nGT set verification:")
    print("candidate 6", interpolate_penalty_stats(gt, candidate_6))
    print("final 5", interpolate_penalty_stats(gt, final_5))

    if not args.inspect_only:
        print("\nInspect-only complete. Full build not implemented in this pass.")


if __name__ == "__main__":
    main = build_slide
    main()
