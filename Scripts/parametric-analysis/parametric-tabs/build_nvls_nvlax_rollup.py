"""NVLAX 25M vs NVLS 03U3 parametric rollup deck (headless, native PowerPoint charts).

Reads the data block (D0) embedded in the latest published dashboard HTML, re-applies the dashboard rules
(pooling of the ticked TPs, downflow filter, Vmin @ UPM target fit, DTS box statistics, limiter pareto) and writes a deck
in the layout of the existing "<year>_<ww>_NVL-AX_Parametric_rollup.pptx": per domain one slide with the VF curve,
the limiter pareto and the Vmin limiter DTS analysis. All graphs are native charts (right-click > Edit Data).

    python build_nvls_nvlax_rollup.py [--html PUBLISHED.html] [--ax M00,M10] [--nvls NVLS763C0H03U30S645] [--out-dir DIR]
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import math
import re
import statistics
import sys
from pathlib import Path

from lxml import etree
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION, XL_TICK_LABEL_POSITION
from pptx.enum.dml import MSO_LINE
from pptx.enum.text import PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Pt

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ppt_builder as pb  # noqa: E402  (helpers: _content_slide, _vf_chart, _add_table, _note, _style_axis ...)
import exact_stats  # noqa: E402

# larger VF plot area (the live helper keeps the plot at 60 % x 64 % of the chart frame); derived from the helper's own source
import inspect  # noqa: E402
_src = inspect.getsource(pb._vf_chart).replace("px, py, pw, ph = 0.12, 0.13, 0.60, 0.64", "px, py, pw, ph = 0.10, 0.10, 0.67, 0.74")
assert "0.10, 0.10, 0.67, 0.74" in _src, "ppt_builder._vf_chart plot layout line changed"
exec(_src, pb.__dict__)

PUBLISHED_HTML = Path(r"R:\Products\NVL\NVL-AX\Parametric tools automation\Published\NVLAX_Parametric_Tracking_LATEST.html")
TEMPLATE = Path(r"R:\Products\NVL\NVL-AX\Parametric tools automation\2026_42_NVL-AX_Parametric_rollup.pptx")
OUT_DIR = Path(r"R:\Products\NVL\NVL-AX\Analysis")
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"

DOMAINS = ["CR", "Atom", "Ring", "GT", "SA-Atom", "SAC", "SACD", "SADPU", "SAN", "SAIOC", "SAME", "SAPS", "SAQ"]   # order of the reference deck
MODPAL = ['#1f77b4', '#ff7f0e', '#2ca02c', '#d62728', '#9467bd', '#8c564b', '#e377c2', '#7f7f7f', '#bcbd22', '#17becf',
          '#aec7e8', '#ffbb78', '#98df8a', '#ff9896', '#c5b0d5', '#c49c94', '#f7b6d2', '#dbdb8d', '#9edae5', '#393b79']
C_AX, C_NVLS, C_REF, C_PRESI = "#1f77b4", "#ff7f0e", "#8e44ad", "#00a651"
TOP_MODULES = 9            # pareto legend: the largest modules, the rest is "Other"
AUTHOR = "Hodayah Hadar Markovits"


# ----------------------------------------------------------------------------------------------- data (D0) + dashboard maths
def load_d0(html: Path) -> dict:
    s = html.read_text(encoding="utf-8")
    i = s.index("const D0 = ") + len("const D0 = ")
    d, _ = json.JSONDecoder().raw_decode(s, i)
    m = re.search(r'const BUILD = (\{.*?\});', s)
    d["_build"] = json.loads(m.group(1)) if m else {}
    return d


def quant(v: list[float], q: float) -> float:
    pos = (len(v) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def median(v: list[float]) -> float:
    return quant(sorted(v), 0.5)


def linfit(xs, ys, min_fit):
    n = len(xs)
    if n < min_fit:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sxy = syy = 0.0
    for x, y in zip(xs, ys):
        dx, dy = x - mx, y - my
        sxx += dx * dx
        sxy += dx * dy
        syy += dy * dy
    lo, hi = min(xs), max(xs)
    if hi - lo < 1e-9:
        return None
    a = sxy / sxx
    b = my - a * mx
    sse = sum((y - (a * x + b)) ** 2 for x, y in zip(xs, ys))
    return {"a": a, "b": b, "r2": 1 - sse / syy if syy > 0 else float("nan"), "lo": lo, "hi": hi}


def is_down(dom: dict, f: float, p: int) -> bool:
    return any(abs(x - f) < 1e-9 for x in (dom.get("downP") or {}).get(str(p), []))


def vmin_rows(D: dict, dom: dict, pset: set[int]) -> list[dict]:
    """Vmin @ UPM target per frequency for the pooled programs `pset` (all cores, downflow corners hidden) - dashboard vminRows()."""
    by_f: dict[float, list] = {}
    for key, pts in dom["pts"].items():
        f = float(key.split("|")[0])
        for p in pts:
            if p[2] in pset and not is_down(dom, f, p[2]):
                by_f.setdefault(f, []).append(p)
    up, weak, min_fit = bool(dom.get("upm")), D["params"]["weakR2"], D["params"]["minFit"]
    rows = []
    for f in sorted(by_f):
        pts = by_f[f]
        ys = [p[1] for p in pts]
        fit = linfit([p[0] for p in pts if p[0] is not None], [p[1] for p in pts if p[0] is not None], min_fit) if up else None
        if fit and not (math.isfinite(fit["r2"]) and fit["r2"] < weak):
            rows.append({"f": f, "n": len(pts), "v": fit["a"] * dom["target"] + fit["b"], "median": False,
                         "extrap": dom["target"] < fit["lo"] or dom["target"] > fit["hi"]})
        else:
            rows.append({"f": f, "n": len(pts), "v": median(ys), "median": True, "extrap": False})
    return rows


def presi_points(D: dict, dom: dict, pid: str):
    pr = (dom.get("presiBy") or {}).get(pid)
    if not pr:
        return None, []
    lo, hi = min(dom["freqs"]), max(dom["freqs"])
    pad = max(0.15 * (hi - lo), 0.2)
    return pr["token"], [p for p in pr["pts"] if lo - pad <= p[0] <= hi + pad]


def dts_boxes(D: dict, dname: str, pset: set[int]) -> list[dict]:
    """One box per (corner, GHz, module) bucket for the pooled programs - same statistics as the dashboard boxStrip()."""
    dom = D["vmin"][dname]
    out = []
    for g in D["dts"].get(dname, []):
        f = float(g["f"])
        v = sorted(x for x, p in zip(g["v"], g["p"]) if p in pset and not is_down(dom, f, p))
        if not v:
            continue
        q1, q2, q3 = quant(v, .25), quant(v, .5), quant(v, .75)
        iqr = q3 - q1
        inside = [t for t in v if q1 - 1.5 * iqr <= t <= q3 + 1.5 * iqr] or v
        out.append({"c": g["c"], "f": f, "m": g["m"], "n": len(v), "q1": q1, "med": q2, "q3": q3, "lw": inside[0], "uw": inside[-1]})
    rank = lambda c: 0 if c == "FMIN" else (int(re.sub(r"\D", "", c) or 99))
    return sorted(out, key=lambda b: (rank(b["c"]), b["f"], b["m"]))


def pareto_data(D: dict, dname: str, pset: set[int]):
    """{(corner idx, GHz, flow): {module idx: units}} for the pooled programs, downflow hidden - dashboard renderPareto()."""
    I, dom = D["ilas"], D["vmin"][dname]
    cats: dict[tuple, dict[int, int]] = {}
    for row in I["rows"]:
        cell, mi, _, _, p, n = row[:6]
        if p not in pset:
            continue
        c = I["cells"][cell]
        if I["doms"][c[0]] != dname or is_down(dom, c[2], p):
            continue
        cats.setdefault((c[1], c[2], c[3]), {})
        cats[(c[1], c[2], c[3])][mi] = cats[(c[1], c[2], c[3])].get(mi, 0) + n
    return cats


# ----------------------------------------------------------------------------------------------- native chart helpers
def tint(hex_color: str, k: float = 0.55) -> RGBColor:
    c = pb.rgb(hex_color)
    return RGBColor(*(int(v + (255 - v) * k) for v in c))


def _title(chart, text, size=10):
    chart.has_title = True
    chart.chart_title.text_frame.text = text
    r = chart.chart_title.text_frame.paragraphs[0].runs[0]
    r.font.size = Pt(size)
    r.font.bold = True
    chart.chart_title.include_in_layout = False


def _rotate_labels(axis, size=7, rot=-5400000):
    axis.tick_labels.font.size = Pt(size)
    bp = axis._element.find(qn("c:txPr")).find(qn("a:bodyPr"))
    bp.set("rot", str(rot))
    bp.set("vert", "horz")


def _col_letter(i: int) -> str:
    return chr(ord("B") + i)


def _num_ref(ser) -> etree._Element:
    return copy.deepcopy(ser.find(qn("c:val")).find(qn("c:numRef")))


def _err_bars(kind: str, src_ser) -> etree._Element:
    eb = etree.fromstring(
        f'<c:errBars xmlns:c="{pb.C_NS}" xmlns:a="{A_NS}"><c:errDir val="y"/><c:errBarType val="{kind}"/>'
        f'<c:errValType val="cust"/><c:noEndCap val="0"/></c:errBars>')
    for tag in ("plus", "minus"):
        etree.SubElement(eb, qn("c:" + tag)).append(_num_ref(src_ser))
    sp = etree.fromstring(f'<c:spPr xmlns:c="{pb.C_NS}" xmlns:a="{A_NS}"><a:ln w="12700"><a:solidFill><a:srgbClr val="404040"/></a:solidFill></a:ln></c:spPr>')
    eb.append(sp)
    return eb


def dts_chart(slide, title, groups, x, y, w, h):
    """groups: [(name, color, [box dicts])]. Box plot as an editable stacked column: invisible base (Q1) + Q1..median + median..Q3,
    whiskers = custom error bars (1.5 IQR clipped to data, columns kept in the embedded workbook), 90C/110C limit lines."""
    cats = []   # (sort key, label, group idx, box)
    for gi, (_, _, boxes) in enumerate(groups):
        for b in boxes:
            cats.append((pb_key(b), f"{b['f']:g} {b['m']}", gi, b))
    if not cats:
        pb._textbox(slide, "No DTS data for this domain / selection.", x, y + h // 2, w, 300000, size=12)
        return
    cats.sort(key=lambda t: (t[0], t[2]))
    n = len(cats)
    ng = len(groups)
    cd = CategoryChartData(number_format="0.0")
    cd.categories = [c[1] for c in cats]
    cd.add_series("Q1 (hidden base)", [c[3]["q1"] for c in cats])
    for gi, (name, _, _) in enumerate(groups):
        cd.add_series(name, [c[3]["med"] - c[3]["q1"] if c[2] == gi else None for c in cats])
        cd.add_series(f"{name} (median to Q3)", [c[3]["q3"] - c[3]["med"] if c[2] == gi else None for c in cats])
    cd.add_series("Lower limit 90C", [90] * n)
    cd.add_series("Upper limit 110C", [110] * n)
    cd.add_series("whisker down (Q1 - low)", [c[3]["q1"] - c[3]["lw"] for c in cats])
    for gi, (name, _, _) in enumerate(groups):
        cd.add_series(f"whisker up {name} (high - Q3)", [c[3]["uw"] - c[3]["q3"] if c[2] == gi else None for c in cats])

    gf = slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_STACKED, Emu(x), Emu(y), Emu(w), Emu(h), cd)
    ch = gf.chart
    ch.font.size = Pt(8)
    _title(ch, title)
    plot = ch.plots[0]
    plot.gap_width = 30
    sers = list(plot.series)
    sers[0].format.fill.background()
    sers[0].format.line.fill.background()
    for gi, (_, col, _) in enumerate(groups):
        for s in (sers[1 + 2 * gi], sers[2 + 2 * gi]):
            s.format.fill.solid()
            s.format.fill.fore_color.rgb = tint(col)
            s.format.line.color.rgb = pb.rgb(col)
            s.format.line.width = Pt(1.25)
    i_lim = 1 + 2 * ng
    for s, col in ((sers[i_lim], "#2e7d32"), (sers[i_lim + 1], "#c62828")):
        s.format.line.color.rgb = pb.rgb(col)
        s.format.line.width = Pt(1.25)
        s.format.line.dash_style = MSO_LINE.DASH

    lows = [c[3]["lw"] for c in cats] + [90]
    highs = [c[3]["uw"] for c in cats] + [110]
    y0 = math.floor((min(lows) - 3) / 10) * 10
    y1 = math.ceil((max(highs) + 3) / 10) * 10
    va, ca = ch.value_axis, ch.category_axis
    va.minimum_scale, va.maximum_scale, va.major_unit = y0, y1, 10
    pb._style_axis(va, "MaxDTS [C]", "0", size=8)
    pb._style_axis(ca, "Frequency [GHz] and module", "General", size=8)
    ca.has_major_gridlines = False
    ca.tick_label_position = XL_TICK_LABEL_POSITION.LOW
    _rotate_labels(ca, 7)
    ch.has_legend = True
    ch.legend.position = XL_LEGEND_POSITION.TOP
    ch.legend.include_in_layout = False
    ch.legend.font.size = Pt(8)
    pb._set_plot_layout(ch, 0.09, 0.21, 0.89, 0.24)

    # ---- XML: whiskers, limit lines as a line chart on the same axes, helper columns stay in the workbook only
    plot_area = ch._chartSpace.chart.plotArea
    bar = plot_area.find(qn("c:barChart"))
    ser_els = bar.findall(qn("c:ser"))
    i_wd = i_lim + 2
    base, lim = ser_els[0], ser_els[i_lim:i_lim + 2]
    wdown, wup = ser_els[i_wd], ser_els[i_wd + 1:i_wd + 1 + ng]
    base.find(qn("c:cat")).addprevious(_err_bars("minus", wdown))
    for gi in range(ng):
        hi_ser = ser_els[2 + 2 * gi]
        hi_ser.find(qn("c:cat")).addprevious(_err_bars("plus", wup[gi]))
    for s in [wdown, *wup]:
        bar.remove(s)
    line = etree.Element(qn("c:lineChart"))
    etree.SubElement(line, qn("c:grouping")).set("val", "standard")
    etree.SubElement(line, qn("c:varyColors")).set("val", "0")
    for s in lim:
        bar.remove(s)
        inv = s.find(qn("c:invertIfNegative"))
        if inv is not None:
            s.remove(inv)
        mk = etree.Element(qn("c:marker"))
        etree.SubElement(mk, qn("c:symbol")).set("val", "none")
        s.find(qn("c:spPr")).addnext(mk)
        etree.SubElement(s, qn("c:smooth")).set("val", "0")
        line.append(s)
    etree.SubElement(line, qn("c:marker")).set("val", "1")
    for ax in bar.findall(qn("c:axId")):
        etree.SubElement(line, qn("c:axId")).set("val", ax.get("val"))
    bar.addnext(line)
    # legend: keep one entry per program plus the two limits
    leg = ch._chartSpace.chart.find(qn("c:legend"))
    hide = [0] + [2 + 2 * gi for gi in range(ng)]
    pos = leg.find(qn("c:legendPos"))
    for idx in sorted(hide, reverse=True):
        le = etree.Element(qn("c:legendEntry"))
        etree.SubElement(le, qn("c:idx")).set("val", str(idx))
        etree.SubElement(le, qn("c:delete")).set("val", "1")
        pos.addnext(le)


def pb_key(b: dict):
    c = b["c"]
    return (0 if c == "FMIN" else int(re.sub(r"\D", "", c) or 99), b["f"], b["m"])


def pareto_chart(slide, title, groups, I, x, y, w, h, xtitle):
    """groups: [(tag, {(corner idx, GHz, flow): {module idx: units}})] -> 100% stacked column, one bar per (corner/GHz) x group."""
    keys = sorted({k for _, c in groups for k in c}, key=lambda k: (k[0], k[1], str(k[2])))
    flows = {k[2] for k in keys if k[2]}
    bars = []   # (label, {module: pct})
    for k in keys:
        for tag, c in groups:
            m = c.get(k)
            if not m:
                continue
            tot = sum(m.values())
            lab = f"{k[1]:g}" + (f" fl{k[2]}" if len(flows) > 1 and k[2] else "") + f" {tag}"
            bars.append((lab, {mi: 100.0 * v / tot for mi, v in m.items()}))
    if not bars:
        pb._textbox(slide, "No limiter data for this domain / selection.", x, y + h // 2, w, 300000, size=12)
        return
    weight: dict[int, float] = {}
    for _, m in bars:
        for mi, v in m.items():
            weight[mi] = weight.get(mi, 0) + v
    top = [mi for mi, _ in sorted(weight.items(), key=lambda t: -t[1])[:TOP_MODULES]]
    cd = CategoryChartData(number_format="0.0")
    cd.categories = [b[0] for b in bars]
    order = sorted(top)
    for mi in order:
        cd.add_series(I["mods"][mi], [b[1].get(mi, 0.0) or None for b in bars])
    cd.add_series("Other modules", [sum(v for mi, v in b[1].items() if mi not in top) or None for b in bars])
    gf = slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_STACKED, Emu(x), Emu(y), Emu(w), Emu(h), cd)
    ch = gf.chart
    ch.font.size = Pt(8)
    _title(ch, title)
    plot = ch.plots[0]
    plot.gap_width = 25
    for s, mi in zip(plot.series, order + [None]):
        s.format.fill.solid()
        s.format.fill.fore_color.rgb = pb.rgb(MODPAL[mi % len(MODPAL)] if mi is not None else "#bfbfbf")
    va, ca = ch.value_axis, ch.category_axis
    va.minimum_scale, va.maximum_scale, va.major_unit = 0, 100, 25
    pb._style_axis(va, "% of units limited", '0"%"', size=8)
    pb._style_axis(ca, xtitle, "General", size=8)
    ca.has_major_gridlines = False
    _rotate_labels(ca, 7)
    ch.has_legend = True
    ch.legend.position = XL_LEGEND_POSITION.RIGHT
    ch.legend.include_in_layout = False
    ch.legend.font.size = Pt(7)


# ----------------------------------------------------------------------------------------------- slides
def _set_key_message(slide, text):
    for ph in slide.placeholders:
        if ph.placeholder_format.idx == 10:
            tf = ph.text_frame
            tf.text = text
            for p in tf.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(14)
            return


def _comments_box(slide, x, y, w, h, label="Comments:"):
    tb = pb._textbox(slide, label, x, y, w, h, size=12, align=PP_ALIGN.LEFT, color=RGBColor(0x7F, 0x7F, 0x7F))
    tb.line.color.rgb = RGBColor(0xBF, 0xBF, 0xBF)
    tb.line.width = Pt(0.75)
    tb.line.dash_style = MSO_LINE.DASH
    return tb


def _interp(pts, x):
    pts = sorted(pts)
    if x < pts[0][0] or x > pts[-1][0]:
        return None
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x0 <= x <= x1:
            return y0 if x1 == x0 else y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return None


def key_message(ax_rows, ref_rows, ref_name, presi_pts, presi_name) -> str:
    parts = []
    ref = {r["f"]: r["v"] for r in ref_rows}
    d = [(r["v"] - ref[r["f"]]) * 1000 for r in ax_rows if r["f"] in ref]
    if d:
        parts.append(f"NVLAX 25M vs {ref_name}: median {median(d):+.0f} mV ({len(d)} common freq., {min(d):+.0f} to {max(d):+.0f} mV)")
    else:
        parts.append(f"No common frequencies between NVLAX 25M and {ref_name}")
    if presi_pts:
        pp = [(p[0], p[1]) for p in presi_pts]
        d = [(r["v"] - v) * 1000 for r in ax_rows for v in [_interp(pp, r["f"])] if v is not None]
        if d:
            parts.append(f"vs {presi_name}: median {median(d):+.0f} mV ({len(d)} freq.)")
    return "; ".join(parts)


class Deck:
    def __init__(self, D, ax_idx, nvls_vf, nvls_lim, ref_gt, pid, template):
        self.D, self.ax, self.nvls_vf, self.nvls_lim, self.ref_gt, self.pid = D, ax_idx, nvls_vf, nvls_lim, ref_gt, pid
        self.prs = Presentation(str(template))
        pb._drop_template_slides(self.prs)
        self.nm = [p["name"] for p in D["programs"]]
        self.ax_name = "NVLAX " + "+".join(sorted(re.search(r"H(\d{2}[A-Z]\d0)S", self.nm[i]).group(1) for i in ax_idx))
        self.vf_name = self.short(nvls_vf)
        self.lim_name = self.short(nvls_lim)
        self.ref_name = self.short(ref_gt)
        self.ax_only = False
        self.hx = [i for i, n in enumerate(self.nm) if n.startswith("NVLHX")]
        self.hx_name = "NVLHX " + "+".join(sorted(self.short(i).split()[1] for i in self.hx))
        self.presi_label = f"VF PreSi {pid} model"

    @staticmethod
    def _short_name(n):
        m = re.match(r"^(NVL[A-Z]+?)\d{2,3}[A-Z]\dH(\d{2}[A-Z]\d0)S", n)   # NVLS763C0H03U30S645 -> NVLS 03U30
        return f"{m.group(1)} {m.group(2)}" if m else n

    def short(self, i):
        return self._short_name(self.nm[i])

    # ---- slides
    def title_slide(self):
        t = self.prs.slides.add_slide(pb._layout(self.prs, "Title Slide"))
        now = dt.datetime.now()
        for ph in t.placeholders:
            if ph.placeholder_format.idx == 0:
                ph.text_frame.text = f"{self.ax_name.replace('NVLAX', 'NVLAX')} vs {self.vf_name} - Parametric rollup"
            elif ph.placeholder_format.idx == 1:
                ph.text_frame.text = f"WW{now.isocalendar()[1]:02d} | {AUTHOR}"
                b = self.D.get("_build", {}).get("published", "")
                ph.text_frame.add_paragraph().text = f"Dashboard published {b[:16].replace('T', ' ')} | PreSi {self.pid}" if b else now.strftime("%Y-%m-%d")

    def _group_units(self, pset):
        O = self.D["overview"]
        u = [x for x in O["units"] if x["p"] in pset]
        return sum(x["rows"] for x in u), sum(x["good"] for x in u), sum(x.get("bin14", 0) for x in u)

    def _upm_median(self, label, pset):
        u = self.D["overview"]["upm"].get(label)
        if not u:
            return None, 0
        if u.get("st"):  # pages built with full-sample statistics: median and n over every unit, not the plotted subset
            hs = u.get("hs") or {"k": "lin", "s": 1e5}
            pooled = exact_stats.Pooled([u["st"].get(str(p)) for p in pset], hs["k"], hs["s"])
            return (pooled.quantile(0.5) if pooled.n else None), pooled.n
        v = [x for p, x in zip(u["p"], u["x"]) if p in pset and x is not None]
        return (median(v) if v else None), len(v)

    def summary_slides(self):
        D = self.D
        groups = [(self.ax_name, set(self.ax)), (self.vf_name, {self.nvls_vf})]
        s = pb._content_slide(self.prs, "Executive summary")
        facts = []
        for name, pset in groups:
            rows, good, b14 = self._group_units(pset)
            meds = []
            for lab in ("GT", "HUB", "Cdie"):
                m, _ = self._upm_median(lab, pset)
                tgt = D["overview"]["upm"][lab]["target"]
                if m is not None:
                    meds.append(f"{lab} {m:.4f} (tgt {tgt})")
            facts.append(f"{name}: {good} good units of {rows} (bin 14: {b14}). Median UPM: " + ", ".join(meds) + ".")
        tb = s.shapes.add_textbox(Emu(381000), Emu(1500000), Emu(11186160), Emu(2000000))
        tf = tb.text_frame
        tf.word_wrap = True
        for i, t in enumerate(facts):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.text = "\u2022 " + t
            p.font.size = Pt(16)
            p.space_after = Pt(8)
        _comments_box(s, 381000, 3500000, 11186160, 2700000, "Comments (executive summary):")
        s2 = pb._content_slide(self.prs, "Data sample overview")
        head = ["Test program", "Units", "Good ES units", "Bin 14", "Cdie median UPM (n)", "GT median UPM (n)", "HUB median UPM (n)"]
        rows = []
        for name, pset in [(self.short(i), {i}) for i in self.ax] + [(self.ax_name + " (pooled)", set(self.ax)), (self.vf_name, {self.nvls_vf})]:
            r, g, b = self._group_units(pset)
            cells = [name, str(r), str(g), str(b)]
            for lab in ("Cdie", "GT", "HUB"):
                m, n = self._upm_median(lab, pset)
                cells.append(f"{m:.4f} ({n})" if m is not None else "n/a")
            rows.append({"c": cells})
        y = pb._add_table(s2, head, rows, pb.LEFT, pb.TOP, 9600000, 11)
        cd = CategoryChartData(number_format="0.000")
        labs = ("Cdie", "GT", "HUB")
        cd.categories = [f"{l} (target {D['overview']['upm'][l]['target']})" for l in labs]
        for name, pset in groups:
            cd.add_series(name, [self._upm_median(l, pset)[0] for l in labs])
        cd.add_series("PRQ UPM target", [D["overview"]["upm"][l]["target"] for l in labs])
        gf = s2.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Emu(pb.LEFT), Emu(int(y + 150000)), Emu(7400000), Emu(int(pb.BOTTOM - y - 150000)), cd)
        ch = gf.chart
        ch.font.size = Pt(10)
        _title(ch, "Median UPM per domain vs PRQ target", 13)
        ch.has_legend = True
        ch.legend.position = XL_LEGEND_POSITION.BOTTOM
        ch.legend.include_in_layout = False
        va = ch.value_axis
        va.minimum_scale, va.maximum_scale, va.major_unit = 0.8, 1.05, 0.05
        pb._style_axis(va, "Median UPM (normalized)", "0.00", size=10)
        ch.category_axis.has_major_gridlines = False
        pl = ch.plots[0]
        pl.gap_width = 60
        pl.has_data_labels = True
        pl.data_labels.number_format = "0.000"
        pl.data_labels.number_format_is_linked = False
        pl.data_labels.font.size = Pt(9)
        for ser, c in zip(pl.series, (C_AX, C_NVLS, "#a6a6a6")):
            ser.format.fill.solid()
            ser.format.fill.fore_color.rgb = pb.rgb(c)
        _comments_box(s2, pb.LEFT + 7550000, int(y + 150000), pb.RIGHT - pb.LEFT - 7550000, int(pb.BOTTOM - y - 150000))

    def domain_slide(self, dname, log):
        D = self.D
        dom = D["vmin"][dname]
        ax_set = set(self.ax)
        has_vf_nvls = any(p[2] == self.nvls_vf for pts in dom["pts"].values() for p in pts)
        ref_i, ref_nm = (self.nvls_vf, self.vf_name) if has_vf_nvls else (self.ref_gt, self.ref_name)
        ref_color = C_NVLS if has_vf_nvls else C_REF
        ref_set = {ref_i}
        if dname == "SA-Atom" and self.hx:      # SA-Atom is compared with NVLHX (purple line), not NVLS
            ref_set, ref_nm, ref_color, has_vf_nvls = set(self.hx), self.hx_name, C_REF, False
        series, ax_rows, ref_rows = [], vmin_rows(D, dom, ax_set), vmin_rows(D, dom, ref_set)
        if dname == "CR" and ref_i == self.nvls_vf:      # CR: drop NVLS points between 5.0 and 5.3 GHz
            lo = 5.15 if self.ax_only else 4.995      # AX-only deck keeps the lowest (5.1 GHz) point of the range
            ref_rows = [r for r in ref_rows if not lo <= r["f"] <= 5.305]
        for nm, rows, col in ((self.ax_name, ax_rows, C_AX), (ref_nm, ref_rows, ref_color)):
            if rows:
                series.append({"name": nm, "color": col, "dash": False, "pts": [[r["f"], r["v"], r["median"], r["extrap"]] for r in rows]})
        token, ppts = presi_points(D, dom, self.pid)
        if series and ppts:
            series.append({"name": self.presi_label, "color": C_PRESI, "dash": True, "pts": [[p[0], p[1], False, False] for p in ppts]})
        title_dom = {"name": dname, "ylab": "Vmin @ UPM target [V]" if dom.get("upm") else "Median Vmin [V]", "upm": dom.get("upm"),
                     "series": series, "pu": dom["pu"], "die": dom["die"], "target": dom["target"]}
        s = pb._content_slide(self.prs, f"{dname} VF curve")
        _set_key_message(s, "")      # blue subtitle left empty for user comment
        cw = 7250000
        rx = pb.LEFT + cw + 100000
        rw = pb.RIGHT - rx
        vf_h = pb.BOTTOM - pb.TOP
        pb._vf_chart(s, title_dom, pb.LEFT, pb.TOP, cw, vf_h)

        # limiter data: NVLS 03U3 has no ILAS/DTS data in its source -> fall back to the NVLS TP that has them
        if ref_set != {ref_i}:      # NVLHX
            lim_set, lim_nm, lim_col, tag = ref_set, ref_nm, ref_color, "NVLHX"
        else:
            lim_i = ref_i if has_vf_nvls and self._has_limiter(ref_i, dname) else (self.nvls_lim if has_vf_nvls else self.ref_gt)
            lim_nm = self.lim_name if has_vf_nvls and lim_i == self.nvls_lim else (ref_nm if lim_i == ref_i else self.ref_name)
            lim_set, lim_col, tag = {lim_i}, (C_NVLS if has_vf_nvls else C_REF), ("NVLS" if has_vf_nvls else "NVLP")
        pareto_h, dts_h = 1900000, 2250000
        par = [("AX", pareto_data(D, dname, ax_set)), (tag, pareto_data(D, dname, lim_set))]
        dts_groups = [(self.ax_name, C_AX, dts_boxes(D, dname, ax_set)), (lim_nm, lim_col, dts_boxes(D, dname, lim_set))]
        ptitle = f"{dname} - Limiter pareto (AX = {self.ax_name}; {tag} = {lim_nm})"
        if self.ax_only:      # DTS / pareto show NVLAX only (VF curve unchanged)
            par, dts_groups = par[:1], dts_groups[:1]
            ptitle = f"{dname} - Limiter pareto ({self.ax_name})"
        pareto_chart(s, ptitle, par, D["ilas"], rx, pb.TOP, rw, pareto_h, "Corner frequency [GHz] / program")
        dts_chart(s, f"{dname} - Vmin limiter DTS (box = IQR, whiskers = 1.5 IQR)", dts_groups,
                  rx, pb.TOP + pareto_h + 40000, rw, dts_h)
        info = f"{dom['pu']} / {dom['die']}; UPM {dom['upm']}, target {dom['target']}" if dom.get("upm") else f"{dom['pu']} / {dom['die']}; UPM unavailable (median Vmin)"
        pb._note(s, info.replace("TPI_UPM::", "") if len(info.replace("TPI_UPM::", "")) < 90 else info.replace("TPI_UPM::", "")[:71] + "\u2026")
        log.append((dname, len(ax_rows), len(ref_rows), ref_nm, lim_nm,
                    sum(len(v) for v in par[0][1].values()), sum(len(v) for v in par[-1][1].values()),
                    len(dts_boxes(D, dname, ax_set)), len(dts_boxes(D, dname, lim_set))))
        return s

    def _has_limiter(self, i, dname):
        return any(i in {p for p in g["p"]} for g in self.D["dts"].get(dname, []))

    def save(self, out_dir: Path) -> Path:
        out_dir.mkdir(parents=True, exist_ok=True)
        iso = dt.datetime.now().isocalendar()
        out = out_dir / f"{iso[0]}_{iso[1]:02d}_NVL-AX_NVLS_Parametric_rollup{'_AX_only_limiters' if self.ax_only else ''}.pptx"
        try:
            self.prs.save(str(out))
        except PermissionError:
            out = out.with_name(out.stem + dt.datetime.now().strftime("_%Y%m%d_%H%M%S") + ".pptx")
            self.prs.save(str(out))
        return out


def pick(D, pattern, what):
    hits = [i for i, p in enumerate(D["programs"]) if re.fullmatch(pattern, p["name"])]
    if not hits:
        raise SystemExit(f"No program matches {what}: {pattern}")
    return hits


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--html", default=str(PUBLISHED_HTML), help="published dashboard HTML holding the data block")
    ap.add_argument("--template", default=str(TEMPLATE))
    ap.add_argument("--out-dir", default=str(OUT_DIR))
    ap.add_argument("--ax", default=r"NVLAX62A0H25M[01]0S\d+", help="regex of the NVLAX TPs pooled into one series")
    ap.add_argument("--nvls", default=r"NVLS763C0H03U30S\d+", help="NVLS TP for the VF curve")
    ap.add_argument("--nvls-limiter", default=r"NVLS763C0H03U20S\d+", help="NVLS TP for DTS / pareto when --nvls has no ILAS data")
    ap.add_argument("--gt-ref", default=r"NVLPM69B0H37B00S\d+", help="reference TP for domains NVLS does not have (GT)")
    ap.add_argument("--presi", default="", help="PreSi model id (default: the dashboard default, e.g. WW46)")
    ap.add_argument("--ax-only-limiters", action="store_true", help="DTS and limiter pareto charts show NVLAX only (VF unchanged); writes a *_AX_only_limiters deck")
    args = ap.parse_args()

    D = load_d0(Path(args.html))
    ax = pick(D, args.ax, "NVLAX")
    nvls = pick(D, args.nvls, "NVLS")[0]
    lim = pick(D, args.nvls_limiter, "NVLS limiter")[0]
    ref = pick(D, args.gt_ref, "GT reference")[0]
    pid = args.presi or next((m["id"] for m in D.get("presiModels", []) if m.get("default")), "WW46")
    deck = Deck(D, ax, nvls, lim, ref, pid, Path(args.template))
    deck.ax_only = args.ax_only_limiters
    deck.title_slide()
    deck.summary_slides()
    log = []
    for d in DOMAINS:
        if d in D["vmin"]:
            deck.domain_slide(d, log)
    out = deck.save(Path(args.out_dir))
    print("AX:", [deck.nm[i] for i in ax], "| NVLS VF:", deck.nm[nvls], "| NVLS limiter:", deck.nm[lim], "| GT ref:", deck.nm[ref], "| PreSi", pid)
    print("dom, AX freqs, ref freqs, ref, limiter, AX pareto bars, lim pareto bars, AX dts boxes, lim dts boxes")
    for r in log:
        print(r)
    print(out)


if __name__ == "__main__":
    main()
