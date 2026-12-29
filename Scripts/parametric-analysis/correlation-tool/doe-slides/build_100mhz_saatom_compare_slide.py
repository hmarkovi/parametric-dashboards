from pathlib import Path
from pptx import Presentation
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.dml.color import RGBColor
from pptx.util import Inches, Pt

BASE = Path(r"R:\Products\NVL\NVL-AX\Analysis\100MHZ DOE")
TEMPLATE = BASE / "NVL_100MHz_DOE_vs_POR_25K00__Review1.pptx"
OUTPUT = BASE / "NVL_100MHz_DOE_vs_POR_25K00__Review1_SA-ATOM_FM_compare.pptx"

NAVY = RGBColor(24, 54, 93)
BLUE = RGBColor(57, 125, 180)
ORANGE = RGBColor(230, 126, 34)
LIGHT_GREY = RGBColor(245, 247, 249)
LIGHT_BLUE = RGBColor(235, 244, 250)
WHITE = RGBColor(255, 255, 255)
DARK = RGBColor(31, 36, 46)
MID_GREY = RGBColor(105, 115, 125)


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


prs = Presentation(str(TEMPLATE))
slide = prs.slides.add_slide(prs.slide_layouts[6])
slide.background.fill.solid()
slide.background.fill.fore_color.rgb = WHITE

add_text(slide, "VF Curve Testing-Point Optimizer — SA-ATOM Current vs Suggested FM",
         0.417, 0.242, 12.0, 0.50, size=24, bold=True, color=NAVY)
add_text(slide,
         "Pick the fewest VF test points that still bound interpolation error — foil 18 changes the SA-ATOM flow matrix and the tool quantifies the cost of the current versus suggested set.",
         0.319, 1.424, 12.0, 0.575, size=13, color=MID_GREY)

# Foil 18 exact lists
add_text(slide,
         "CURRENT FM — 1.3, 2.4, 3.0, 3.6, 3.8 GHz",
         0.319, 2.023, 6.173, 0.230, size=11.5, bold=True, color=BLUE)
add_text(slide,
         "SUGGESTED FM — 1.2, 2.1, 2.9, 3.8, 4.0 GHz",
         6.568, 2.023, 6.173, 0.230, size=11.5, bold=True, color=ORANGE)

# HTML Select Points cards
slide.shapes.add_picture(str(BASE / "SA_ATOM_current_FM_select_points.png"),
                         Inches(0.319), Inches(2.306), width=Inches(6.173), height=Inches(1.479))
slide.shapes.add_picture(str(BASE / "SA_ATOM_suggested_FM_select_points.png"),
                         Inches(6.568), Inches(2.306), width=Inches(6.173), height=Inches(1.479))

add_text(slide, "Current flow matrix", 0.319, 3.915, 6.173, 0.230,
         size=12, bold=True, color=BLUE)
add_text(slide, "Suggested flow matrix", 6.568, 3.915, 6.173, 0.230,
         size=12, bold=True, color=ORANGE)

# VF curve and interpolation-error screenshots
slide.shapes.add_picture(str(BASE / "SA_ATOM_current_FM_vf_curve_top.png"),
                         Inches(0.319), Inches(4.348), width=Inches(6.173), height=Inches(1.02))
slide.shapes.add_picture(str(BASE / "SA_ATOM_suggested_FM_vf_curve_top.png"),
                         Inches(6.568), Inches(4.348), width=Inches(6.173), height=Inches(1.02))
slide.shapes.add_picture(str(BASE / "SA_ATOM_current_FM_interpolation_error_bottom.png"),
                         Inches(0.319), Inches(5.368), width=Inches(6.173), height=Inches(1.20))
slide.shapes.add_picture(str(BASE / "SA_ATOM_suggested_FM_interpolation_error_bottom.png"),
                         Inches(6.568), Inches(5.368), width=Inches(6.173), height=Inches(1.20))

add_text(slide,
         "SA-ATOM interpolation improvement: General Mean 0.0097 V → 0.0041 V (−57.7%)  |  General Max 0.0358 V → 0.0248 V (−30.7%)",
         0.319, 6.696, 12.422, 0.328,
         size=10.7, bold=True, color=NAVY, align=PP_ALIGN.CENTER)

prs.save(str(OUTPUT))
print(OUTPUT)
