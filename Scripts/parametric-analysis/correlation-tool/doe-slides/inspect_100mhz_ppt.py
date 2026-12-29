from pathlib import Path
from pptx import Presentation

p = Path(r"R:\Products\NVL\NVL-AX\Analysis\100MHZ DOE\NVL_100MHz_DOE_vs_POR_25K00__Review1.pptx")
prs = Presentation(str(p))
print("FILE", p)
print("SLIDES", len(prs.slides))
print("SIZE", prs.slide_width / 914400, prs.slide_height / 914400)
for si in [3, 18]:
    slide = prs.slides[si - 1]
    print(f"\n=== SLIDE {si} ===")
    for i, sh in enumerate(slide.shapes):
        txt = getattr(sh, "text", "").replace("\n", " | ")[:1000]
        print(i, sh.shape_type, f"{sh.left/914400:.3f},{sh.top/914400:.3f},{sh.width/914400:.3f},{sh.height/914400:.3f}", repr(txt))
        if getattr(sh, "has_table", False):
            table = sh.table
            print("TABLE", len(table.rows), len(table.columns))
            for r in range(len(table.rows)):
                print(r, [table.cell(r, c).text for c in range(len(table.columns))])
