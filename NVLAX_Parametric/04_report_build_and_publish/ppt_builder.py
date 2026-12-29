"""Build the NVL-AX parametric rollup PowerPoint from the payload posted by the parametric tabs report ("Export to PPT").

The deck is created from the rollup template (same masters/layouts/theme); the template's own slides are dropped.
  - VF curves and the SICC target comparison are native, editable PowerPoint charts (each with its embedded Excel workbook)
  - limiter pareto, DTS and the other plots are high-resolution pictures rendered by the report
  - tables are native PowerPoint tables
"""
from __future__ import annotations

import base64
import copy
import datetime as dt
import io
import math
import os
import re
from pathlib import Path

from lxml import etree
from pptx import Presentation
from pptx.chart.data import CategoryChartData, XyChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION, XL_MARKER_STYLE, XL_TICK_LABEL_POSITION
from pptx.enum.dml import MSO_LINE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Pt

C_NS = "http://schemas.openxmlformats.org/drawingml/2006/chart"
NOTE = "* All graphs are normalized to their relevant PRQ UPM target"

# content area (EMU) of the 'Title, Sub and Content' layout used by the rollup template
LEFT, RIGHT, TOP, BOTTOM = 291470, 11650000, 1850000, 6080000
NOTE_Y = 6122600


def rgb(c: str) -> RGBColor:
    c = (c or "#000000").strip()
    m = re.match(r"rgb\((\d+),\s*(\d+),\s*(\d+)", c)
    if m:
        return RGBColor(*(int(v) for v in m.groups()))
    if c.startswith("hsl"):   # not expected for chart series; fall back to a neutral colour
        return RGBColor(0x59, 0x59, 0x59)
    return RGBColor.from_string(c.lstrip("#")[:6].upper())


# ----------------------------------------------------------------- deck helpers
def _drop_template_slides(prs: Presentation) -> None:
    lst = prs.slides._sldIdLst
    for sld in list(lst):
        prs.part.drop_rel(sld.rId)
        lst.remove(sld)
    # the template's section list refers to the dropped slide ids
    for ext in prs.part._element.xpath(
            './/p:extLst/p:ext[*[local-name()="sectionLst"]]'):
        ext.getparent().remove(ext)


def _layout(prs: Presentation, name: str):
    return next(l for l in prs.slide_layouts if l.name == name)


def _content_slide(prs: Presentation, title: str):
    s = prs.slides.add_slide(_layout(prs, "Title, Sub and Content"))
    for ph in list(s.placeholders):
        idx = ph.placeholder_format.idx
        if idx == 0:
            ph.text_frame.text = title
        elif idx == 10:   # key-message line: left blank on purpose, positioned as in the rollup deck
            ph.left, ph.top, ph.width, ph.height = Emu(291470), Emu(1302519), Emu(10972800), Emu(525462)
        else:
            ph._element.getparent().remove(ph._element)
    return s


def _textbox(slide, text, x, y, w, h, size=12, bold=False, align=PP_ALIGN.CENTER, color=None):
    tb = slide.shapes.add_textbox(Emu(x), Emu(y), Emu(w), Emu(h))
    tf = tb.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.alignment = align
    r = p.add_run()
    r.text = text
    r.font.size = Pt(size)
    r.font.bold = bold
    if color is not None:
        r.font.color.rgb = color
    return tb


def _note(slide, extra: str = ""):
    _textbox(slide, NOTE + (extra and f" ({extra})"), 285436, NOTE_Y, 11300000, 261610, size=11, bold=True, align=PP_ALIGN.LEFT)


def _picture(slide, img, x, y, w, h):
    """aspect-fit the picture into the box (x, y, w, h), centred"""
    if not img:
        return None
    ar = img["w"] / img["h"]
    pw, ph = w, w / ar
    if ph > h:
        ph, pw = h, h * ar
    return slide.shapes.add_picture(io.BytesIO(base64.b64decode(img["png"])), Emu(int(x + (w - pw) / 2)), Emu(int(y + (h - ph) / 2)),
                                    Emu(int(pw)), Emu(int(ph)))


# ----------------------------------------------------------------- tables
def _lines(text: str, width_emu: float, pt: float) -> int:
    cpl = max(1.0, (width_emu - 100000) / (pt * 12700 * 0.52))
    return max(1, sum(math.ceil(max(1, len(part)) / cpl) for part in str(text).split("\n")))


def _col_widths(head, rows, total):
    w = []
    for j, h in enumerate(head):
        cells = [r["c"][j] for r in rows if "c" in r and j < len(r["c"])]
        longest = max([len(c) for c in cells] + [0])
        w.append(max(min(len(h), 18) * 0.75, min(longest, 28), 4))
    s = sum(w)
    return [total * x / s for x in w]


def _add_table(slide, head, rows, x, y, w, pt):
    """rows: [{'c': [...]} | {'hdr': '...'}]; returns the bottom y of the table"""
    n = len(head)
    widths = _col_widths(head, rows, w)
    gf = slide.shapes.add_table(len(rows) + 1, n, Emu(x), Emu(y), Emu(w), Emu(200000))
    tbl = gf.table
    for j, cw in enumerate(widths):
        tbl.columns[j].width = Emu(int(cw))
    total_h = 0

    def fill(cell, text, bold=False, align=PP_ALIGN.CENTER, color=None):
        cell.margin_left = cell.margin_right = Emu(45000)
        cell.margin_top = cell.margin_bottom = Emu(18000)
        cell.vertical_anchor = MSO_ANCHOR.MIDDLE
        tf = cell.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.alignment = align
        p.font.size = Pt(pt)
        r = p.add_run()
        r.text = text if text != "" else "\u00a0"   # an empty run falls back to the 18pt default and inflates the row
        r.font.size = Pt(pt)
        r.font.bold = bold
        if color is not None:
            r.font.color.rgb = color

    left_cols = {j for j in range(n) if max([len(r["c"][j]) for r in rows if "c" in r and j < len(r["c"])] + [0]) > 14 or j == 0}
    h0 = max(_lines(h, widths[j], pt) for j, h in enumerate(head)) * pt * 12700 * 1.2 + 40000
    tbl.rows[0].height = Emu(int(h0))
    total_h += h0
    for j, h in enumerate(head):
        fill(tbl.cell(0, j), h, bold=True)
    for i, r in enumerate(rows, start=1):
        if "hdr" in r:
            c0 = tbl.cell(i, 0)
            c0.merge(tbl.cell(i, n - 1))
            fill(c0, r["hdr"], bold=True, align=PP_ALIGN.LEFT, color=RGBColor(0x0B, 0x3A, 0x6F))
            c0.fill.solid()
            c0.fill.fore_color.rgb = RGBColor(0xDF, 0xE8, 0xF4)
            h = _lines(r["hdr"], w, pt) * pt * 12700 * 1.2 + 40000
        else:
            cells = (r["c"] + [""] * n)[:n]
            for j, t in enumerate(cells):
                fill(tbl.cell(i, j), t, align=PP_ALIGN.LEFT if j in left_cols else PP_ALIGN.CENTER)
            h = max(_lines(t, widths[j], pt) for j, t in enumerate(cells)) * pt * 12700 * 1.2 + 40000
        tbl.rows[i].height = Emu(int(h))
        total_h += h
    gf.height = Emu(int(total_h))
    return y + total_h


def _est_row_h(r, widths, pt, w):
    if "hdr" in r:
        return _lines(r["hdr"], w, pt) * pt * 12700 * 1.2 + 40000
    return max(_lines(t, widths[j], pt) for j, t in enumerate(r["c"])) * pt * 12700 * 1.2 + 40000


def _paginate(head, rows, w, pt, avail):
    widths = _col_widths(head, rows, w)
    head_h = max(_lines(h, widths[j], pt) for j, h in enumerate(head)) * pt * 12700 * 1.2 + 40000
    pages, cur, used, cur_hdr = [], [], head_h, None
    for r in rows:
        h = _est_row_h(r, widths, pt, w)
        if "hdr" in r:
            cur_hdr = r
        if cur and used + h > avail:
            pages.append(cur)
            cur, used = [], head_h
            if "c" in r and cur_hdr is not None:   # keep the program sub-header on a continued page
                hh = _est_row_h(cur_hdr, widths, pt, w)
                cur.append(cur_hdr)
                used += hh
        cur.append(r)
        used += h
    if cur:
        pages.append(cur)
    return pages


def _table_slides(prs, title, tbl, pt=10, extra_note=None, max_pages=12):
    if not tbl or not tbl["rows"]:
        return []
    out = []
    pages = _paginate(tbl["head"], tbl["rows"], RIGHT - LEFT, pt, BOTTOM - TOP - 80000)
    for i, rows in enumerate(pages[:max_pages]):
        s = _content_slide(prs, title + (f" ({i + 1}/{len(pages)})" if len(pages) > 1 else ""))
        _add_table(s, tbl["head"], rows, LEFT, TOP, RIGHT - LEFT, pt)
        if extra_note:
            _textbox(s, extra_note, 285436, NOTE_Y, 11300000, 261610, size=10, align=PP_ALIGN.LEFT)
        out.append(s)
    return out


# ----------------------------------------------------------------- charts
def _nice_step(span: float, target: int = 6) -> float:
    raw = span / target
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag


def _axis_range(lo: float, hi: float):
    if hi - lo < 1e-9:
        lo, hi = lo - 0.05, hi + 0.05
    step = _nice_step(hi - lo)
    return math.floor(lo / step + 1e-9) * step, math.ceil(hi / step - 1e-9) * step, step


def _style_axis(ax, title, fmt, size=11):
    ax.has_major_gridlines = True
    ax.major_gridlines.format.line.color.rgb = RGBColor(0xD9, 0xD9, 0xD9)
    ax.major_gridlines.format.line.width = Pt(0.5)
    ax.tick_labels.font.size = Pt(size)
    ax.tick_labels.number_format = fmt
    ax.tick_labels.number_format_is_linked = False
    ax.format.line.color.rgb = RGBColor(0x7F, 0x7F, 0x7F)
    ax.has_title = True
    tf = ax.axis_title.text_frame
    tf.text = title
    r = tf.paragraphs[0].runs[0]
    r.font.size = Pt(size + 1)
    r.font.bold = False


def _set_plot_layout(chart, x, y, w, h):
    plot_area = chart._chartSpace.chart.plotArea
    old = plot_area.find(qn("c:layout"))
    if old is not None:
        plot_area.remove(old)
    lay = etree.SubElement(plot_area, qn("c:layout"))
    plot_area.remove(lay)
    plot_area.insert(0, lay)
    ml = etree.SubElement(lay, qn("c:manualLayout"))
    for tag, val in (("layoutTarget", "inner"), ("xMode", "edge"), ("yMode", "edge"), ("x", x), ("y", y), ("w", w), ("h", h)):
        etree.SubElement(ml, qn("c:" + tag)).set("val", str(val))


def _label_offset(dlbl, dy):
    """shift a data label vertically by dy (fraction of the chart height) from its default position"""
    lay = etree.Element(qn("c:layout"))
    ml = etree.SubElement(lay, qn("c:manualLayout"))
    etree.SubElement(ml, qn("c:x")).set("val", "0")
    etree.SubElement(ml, qn("c:y")).set("val", f"{dy:.5f}")
    dlbl.find(qn("c:idx")).addnext(lay)


def _vf_chart(slide, dom, x, y, w, h):
    series = [s for s in dom["series"] if s["pts"]]
    if not series:
        _textbox(slide, "No Vmin data for this domain / selection.", x, y + h // 2, w, 300000, size=14)
        return
    cd = XyChartData(number_format="0.000")
    for s in series:
        ser = cd.add_series(s["name"])
        for p in sorted(s["pts"], key=lambda q: q[0]):
            ser.add_data_point(p[0], p[1])
    gf = slide.shapes.add_chart(XL_CHART_TYPE.XY_SCATTER_LINES, Emu(x), Emu(y), Emu(w), Emu(h), cd)
    ch = gf.chart
    ch.font.size = Pt(11)
    ch.has_legend = False
    ch.has_title = True
    ch.chart_title.text_frame.text = f"{dom['name']} - VF curve (Vmin @ UPM target)" if dom.get("upm") else f"{dom['name']} - VF curve (median Vmin)"
    ch.chart_title.text_frame.paragraphs[0].runs[0].font.size = Pt(14)
    ch.chart_title.text_frame.paragraphs[0].runs[0].font.bold = True
    ch.chart_title.include_in_layout = False

    xs = [p[0] for s in series for p in s["pts"]]
    ys = [p[1] for s in series for p in s["pts"]]
    x0, x1, xstep = _axis_range(min(xs), max(xs))
    ypad = (max(ys) - min(ys)) * 0.08 or 0.02
    y0, y1, ystep = _axis_range(min(ys) - ypad, max(ys) + ypad)
    xa, ya = ch.category_axis, ch.value_axis
    xa.minimum_scale, xa.maximum_scale, xa.major_unit = x0, x1, xstep
    ya.minimum_scale, ya.maximum_scale, ya.major_unit = y0, y1, ystep
    _style_axis(xa, "Frequency [GHz]", "0.0")
    _style_axis(ya, dom["ylab"], "0.00")
    xa.has_major_gridlines = False
    xa.tick_label_position = XL_TICK_LABEL_POSITION.LOW
    ya.tick_label_position = XL_TICK_LABEL_POSITION.LOW

    px, py, pw, ph = 0.12, 0.13, 0.60, 0.64
    _set_plot_layout(ch, px, py, pw, ph)

    # name label at the last point of every line, same colour as the line, dodged vertically so the labels do not overlap
    last = []
    for i, s in enumerate(series):
        pts = sorted(s["pts"], key=lambda q: q[0])
        frac = py + ph * (1 - (pts[-1][1] - y0) / (y1 - y0))
        last.append([i, len(pts) - 1, frac])
    gap = 0.052
    hgt = {i: gap * (2 if len(series[i]["name"]) > 17 else 1) for i in range(len(series))}   # long labels wrap onto two lines
    order = sorted(last, key=lambda t: t[2])
    adj = [t[2] for t in order]
    for k in range(1, len(adj)):
        adj[k] = max(adj[k], adj[k - 1] + (hgt[order[k - 1][0]] + hgt[order[k][0]]) / 2)
    over = adj[-1] - (py + ph + 0.03)
    if over > 0:
        adj = [a - over for a in adj]
        for k in range(len(adj) - 2, -1, -1):
            adj[k] = min(adj[k], adj[k + 1] - (hgt[order[k][0]] + hgt[order[k + 1][0]]) / 2)
    offs = {t[0]: a - t[2] for t, a in zip(order, adj)}

    for plot_ser, s, (_, n_last, _) in zip(ch.plots[0].series, series, last):
        col = rgb(s["color"])
        plot_ser.smooth = False
        plot_ser.format.line.color.rgb = col
        plot_ser.format.line.width = Pt(2.25)
        if s.get("pale"):   # optional: pale companion line (e.g. Vmin + guardband), thinner, no markers
            plot_ser.format.line.width = Pt(1.75)
            plot_ser.marker.style = XL_MARKER_STYLE.NONE
        elif s["dash"]:
            plot_ser.format.line.dash_style = MSO_LINE.DASH
            plot_ser.marker.style = XL_MARKER_STYLE.NONE
        else:
            plot_ser.marker.style = XL_MARKER_STYLE.CIRCLE
            plot_ser.marker.size = 7
            plot_ser.marker.format.fill.solid()
            plot_ser.marker.format.fill.fore_color.rgb = col
            plot_ser.marker.format.line.color.rgb = col
            pts = sorted(s["pts"], key=lambda q: q[0])
            for k, p in enumerate(pts):
                if p[2]:   # median of the distribution (weak fit / no UPM): hollow marker
                    pm = plot_ser.points[k].marker
                    pm.style = XL_MARKER_STYLE.CIRCLE
                    pm.size = 7
                    pm.format.fill.solid()
                    pm.format.fill.fore_color.rgb = RGBColor(255, 255, 255)
                    pm.format.line.color.rgb = col
        dl = plot_ser.points[n_last].data_label
        tf = dl.text_frame
        tf.text = s["name"]
        run = tf.paragraphs[0].runs[0]
        run.font.size = Pt(10)
        run.font.bold = True
        run.font.color.rgb = col
        dl.position = XL_LABEL_POSITION.RIGHT
        _label_offset(dl._dLbl, offs[series.index(s)])


def _picture_header(slide, text, x, y, w):
    _textbox(slide, text, x, y, w, 276999, size=12)


def _domain_slide(prs, dom, meta):
    s = _content_slide(prs, f"{dom['name']} VF curve")
    cw = 5750000
    rx = LEFT + cw + 120000
    rw = RIGHT - rx
    par = dom.get("pareto")
    wide = bool(par) and par["w"] / par["h"] > 4.0   # many programs: a half-width pareto would be unreadable
    if wide:
        top_h = 2900000
        _vf_chart(s, dom, LEFT, TOP, cw, top_h)
        _picture_header(s, "Vmin limiter DTS analysis", rx, TOP, rw)
        _picture(s, dom.get("dts"), rx, TOP + 290000, rw, top_h - 290000)
        py = TOP + top_h + 40000
        _picture_header(s, "Limiter pareto analysis", LEFT, py, RIGHT - LEFT)
        _picture(s, par, LEFT, py + 290000, RIGHT - LEFT, BOTTOM - py - 290000)
        if not dom.get("dts"):
            _textbox(s, "No DTS data for this domain / selection.", rx, TOP + 1300000, rw, 300000, size=12)
    else:
        _vf_chart(s, dom, LEFT, TOP, cw, BOTTOM - TOP)
        _picture_header(s, "Limiter pareto analysis", rx, TOP, rw)
        _picture(s, par, rx, TOP + 290000, rw, 1850000)
        _picture_header(s, "Vmin limiter DTS analysis", rx, TOP + 2220000, rw)
        _picture(s, dom.get("dts"), rx, TOP + 2220000 + 290000, rw, BOTTOM - (TOP + 2510000))
        if not par:
            _textbox(s, "No limiter data for this domain / selection.", rx, TOP + 900000, rw, 300000, size=12)
        if not dom.get("dts"):
            _textbox(s, "No DTS data for this domain / selection.", rx, TOP + 3200000, rw, 300000, size=12)
    info = f"{dom['pu']} / {dom['die']}"
    if dom.get("upm"):
        tail = f", target {dom['target']}"
        budget = max(12, 92 - len(info) - len(tail) - len("; UPM "))
        u = str(dom["upm"])
        info += "; UPM " + (u if len(u) <= budget else u[:budget - 1] + "…") + tail
    else:
        info += "; UPM unavailable (median Vmin)"
    _note(s, info)
    return s


# ----------------------------------------------------------------- overview / SICC
def _darker(c: str, k: float = 0.6) -> RGBColor:
    r = rgb(c)
    return RGBColor(int(r[0] * k), int(r[1] * k), int(r[2] * k))


def _upm_slide(prs, dom):
    """Top-frequency Vmin vs UPM of one domain: native XY scatter (embedded Excel), one marker series per test program plus its linear fit and the UPM target line.
    dom = {name, die, pu, upm, target, series: [{name, color, f, pts: [[upm, vmin], ...], fit: {a, b, lo, hi, r2} | None}]}"""
    series = [s for s in dom["series"] if s["pts"]]
    shared = dom.get("shared_f")   # optional: one common frequency for all test programs
    s = _content_slide(prs, f"{dom['name']} - Vmin vs UPM @ {shared:g} GHz" if shared else f"{dom['name']} - top frequency Vmin vs UPM")
    if not series:
        _textbox(s, "No Vmin data for this domain / selection.", LEFT, TOP + 1500000, RIGHT - LEFT, 300000, size=14)
        return s
    xs = [p[0] for q in series for p in q["pts"]] + [dom["target"]]
    ys = [p[1] for q in series for p in q["pts"]]
    x0, x1, xstep = _axis_range(min(xs), max(xs))
    ypad = (max(ys) - min(ys)) * 0.05 or 0.02
    y0, y1, ystep = _axis_range(min(ys) - ypad, max(ys) + ypad)

    cd = XyChartData(number_format="0.000")
    for q in series:
        ser = cd.add_series(f"{q['name']} @ {q['f']:g} GHz ({len(q['pts'])} units)")
        for p in q["pts"]:
            ser.add_data_point(p[0], p[1])
    fits = []
    for q in series:
        f = q.get("fit")
        if f:
            ser = cd.add_series(f"fit {q['name']} (R2 {f['r2']:.2f})" if f.get("r2") is not None else f"fit {q['name']}")
            ser.add_data_point(f["lo"], f["a"] * f["lo"] + f["b"])
            ser.add_data_point(f["hi"], f["a"] * f["hi"] + f["b"])
            fits.append(q)
    tser = cd.add_series(f"UPM target {dom['target']:g}")
    tser.add_data_point(dom["target"], y0)
    tser.add_data_point(dom["target"], y1)

    gf = s.shapes.add_chart(XL_CHART_TYPE.XY_SCATTER_LINES, Emu(LEFT), Emu(TOP), Emu(RIGHT - LEFT), Emu(BOTTOM - TOP), cd)
    ch = gf.chart
    ch.font.size = Pt(11)
    ch.has_title = True
    ch.chart_title.text_frame.text = (f"{dom['name']} - Vmin vs UPM at {shared:g} GHz (shared by all test programs)" if shared
                                      else f"{dom['name']} - Vmin vs UPM at the top frequency of each test program")
    ch.chart_title.text_frame.paragraphs[0].runs[0].font.size = Pt(14)
    ch.chart_title.text_frame.paragraphs[0].runs[0].font.bold = True
    ch.chart_title.include_in_layout = False
    ch.has_legend = True
    ch.legend.position = XL_LEGEND_POSITION.RIGHT
    ch.legend.include_in_layout = False
    ch.legend.font.size = Pt(10)
    xa, ya = ch.category_axis, ch.value_axis
    xa.minimum_scale, xa.maximum_scale, xa.major_unit = x0, x1, xstep
    ya.minimum_scale, ya.maximum_scale, ya.major_unit = y0, y1, ystep
    _style_axis(xa, f"{dom['name']} normalized UPM", "0.00")
    _style_axis(ya, "Vmin (V)", "0.00")
    xa.tick_label_position = XL_TICK_LABEL_POSITION.LOW
    ya.tick_label_position = XL_TICK_LABEL_POSITION.LOW

    plot_series = list(ch.plots[0].series)
    n = len(series)
    for ps, q in zip(plot_series[:n], series):
        col = rgb(q["color"])
        ps.smooth = False
        ps.format.line.fill.background()
        ps.marker.style = XL_MARKER_STYLE.CIRCLE
        ps.marker.size = 3
        ps.marker.format.fill.solid()
        ps.marker.format.fill.fore_color.rgb = col
        ps.marker.format.line.color.rgb = col
    for ps, q in zip(plot_series[n:n + len(fits)], fits):
        ps.smooth = False
        ps.format.line.color.rgb = _darker(q["color"])
        ps.format.line.width = Pt(2.5)
        ps.marker.style = XL_MARKER_STYLE.NONE
    tl = plot_series[-1]
    tl.smooth = False
    tl.format.line.color.rgb = RGBColor(0xC0, 0x39, 0x2B)
    tl.format.line.width = Pt(1.5)
    tl.format.line.dash_style = MSO_LINE.DASH
    tl.marker.style = XL_MARKER_STYLE.NONE
    info = f"{dom['pu']} / {dom['die']}; UPM {dom['upm']}; dark lines = linear fit per test program"
    _note(s, info[:120])
    return s


# ----------------------------------------------------------------- overview / SICC
def _overview_slides(prs, ov):
    units, upm = ov.get("units"), ov.get("upm")
    if units and upm and len(units["rows"]) + len(upm["rows"]) <= 12:
        s = _content_slide(prs, "Overview - good units and median UPM")
        y = _add_table(s, units["head"], units["rows"], LEFT, TOP, RIGHT - LEFT, 10)
        _add_table(s, upm["head"], upm["rows"], LEFT, y + 200000, RIGHT - LEFT, 10)
    else:
        _table_slides(prs, "Overview - good units in the database", units)
        _table_slides(prs, "Overview - median UPM per test program", upm)
    cap = ov.get("cap")
    if cap and cap.get("img"):
        s = _content_slide(prs, "Overview - capability: SICC vs UPM")
        _picture(s, cap["img"], LEFT, TOP, RIGHT - LEFT, BOTTOM - TOP)
    _table_slides(prs, "Overview - flow matrix", ov.get("flow"), pt=9)
    _table_slides(prs, "Overview - units landed per flow", ov.get("landed"), pt=10)


def _num(t):
    try:
        return float(str(t).split()[0])
    except (ValueError, IndexError):
        return None


def _sicc_chart(slide, head, hdr, rows, x, y, w, h):
    want = [("PreSi target", "00A651"), ("Raw SICC V1 @ UPM target", "7F7F7F"),
            ("Tester @ ref SICC V1 @ UPM target", "1F77B4"), ("System @ ref SICC V1 @ UPM target", "D62728")]
    cols = [(i, n, c) for n, c in want for i in [head.index(n)] if n in head]
    cats = [r["c"][0] + (f" ({r['c'][1]})" if len(r["c"]) > 1 and r["c"][1] else "") for r in rows]
    cd = CategoryChartData(number_format="0.00")
    cd.categories = cats
    kept = []
    for i, n, c in cols:
        vals = [_num(r["c"][i]) for r in rows]
        if any(v is not None for v in vals):
            cd.add_series(n, vals)
            kept.append(c)
    if not kept:
        return
    gf = slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Emu(x), Emu(y), Emu(w), Emu(h), cd)
    ch = gf.chart
    ch.font.size = Pt(11)
    ch.has_title = True
    ch.chart_title.text_frame.text = "SICC V1 @ UPM target vs PreSi target" + (f" - {hdr}" if hdr else "")
    ch.chart_title.text_frame.paragraphs[0].runs[0].font.size = Pt(14)
    ch.chart_title.text_frame.paragraphs[0].runs[0].font.bold = True
    ch.has_legend = True
    ch.legend.position = XL_LEGEND_POSITION.BOTTOM
    ch.legend.include_in_layout = False
    ch.legend.font.size = Pt(11)
    va = ch.value_axis
    _style_axis(va, "SICC V1 (normalized)", "0.0")
    ch.category_axis.tick_labels.font.size = Pt(11)
    ch.category_axis.has_major_gridlines = False
    plot = ch.plots[0]
    plot.gap_width = 60
    plot.has_data_labels = True
    plot.data_labels.number_format = "0.00"
    plot.data_labels.number_format_is_linked = False
    plot.data_labels.font.size = Pt(9)
    plot.data_labels.position = XL_LABEL_POSITION.OUTSIDE_END
    for ser, c in zip(plot.series, kept):
        ser.format.fill.solid()
        ser.format.fill.fore_color.rgb = RGBColor.from_string(c)


def _split_blocks(tbl):
    blocks, cur = [], None
    for r in tbl["rows"]:
        if "hdr" in r:
            cur = {"hdr": r["hdr"], "rows": []}
            blocks.append(cur)
        else:
            if cur is None:
                cur = {"hdr": "", "rows": []}
                blocks.append(cur)
            cur["rows"].append(r)
    return blocks


def _sicc_slides(prs, sc):
    tgt = sc.get("target")
    note = (sc.get("presiSrc") or "").strip() or None
    if tgt and tgt["rows"]:
        blocks = [b for b in _split_blocks(tgt) if b["rows"]]
        blocks.sort(key=lambda b: 0 if "pooled" in b["hdr"].lower() else 1)
        blocks = blocks[:8]
        _table_slides(prs, "SICC - normalized analysis per domain",
                      {"head": tgt["head"], "rows": [r for b in blocks for r in ([{"hdr": b["hdr"]}] if b["hdr"] else []) + b["rows"]]},
                      pt=9, extra_note=(note[:220] if note else None))
        b = blocks[0]
        s = _content_slide(prs, "SICC - SICC at UPM target vs PreSi target")
        _sicc_chart(s, tgt["head"], b["hdr"].replace("Test program: ", ""), b["rows"], LEFT, TOP, RIGHT - LEFT, BOTTOM - TOP)
    if sc.get("s2t"):
        _table_slides(prs, "SICC - S2T multiplier (System @ ref / Tester @ ref)", sc["s2t"], pt=10)
    if sc.get("box"):
        s = _content_slide(prs, "SICC - distribution")
        _picture(s, sc["box"], LEFT, TOP, RIGHT - LEFT, BOTTOM - TOP)
    if sc.get("sc"):
        s = _content_slide(prs, "SICC - SICC vs UPM")
        _picture(s, sc["sc"], LEFT, TOP, RIGHT - LEFT, BOTTOM - TOP)


# ----------------------------------------------------------------- entry point
def _tracking_deck_slides(prs, tr, ax_label="Post-Si"):
    """Tracking tables (Vmin, SICC & CDYN) of the dashboard's selected program as native tables."""
    rows = (tr or {}).get("rows") or []
    if not rows:
        return {}
    import tracking_slides
    records = {"Vmin": [], "SICC": [], "CDYN": []}
    for r in rows:
        if r.get("s") in records:
            records[r["s"]].append({k: r.get(k) for k in ("d", "c", "fl", "f", "pre", "post", "gap", "gb", "lim", "s2t")})
    program = str(tr.get("program") or "")
    model = str(tr.get("preSiModel") or "")
    tol = float(tr.get("tolerance") or 0.10)
    note = (f"Post-Si: {program}; Pre-Si: {model} model. " if model else f"Post-Si: {program}. ") + \
        f"Gap = (Post-Si - Pre-Si) / Pre-Si; green within +/-{tol * 100:g}%. Values at the UPM target (median where the UPM fit is weak)."
    return tracking_slides.add_tracking_slides(prs, _content_slide, records, ax_label=ax_label, cmp_label=None, tolerance=tol, footnote=note)


def build_deck(payload: dict, template: Path, out_dir: Path, now: dt.datetime | None = None) -> Path:
    now = now or dt.datetime.now()
    prs = Presentation(str(template))
    _drop_template_slides(prs)

    iso = now.isocalendar()
    meta = payload.get("meta", {})
    progs = [p["name"] for p in meta.get("programs", [])]
    t = prs.slides.add_slide(_layout(prs, "Title Slide"))
    for ph in t.placeholders:
        if ph.placeholder_format.idx == 0:
            ph.text_frame.text = "Parametric rollup"
        elif ph.placeholder_format.idx == 1:
            shown = ", ".join(progs[:4]) + (f" (+{len(progs) - 4} more)" if len(progs) > 4 else "")
            ph.text_frame.text = f"WW{iso[1]:02d} {shown}"
            ph.text_frame.add_paragraph().text = now.strftime("%Y-%m-%d")

    _overview_slides(prs, payload.get("overview", {}))
    _tracking_deck_slides(prs, payload.get("tracking"), ax_label="NVLAX")
    for dom in payload.get("domains", []):
        if not any(s.get("pts") for s in dom.get("series", [])) and not dom.get("pareto") and not dom.get("dts"):
            continue   # nothing to show for this domain with the current filters
        _domain_slide(prs, dom, meta)
    for dom in payload.get("upm_scatter", []):   # optional: top-frequency Vmin vs UPM, not sent by the report's POR export
        _upm_slide(prs, dom)
    _sicc_slides(prs, payload.get("sicc", {}))

    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{iso[0]}_{iso[1]:02d}_NVL-AX_Parametric_rollup.pptx"
    try:
        prs.save(str(out))
    except PermissionError:   # the previous export is open in PowerPoint
        out = out.with_name(out.stem + now.strftime("_%Y%m%d_%H%M%S") + ".pptx")
        prs.save(str(out))
    return out
