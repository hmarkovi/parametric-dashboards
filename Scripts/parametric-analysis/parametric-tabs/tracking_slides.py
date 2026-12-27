"""Native PowerPoint slides of the Parametric dashboard tracking tables (Vmin, SICC and CDYN).

Layout and graphics follow the reviewed rollup deck (user-edited 2026-12-21):
  - Vmin: one slide per page of up to 9 domains; Domain cell merged over its corners; "Description" = "<corner> · <flow> · <f> GHz"
    (corner, flow and frequency share one column); Pre-Si, Post-Si <ax>, Post-Si <cmp>, Gap, GB, Limiter, Next steps, Help needed
  - SICC and CDYN share one slide: Metric (merged) | Domain | Pre-Si | Post-Si <ax> | Post-Si <cmp> | Gap | S2T | Next steps | Help needed
  - Post-Si cell is green when |gap| <= tolerance, red otherwise; a legend sits top right, an italic note directly under the table
  - the Pre-Si cells carry no markers; the note under the table says that Pre-Si values are interpolated where the model has no point
"""
from __future__ import annotations

import math

from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Emu, Pt

HEADER_BLUE = RGBColor(0x00, 0x56, 0x95)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
DARK = RGBColor(0x16, 0x16, 0x16)
GREEN = RGBColor(0x8E, 0xD1, 0x53)
RED = RGBColor(0xFF, 0x5B, 0x5B)
DOMAIN_BLUE = RGBColor(0x00, 0x56, 0x95)
LEGEND_BLUE = RGBColor(0x00, 0x68, 0xB5)
LEGEND_RED = RGBColor(0xC0, 0x00, 0x00)
NOTE_GREY = RGBColor(0x52, 0x52, 0x52)
GRID = "404040"
SEPARATOR = "004A86"

TABLE_LEFT = 292608
VMIN_TOP, VMIN_HEADER_H, VMIN_ROW_H, VMIN_DOMAINS_PER_PAGE = 685800, 365760, 182879, 9
SICC_TOP, SICC_HEADER_H, SICC_ROW_H, SICC_ROWS_PER_PAGE = 777240, 457200, 347472, 13
TITLE_BOX = (100000, 25000, 7955279, 570000)
FOOTNOTE_Y = 6122600
NOTE = "Note: Pre-Si values are interpolated where not available in the Pre-Si model."

VMIN_HEADERS = ["Domain", "Description", "Pre-Si [V]", "{ax} [V]", "{cmp} [V]", "Gap [%]", "GB [mV]", "Limiter", "Next steps", "Help needed"]
# Vmin column widths (EMU); the comparison column is dropped (its width goes to the description) when there is no comparison program
VMIN_WIDTHS = [822960, 1428000, 1000000, 1100000, 1135440, 594360, 548640, 1554480, 2194560, 1005840]
SICC_HEADERS = ["Metric", "Domain", "Pre-Si", "{ax}", "{cmp}", "Gap [%]", "S2T", "Next steps", "Help needed"]
SICC_WIDTHS = [914400, 1005840, 1188720, 1188720, 1188720, 822960, 731520, 2926080, 1371600]
CORNER_ORDER = {"LFM": 0, "HFM": 1, "TFM": 2}


def fmt(value, places: int = 3, suffix: str = "") -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "n/a"
    return f"{number:.{places}f}{suffix}" if math.isfinite(number) else "n/a"


def fmt_gap(gap) -> str:
    return "n/a" if gap is None else fmt(float(gap) * 100, 1, "%")


def interp_in_range(points, frequency):
    """Linear interpolation on the measured points only: (value, 'exact'|'interpolated') or (None, '') outside the curve."""
    pts = sorted((float(f), float(v)) for f, v in points if f is not None and v is not None)
    if not pts or frequency < pts[0][0] - 1e-9 or frequency > pts[-1][0] + 1e-9:
        return None, ""
    for f, v in pts:
        if abs(frequency - f) <= 1e-9:
            return v, "exact"
    for (f0, v0), (f1, v1) in zip(pts, pts[1:]):
        if f0 < frequency < f1:
            return v0 + (v1 - v0) * (frequency - f0) / (f1 - f0), "interpolated"
    return None, ""


# ------------------------------------------------------------------ cells
def _border(tc_pr, edge: str, width: int, color: str) -> None:
    line = OxmlElement(f"a:ln{edge}")
    line.set("w", str(width))
    solid = OxmlElement("a:solidFill")
    clr = OxmlElement("a:srgbClr")
    clr.set("val", color)
    solid.append(clr)
    line.append(solid)
    tc_pr.append(line)


def _cell(cell, text: str, *, size: float, bold=False, color=DARK, fill=WHITE, align=PP_ALIGN.CENTER,
          top=None, bottom=None) -> None:
    """One cell: 0.04in side / 0.01in top-bottom margins, centred vertically, 0.75pt grey borders, solid fill."""
    cell.margin_left = cell.margin_right = Emu(36576)
    cell.margin_top = cell.margin_bottom = Emu(9144)
    cell.vertical_anchor = MSO_ANCHOR.MIDDLE
    paragraph = cell.text_frame.paragraphs[0]
    paragraph.alignment = align
    if text:
        run = paragraph.add_run()
        run.text = text
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.color.rgb = color
    paragraph._p.get_or_add_endParaRPr().set("sz", str(int(size * 100)))
    tc_pr = cell._tc.get_or_add_tcPr()
    _border(tc_pr, "L", 9525, GRID)
    _border(tc_pr, "R", 9525, GRID)
    _border(tc_pr, "T", *(top or (9525, GRID)))
    _border(tc_pr, "B", *(bottom or (9525, GRID)))
    cell.fill.solid()
    cell.fill.fore_color.rgb = fill


def _new_table(slide, rows: int, widths: list[int], top: int, header_h: int, row_h: int):
    height = header_h + row_h * (rows - 1)
    shape = slide.shapes.add_table(rows, len(widths), Emu(TABLE_LEFT), Emu(top), Emu(sum(widths)), Emu(height))
    table = shape.table
    table.horz_banding = False
    for index, width in enumerate(widths):
        table.columns[index].width = Emu(width)
    table.rows[0].height = Emu(header_h)
    for r in range(1, rows):
        table.rows[r].height = Emu(row_h)
    return shape, table


def _drop_column(widths: list[int], headers: list[str], index: int, give_to: int) -> tuple[list[int], list[str]]:
    widths = list(widths)
    widths[give_to] += widths[index]
    return [w for i, w in enumerate(widths) if i != index], [h for i, h in enumerate(headers) if i != index]


def _gap_fill(gap, tolerance: float):
    if gap is None:
        return WHITE
    return GREEN if abs(float(gap)) <= tolerance else RED


# ------------------------------------------------------------------ slide furniture
def _title(slide) -> None:
    for placeholder in slide.placeholders:
        if placeholder.placeholder_format.idx == 0:
            placeholder.left, placeholder.top, placeholder.width, placeholder.height = (Emu(v) for v in TITLE_BOX)
            body = placeholder.text_frame._txBody.find(qn("a:bodyPr"))
            for child in list(body):
                body.remove(child)
            fit = OxmlElement("a:normAutofit")
            fit.set("fontScale", "90000")
            body.append(fit)
            return


def _legend(slide, ax_label: str) -> None:
    for y_box, y_text, color, text_color, text in (
            (109728, 73152, GREEN, LEGEND_BLUE, f"Post-Si {ax_label} tracks Pre-Si (green)"),
            (356616, 320040, RED, LEGEND_RED, f"Post-Si {ax_label} misses Pre-Si (red)")):
        box = slide.shapes.add_shape(1, Emu(8229600), Emu(y_box), Emu(731520), Emu(182880))
        box.fill.solid()
        box.fill.fore_color.rgb = color
        box.line.fill.background()
        box.shadow.inherit = False
        tb = slide.shapes.add_textbox(Emu(9052560), Emu(y_text), Emu(2926080), Emu(237744))
        frame = tb.text_frame
        frame.word_wrap = False
        frame.margin_top = frame.margin_bottom = 0
        run = frame.paragraphs[0].add_run()
        run.text = text
        run.font.size = Pt(11)
        run.font.color.rgb = text_color


def _note(slide, y: int, width: int) -> None:
    tb = slide.shapes.add_textbox(Emu(TABLE_LEFT), Emu(y), Emu(width), Emu(155448))
    frame = tb.text_frame
    frame.word_wrap = False
    frame.margin_left, frame.margin_top, frame.margin_bottom = Emu(18288), 0, 0
    run = frame.paragraphs[0].add_run()
    run.text = NOTE
    run.font.size = Pt(9)
    run.font.italic = True
    run.font.color.rgb = NOTE_GREY


def _footnote(slide, text: str) -> None:
    if not text:
        return
    tb = slide.shapes.add_textbox(Emu(285436), Emu(FOOTNOTE_Y), Emu(11300000), Emu(261610))
    frame = tb.text_frame
    frame.word_wrap = True
    paragraph = frame.paragraphs[0]
    paragraph.alignment = PP_ALIGN.LEFT
    run = paragraph.add_run()
    run.text = text
    run.font.size = Pt(8.19)
    run.font.bold = False


# ------------------------------------------------------------------ Vmin
def _vmin_pages(rows: list[dict], domain_order: list[str] | None) -> list[list[tuple[str, list[dict]]]]:
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(row["d"], []).append(row)
    names = list(groups)
    if domain_order:
        rank = {d: i for i, d in enumerate(domain_order)}
        names.sort(key=lambda d: rank.get(d, 999))   # stable: unlisted domains keep their first-appearance order
    ordered = [(d, sorted(groups[d], key=lambda r: CORNER_ORDER.get(r.get("c"), 9))) for d in names]
    return [ordered[i:i + VMIN_DOMAINS_PER_PAGE] for i in range(0, len(ordered), VMIN_DOMAINS_PER_PAGE)]


def _vmin_slide(prs, content_slide, title: str, page, labels, tolerance: float, has_cmp: bool, footnote: str) -> None:
    slide = content_slide(prs, title)
    _title(slide)
    body_rows = sum(len(rows) for _, rows in page)
    widths, headers = list(VMIN_WIDTHS), [h.format(ax=labels["ax"], cmp=labels["cmp"]) for h in VMIN_HEADERS]
    headers[3] = f"Post-Si {labels['ax']} [V]"
    headers[4] = f"Post-Si {labels['cmp']} [V]"
    if not has_cmp:
        widths, headers = _drop_column(widths, headers, 4, 1)
    shape, table = _new_table(slide, body_rows + 1, widths, VMIN_TOP, VMIN_HEADER_H, VMIN_ROW_H)
    for c, header in enumerate(headers):
        _cell(table.cell(0, c), header, size=9, bold=True, color=WHITE, fill=HEADER_BLUE)
    r = 1
    for domain, rows in page:
        first = r
        for row in rows:
            desc = " \u00b7 ".join(x for x in (row.get("c") or "", row.get("fl") or "", f"{fmt(row.get('f'), 3)} GHz") if x)
            nvls = fmt(row.get("nvls"), 3) + ("*" if row.get("nvls") is not None and row.get("nvls_interp") else "")
            values = [domain if r == first else "", desc, fmt(row.get("pre"), 3), fmt(row.get("post"), 3)]
            if has_cmp:
                values.append(nvls)
            values += [fmt_gap(row.get("gap")), fmt(row.get("gb"), 1), row.get("lim") or "n/a", "", ""]
            gap_col = 3
            for c, text in enumerate(values):
                if c == 0:
                    _cell(table.cell(r, c), text, size=9, bold=True, color=DOMAIN_BLUE)
                else:
                    _cell(table.cell(r, c), text, size=7.5, align=PP_ALIGN.LEFT if c == 1 else PP_ALIGN.CENTER,
                          fill=_gap_fill(row.get("gap"), tolerance) if c == gap_col else WHITE)
            r += 1
        if r - first > 1:
            table.cell(first, 0).merge(table.cell(r - 1, 0))
    _legend(slide, labels["ax"])
    _note(slide, VMIN_TOP + VMIN_HEADER_H + VMIN_ROW_H * body_rows + 9144, sum(widths))
    _footnote(slide, footnote)


# ------------------------------------------------------------------ SICC and CDYN
def _sicc_pages(sicc: list[dict], cdyn: list[dict], domain_order: list[str] | None):
    def ordered(rows):
        if not domain_order:
            return list(rows)
        rank = {d: i for i, d in enumerate(domain_order)}
        return sorted(rows, key=lambda r: rank.get(r["d"], 999))
    flat = [("SICC", r) for r in ordered(sicc)] + [("CDYN", r) for r in ordered(cdyn)]
    return [flat[i:i + SICC_ROWS_PER_PAGE] for i in range(0, len(flat), SICC_ROWS_PER_PAGE)]


def _sicc_slide(prs, content_slide, title: str, page, labels, tolerance: float, has_cmp: bool, footnote: str) -> None:
    slide = content_slide(prs, title)
    _title(slide)
    widths, headers = list(SICC_WIDTHS), [h.format(ax=labels["ax"], cmp=labels["cmp"]) for h in SICC_HEADERS]
    headers[3] = f"Post-Si {labels['ax']}"
    headers[4] = f"Post-Si {labels['cmp']}"
    if not has_cmp:
        widths, headers = _drop_column(widths, headers, 4, 7)
    shape, table = _new_table(slide, len(page) + 1, widths, SICC_TOP, SICC_HEADER_H, SICC_ROW_H)
    for c, header in enumerate(headers):
        _cell(table.cell(0, c), header, size=11, bold=True, color=WHITE, fill=HEADER_BLUE)
    sep = (28575, SEPARATOR)
    first = 1
    for r, (metric, row) in enumerate(page, start=1):
        starts = r == 1 or page[r - 2][0] != metric
        if starts:
            first = r
        switch = starts and r > 1   # first row of a new metric block: thick rule above (and below the previous row)
        values = ["" if not starts else metric, row["d"], fmt(row.get("pre"), 3), fmt(row.get("post"), 3)]
        if has_cmp:
            values.append(fmt(row.get("nvls"), 3))
        values += [fmt_gap(row.get("gap")), fmt(row.get("s2t"), 3), "", ""]
        for c, text in enumerate(values):
            top = sep if switch and c >= 1 else None
            bottom = sep if r < len(page) and page[r][0] != metric and c >= 1 else None
            if c == 0:
                _cell(table.cell(r, c), text, size=14, bold=True, color=DOMAIN_BLUE)
            elif c == 1:
                _cell(table.cell(r, c), text, size=10, bold=True, color=DOMAIN_BLUE, top=top, bottom=bottom)
            else:
                _cell(table.cell(r, c), text, size=10, top=top, bottom=bottom,
                      fill=_gap_fill(row.get("gap"), tolerance) if c == 3 else WHITE)
    start = 1
    for r in range(2, len(page) + 2):
        if r == len(page) + 1 or page[r - 1][0] != page[start - 1][0]:
            if r - start > 1:
                table.cell(start, 0).merge(table.cell(r - 1, 0))
            start = r
    _legend(slide, labels["ax"])
    _note(slide, SICC_TOP + SICC_HEADER_H + SICC_ROW_H * len(page) + 64008, sum(widths))
    _footnote(slide, footnote)


# ------------------------------------------------------------------ entry point
def add_tracking_slides(prs, content_slide, records: dict, *, ax_label: str, cmp_label: str | None, tolerance: float = 0.10,
                        footnote: str = "", domain_order: list[str] | None = None) -> dict:
    """Append the tracking slides (Vmin pages, then one SICC + CDYN slide) to ``prs``.

    ``records`` = {"Vmin": [...], "SICC": [...], "CDYN": [...]}; every record has d (domain), post, pre, gap and, as available,
    c, fl, f, gb, lim, s2t, nvls (comparison value) and nvls_interp (True when interpolated in range).
    ``content_slide(prs, title)`` creates the slide from the template's "Title, Sub and Content" layout.
    """
    labels = {"ax": ax_label, "cmp": cmp_label or ""}
    has_cmp = bool(cmp_label)
    vmin_pages = _vmin_pages(records.get("Vmin", []), domain_order)
    vmin_pages = [p for p in vmin_pages if p]
    for index, page in enumerate(vmin_pages, start=1):
        title = "Parametric dashboard - Vmin" + (f" ({index}/{len(vmin_pages)})" if len(vmin_pages) > 1 else "")
        _vmin_slide(prs, content_slide, title, page, labels, tolerance, has_cmp, footnote)
    pages = _sicc_pages(records.get("SICC", []), records.get("CDYN", []), domain_order)
    pages = [p for p in pages if p]
    names = [n for n in ("SICC", "CDYN") if records.get(n)]
    for index, page in enumerate(pages, start=1):
        title = "Parametric dashboard - " + " & ".join(names) + (f" ({index}/{len(pages)})" if len(pages) > 1 else "")
        _sicc_slide(prs, content_slide, title, page, labels, tolerance, has_cmp, footnote)
    return {"Vmin": len(vmin_pages), "SICC_CDYN": len(pages)}
