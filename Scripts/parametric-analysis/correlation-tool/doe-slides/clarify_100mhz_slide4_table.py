from pathlib import Path
from pptx import Presentation

BASE = Path(r"R:\Products\NVL\NVL-AX\Analysis\100MHZ DOE")
PPT = BASE / "NVL_100MHz_DOE_vs_POR_25K00__Review1_SA-ATOM_FM_compare.pptx"
OUTPUT = BASE / "NVL_100MHz_DOE_vs_POR_25K00__Review1_SA-ATOM_FM_compare_clarified.pptx"

prs = Presentation(str(PPT))
slide = prs.slides[3]

# Slide title and subtitle
slide.shapes[0].text = "Flow Matrix Changes — Interpolation-Error Improvement"
slide.shapes[1].text = (
    "Current = existing POR flow-matrix points. Suggested = proposed DOE points. "
    "Interpolation error = absolute difference between measured Vmin and the Vmin linearly interpolated "
    "from test points. Mean = average across sweep frequencies; Worst-case = largest individual error. "
    "Positive reduction is better."
)

# Reformat the subtitle text in-place
for shape in (slide.shapes[0], slide.shapes[1]):
    tf = shape.text_frame
    tf.word_wrap = True
    for para in tf.paragraphs:
        para.font.name = "Aptos"

# Find the table
table_shape = next(sh for sh in slide.shapes if getattr(sh, "has_table", False))
table = table_shape.table

headers = [
    "Domain group",
    "Domain",
    "Frequency corners\nold → suggested (GHz)",
    "Mean absolute error\ncurrent (mV)",
    "Mean absolute error\nsuggested (mV)",
    "Mean error reduction\n(mV; positive is better)",
    "Worst-case absolute error\ncurrent (mV)",
    "Worst-case absolute error\nsuggested (mV)",
    "Worst-case error reduction\n(mV; positive is better)",
    "Measurement caveat",
]
for c, text in enumerate(headers):
    table.cell(0, c).text = text

# Add clearer, direct caveat language
for r in range(1, len(table.rows)):
    domain = table.cell(r, 1).text.strip()
    if domain == "SA_ATOM":
        table.cell(r, 9).text = "F5 suggested 4.0 GHz is above the DOE sweep maximum (3.8 GHz) → extrapolation used"
    elif domain == "GT_SCN_100MHz_DOE":
        table.cell(r, 9).text = "F3 removed; no change to worst-case error"

# Replace the slide-level result callout
footer = slide.shapes[-1]
footer.text = (
    "Across 9 domains with changed flow-matrix points: mean interpolation error improves by an average of 4.2 mV; "
    "worst-case error improves by an average of 8.1 mV. 7 of 9 domains improve on both metrics. "
    "CDIE_Core worsens both metrics; CDIE_Atom lowers mean error but worsens worst-case error."
)

prs.save(str(OUTPUT))
print(OUTPUT)
