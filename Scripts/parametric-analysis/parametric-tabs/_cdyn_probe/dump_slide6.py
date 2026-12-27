"""Export slide 6 of the PTL parametric rollup deck to PNG and dump its table structure."""
import json
import shutil
import tempfile
from pathlib import Path

from pptx import Presentation
from pptx.util import Emu

SRC = Path(r"R:\Products\NVL\NVL-AX\Parametric tools automation\Parametric dashboard\2024_50_PTL_parametric_rollup.pptx")
OUT = Path(__file__).parent
tmp = Path(tempfile.mkdtemp()) / SRC.name
shutil.copy2(SRC, tmp)

prs = Presentation(str(tmp))
print("slides:", len(prs.slides), "size", prs.slide_width, prs.slide_height)
for idx in (6,):
    s = prs.slides[idx - 1]
    print("--- slide", idx, "layout", s.slide_layout.name)
    for sh in s.shapes:
        print(" shape", sh.shape_type, sh.name, Emu(sh.left).inches if sh.left is not None else None,
              Emu(sh.top).inches if sh.top is not None else None, Emu(sh.width).inches, Emu(sh.height).inches)
        if sh.has_text_frame and sh.text_frame.text.strip():
            print("   text:", sh.text_frame.text[:200].replace("\n", " | "))
        if getattr(sh, "has_table", False) and sh.has_table:
            t = sh.table
            print("   table", len(t.rows), "x", len(t.columns))
            print("   col widths (in):", [round(Emu(c.width).inches, 2) for c in t.columns])
            print("   row heights (in):", [round(Emu(r.height).inches, 2) for r in t.rows][:12])
            for r in range(len(t.rows)):
                print("   ", r, [t.cell(r, c).text.replace("\n", " / ")[:22] for c in range(len(t.columns))])

try:
    import win32com.client as win32
    app = win32.Dispatch("PowerPoint.Application")
    pres = app.Presentations.Open(str(tmp), WithWindow=False)
    png = OUT / "slide6_original.png"
    pres.Slides(6).Export(str(png), "PNG", 1600, 900)
    pres.Close()
    print("exported", png)
except Exception as exc:  # noqa: BLE001
    print("PNG export failed:", exc)
