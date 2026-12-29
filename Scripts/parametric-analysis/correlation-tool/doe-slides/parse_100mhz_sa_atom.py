import html
import json
import re

p = r"R:\Products\NVL\NVL-AX\Analysis\100MHZ DOE\NVL_100MHz_DOE_all_domains_vf_curve_optimizer.html"
text = open(p, "r", encoding="utf-8").read()
m = re.search(r'<script id="vf-data" type="application/json">(.*?)</script>', text, re.S)
if not m:
    raise RuntimeError("vf-data not found")
data = json.loads(html.unescape(m.group(1)))
print("domains", [d["name"] for d in data["domains"]])
sa = next(d for d in data["domains"] if d["name"] == "SA_ATOM")
print("SA_ATOM frequencies", sa["frequencies"])
print("SA_ATOM units", len(sa["units"]))
