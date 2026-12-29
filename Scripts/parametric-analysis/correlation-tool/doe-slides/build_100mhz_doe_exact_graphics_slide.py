from pathlib import Path
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.dml.color import RGBColor
from pptx.util import Inches, Pt

BASE = Path(r"R:\Products\NVL\NVL-AX\Analysis\100MHZ DOE")
TEMPLATE = BASE / "NVL_100MHz_DOE_vs_POR_25K00__Review1.pptx"
OUTPUT = BASE / "NVL_100MHz_DOE_Motivation_OneSlide.pptx"

NAVY = RGBColor(24, 54, 93)
BLUE = RGBColor(57, 125, 180)
ORANGE = RGBColor(230, 126, 34)
GREEN = RGBColor(56, 142, 60)
LIGHT_GREY = RGBColor(245, 247, 249)
LIGHT_BLUE = RGBColor(235, 244, 250)
WHITE = RGBColor(255, 255, 255)
DARK = RGBColor(31, 36, 46)
MID_GREY = RGBColor(105, 115, 125)


def remove_all_slides(prs):
    for slide_id in list(prs.slides._sldIdLst):
        prs.part.drop_rel(slide_id.rId)
        prs.slides._sldIdLst.remove(slide_id)


def add_text(slide, text, x, y, w, h, size=12, bold=False, color=DARK,
             align=PP_ALIGN.LEFT, valign=MSO_ANCHOR.MIDDLE):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame
    tf.clear()
    tf.margin_left = Inches(0.06)
    tf.margin_right = Inches(0.06)
    tf.margin_top = Inches(0.03)
    tf.margin_bottom = Inches(0.03)
    tf.word_wrap = True
    tf.vertical_anchor = valign
    p = tf.paragraphs[0]
    p.text = text
    p.alignment = align
    for run in p.runs:
        run.font.name = "Aptos"
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.color.rgb = color
    return box


def rect(slide, x, y, w, h, fill, line=None):
    shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))
    shape.fill.solid()
    shape.fill.fore_color.rgb = fill
    shape.line.fill.background() if line is None else setattr(shape.line.color, "rgb", line)
    return shape


prs = Presentation(str(TEMPLATE))
remove_all_slides(prs)
slide = prs.slides.add_slide(prs.slide_layouts[6])
slide.background.fill.solid()
slide.background.fill.fore_color.rgb = WHITE

add_text(slide, "100 MHz DOE: Better VF Testing Decisions", 0.42, 0.18, 12.45, 0.48,
         size=26, bold=True, color=NAVY)
add_text(slide, "Dense VF characterization turns high-resolution data into smarter test points, protecting product performance, battery life and test time",
         0.42, 0.66, 12.45, 0.38, size=12.5, color=MID_GREY)

# Left executive motivation panel
rect(slide, 0.42, 1.16, 2.55, 5.48, LIGHT_GREY)
add_text(slide, "WHY THE DOE", 0.66, 1.35, 2.05, 0.30, size=14, bold=True, color=NAVY)
motivations = [
    ("BATTERY LIFE", "Lower and more realistic\nworking voltages", GREEN),
    ("PERFORMANCE", "Preserve or improve\nhigh-frequency margins", BLUE),
    ("TEST TIME", "Remove redundant VF\ncorners without added error", ORANGE),
]
for i, (head, body, color) in enumerate(motivations):
    y = 1.83 + i * 1.18
    circ = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(0.68), Inches(y), Inches(0.48), Inches(0.48))
    circ.fill.solid(); circ.fill.fore_color.rgb = color; circ.line.fill.background()
    add_text(slide, str(i + 1), 0.68, y, 0.48, 0.48, size=15, bold=True,
             color=WHITE, align=PP_ALIGN.CENTER)
    add_text(slide, head, 1.28, y - 0.03, 1.45, 0.25, size=11, bold=True, color=color)
    add_text(slide, body, 1.28, y + 0.22, 1.45, 0.55, size=10.5, color=DARK)

# Tool description
rect(slide, 0.66, 5.55, 2.05, 0.82, LIGHT_BLUE)
add_text(slide, "HTML TOOL", 0.78, 5.66, 1.82, 0.23, size=10.5, bold=True, color=NAVY)
add_text(slide, "Compare candidate VF points and quantify interpolation error.",
         0.78, 5.88, 1.82, 0.42, size=8.8, color=DARK)

# Right: exact HTML tool assets
add_text(slide, "GT VF CURVE AND INTERPOLATION ERROR — EXACT HTML TOOL GRAPHICS", 3.18, 1.16, 9.70, 0.32,
         size=12.5, bold=True, color=NAVY)

# Exact select-points card, as in slide 3
select_card = BASE / "exact_gt_slide3_1.png"
slide.shapes.add_picture(str(select_card), Inches(3.18), Inches(1.50), width=Inches(9.72), height=Inches(1.16))

# Six and five point columns: exact HTML top VF and bottom penalty graphics
candidate_vf = BASE / "GT_candidate_6_vf_curve_top.png"
final_vf = BASE / "GT_final_5_vf_curve_top.png"
candidate_error = BASE / "GT_candidate_6_interpolation_error_bottom.png"
final_error = BASE / "GT_final_5_interpolation_error_bottom.png"

add_text(slide, "CANDIDATE — 6 POINTS (2.0 GHz included)", 3.18, 2.82, 4.78, 0.28,
         size=11, bold=True, color=BLUE)
slide.shapes.add_picture(str(candidate_vf), Inches(3.18), Inches(3.10), width=Inches(4.78), height=Inches(1.38))
slide.shapes.add_picture(str(candidate_error), Inches(3.18), Inches(4.48), width=Inches(4.78), height=Inches(1.52))

add_text(slide, "FINAL — 5 POINTS (2.0 GHz removed)", 8.12, 2.82, 4.78, 0.28,
         size=11, bold=True, color=ORANGE)
slide.shapes.add_picture(str(final_vf), Inches(8.12), Inches(3.10), width=Inches(4.78), height=Inches(1.38))
slide.shapes.add_picture(str(final_error), Inches(8.12), Inches(4.48), width=Inches(4.78), height=Inches(1.52))

# Exact result statement and PNP banner
add_text(slide, "Worst-case penalty unchanged: 0.0087 V  |  Mean penalty: 0.0029 V → 0.0036 V",
         3.18, 6.06, 9.72, 0.38, size=10.5, bold=True, color=NAVY, align=PP_ALIGN.CENTER)
rect(slide, 3.18, 6.49, 9.72, 0.48, NAVY)
add_text(slide, "Strong base to sync with PNP and align scenarios, test corners and performance goals",
         3.18, 6.49, 9.72, 0.48, size=12.5, bold=True, color=WHITE, align=PP_ALIGN.CENTER)

prs.save(str(OUTPUT))
print(OUTPUT)
