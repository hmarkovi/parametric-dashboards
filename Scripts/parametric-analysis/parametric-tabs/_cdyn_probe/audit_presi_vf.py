"""Audit of the Pre-Si 'VF Curve data' sheet: every block, its clock, token, row span and frequency span."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import build_parametric_tabs as b  # noqa: E402

WB = Path(r"R:\Products\NVL\NVL-AX\PreSi models\Copy of NVL_AX_PARAMETRIC_DATA_26WW46.xlsx")
blocks = []
cur = None
for n, cells in enumerate(b.read_xlsx_rows(WB, b.PRESI_WB_VF_SHEET), 1):
    a, bb = cells.get("A", "").strip(), cells.get("B", "").strip()
    m = re.match(r"Clkd Name\s+(\S+)", a, re.IGNORECASE)
    if m:
        cur = {"clk": m[1], "row": n, "title": a, "pts": [], "hdr": None, "other": []}
        blocks.append(cur)
        continue
    if cur is None:
        continue
    if a.lower() == "vsense":
        cur["hdr"] = (n, dict(cells))
        cur["collect"] = True
        continue
    if cur.get("collect"):
        if not a and not bb:
            continue
        try:
            cur["pts"].append((float(bb), float(a), n))
        except ValueError:
            cur["collect"] = False
            cur["other"].append((n, dict(cells)))
    else:
        cur["other"].append((n, dict(cells)))

print("blocks:", len(blocks))
for blk in blocks:
    pts = blk["pts"]
    tok = b.PRESI_CLK_TO_TOKEN.get(blk["clk"].lower())
    fr = [p[0] for p in pts]
    print(f"row {blk['row']:>4} clk={blk['clk']:<10} token={tok!s:<6} npts={len(pts):>3} "
          f"f=[{min(fr) if fr else None}..{max(fr) if fr else None}] rows {pts[0][2] if pts else None}-{pts[-1][2] if pts else None} "
          f"title={blk['title'][:70]!r}")
    if blk["hdr"]:
        print("     header:", blk["hdr"][1])
    print("     freqs:", [round(p[0], 3) for p in pts][:60])
    print("     V    :", [round(p[1], 4) for p in pts][:60])
    for o in blk["other"][:4]:
        print("     other:", o)
print()
print("current reader tokens:", {k: len(v) for k, v in b.read_presi_vf_blocks(WB).items()})
