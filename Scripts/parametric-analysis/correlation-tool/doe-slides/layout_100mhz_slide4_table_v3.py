from pathlib import Path
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.dml.color import RGBColor

BASE = Path(r"R:\Products\NVL\NVL-AX\Analysis\100MHZ DOE")
SOURCE = BASE / "NVL_100MHz_DOE_vs_POR_25K00__Review1_SA-ATOM_FM_compare_clarified_v2.pptx"
OUTPUT = BASE / "NVL_100MHz_DOE_vs_POR_25K00__Review1_SA-ATOM_FM_compare_clarified_v3.pptx"

prs = Presentation(str(SOURCE))
slide = prs.slides[3]

# Compact title
slide.shapes[0].text = "Flow Matrix Changes — Interpolation-Error Improvement"
tf = slide.shapes[0].text_frame
tf.margin_left = Inches(0.02)
tf.margin_right = Inches(0.02)
tf.margin_top = 0
tf.margin_bottom = 0
slide.shapes[0].left = Inches(0.417)
slide.shapes[0].top = Inches(0.20)
slide.shapes[0].width = Inches(12.0)
slide.shapes[0].height = Inches(0.58)
for p in tf.paragraphs:
    p.font.name = "Aptos"
    p.font.size = Pt(19)
    p.font.bold = True
    p.font.color.rgb = RGBColor(0, 174, 239)

# Compact explanation and summary
slide.shapes[1].text = (
    "Old = current POR flow matrix; Suggested = proposed DOE points. "
    "Error = measured Vmin minus interpolated Vmin. Mean = average across frequencies; "
    "Worst-case = largest error. Positive improvement = lower error. "
    "Summary: 7 of 9 improve on both metrics."
)
tf = slide.shapes[1].text_frame
tf.margin_left = Inches(0.02)
tf.margin_right = Inches(0.02)
tf.margin_top = 0
tf.margin_bottom = 0
slide.shapes[1].left = Inches(0.319)
slide.shapes[1].top = Inches(1.50)
slide.shapes[1].width = Inches(12.422)
slide.shapes[1].height = Inches(0.32)
for p in tf.paragraphs:
    p.font.name = "Aptos"
    p.font.size = Pt(8.5)
    p.font.color.rgb = RGBColor(31, 36, 46)

# Remove the old footer content so it cannot overlap the table
footer = slide.shapes[-1]
footer.text = ""
footer.left = Inches(0.319)
footer.top = Inches(6.20)
footer.width = Inches(12.422)
footer.height = Inches(0.30)

shape = next(sh for sh in slide.shapes if getattr(sh, "has_table", False))
table = shape.table
shape.left = Inches(0.319)
shape.top = Inches(1.88)
shape.width = Inches(12.422)
shape.height = Inches(3.32)

widths = [0.72, 1.25, 1.92, 1.08, 1.08, 1.18, 1.15, 1.15, 1.18, 1.71]
for c, width in enumerate(widths):
    table.columns[c].width = Inches(width)

table.rows[0].height = Inches(0.52)
for r in range(1, len(table.rows)):
    table.rows[r].height = Inches(0.234)

headers = [
    "Group", "Domain", "FM corners\nold → suggested",
    "Mean error\ncurrent\n(mV)", "Mean error\nsuggested\n(mV)", "Mean\nimprovement\n(mV)",
    "Worst-case\ncurrent\n(mV)", "Worst-case\nsuggested\n(mV)", "Worst-case\nimprovement\n(mV)", "Caveat",
]

for c, text in enumerate(headers):
    cell = table.cell(0, c)
    cell.text = text
    cell.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf = cell.text_frame
    tf.margin_left = Inches(0.025)
    tf.margin_right = Inches(0.025)
    tf.margin_top = Inches(0.01)
    tf.margin_bottom = Inches(0.01)
    for p in tf.paragraphs:
        p.alignment = PP_ALIGN.CENTER
        for run in p.runs:
            run.font.name = "Aptos"
            run.font.size = Pt(7.0)
            run.font.bold = True
            run.font.color.rgb = RGBColor(255, 255, 255)

for r in range(1, len(table.rows)):
    for c in range(len(table.columns)):
        cell = table.cell(r, c)
        cell.vertical_anchor = MSO_ANCHOR.MIDDLE
        tf = cell.text_frame
        tf.margin_left = Inches(0.018)
        tf.margin_right = Inches(0.018)
        tf.margin_top = Inches(0.005)
        tf.margin_bottom = Inches(0.005)
        tf.word_wrap = True
        for p in tf.paragraphs:
            p.alignment = PP_ALIGN.LEFT if c in (0, 1, 2, 9) else PP_ALIGN.CENTER
            for run in p.runs:
                run.font.name = "Aptos"
                run.font.size = Pt(6.5)
                run.font.color.rgb = RGBColor(31, 36, 46)

for r in range(1, len(table.rows)):
    domain = table.cell(r, 1).text.strip()
    if domain == "SAC_CCLK":
        table.cell(r, 9).text = "1.35 GHz off-grid"
    elif domain == "SA_ATOM":
        table.cell(r, 9).text = "4.0 GHz above 3.8 max"
    elif domain == "GT_SCN_100MHz_DOE":
        table.cell(r, 9).text = "F3 removed"
    elif domain == "CDIE_Core":
        table.cell(r, 9).text = "Both metrics worsen"
    elif domain == "CDIE_Atom":
        table.cell(r, 9).text = "Mean improves; max worsens"

prs.save(str(OUTPUT))
print(OUTPUT)
