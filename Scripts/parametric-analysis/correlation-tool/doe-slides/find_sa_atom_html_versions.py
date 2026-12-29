from pathlib import Path
import re
import html
import json

base = Path(r"R:\Products\NVL\NVL-AX\Analysis\100MHZ DOE")
for p in base.glob("*optimizer*.html"):
    s = p.read_text(encoding="utf-8", errors="replace")
    m = re.search(r'<script id="vf-data" type="application/json">(.*?)</script>', s, re.S)
    if not m:
        continue
    d = json.loads(html.unescape(m.group(1)))
    sa = next((x for x in d["domains"] if x["name"] == "SA_ATOM"), None)
    print(p.name, "SA_ATOM" if sa else "-", sa["frequencies"][-8:] if sa else "")
