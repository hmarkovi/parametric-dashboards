import json, sys, csv
from pathlib import Path
html = Path(sys.argv[1]).read_text(encoding="utf-8")
i = html.index("const D0 = ") + len("const D0 = ")
d = json.JSONDecoder().raw_decode(html[i:])[0]
for it in d["issues"]["ss"]:
    if it.get("d") in ("SA-Atom", "NPU") and it.get("ms") == "system_at_ref":
        print("SS", it["d"], it["k"], it["v"], it.get("r2"), it["n"], it.get("pr"))
for r in d["issues"]["vs"]:
    if r["d"] in ("SAN", "GT") and r["p"] == 0:
        print("VS", r["d"], r["f"], r["v"], r["med"], r["m"], r["n"], r.get("pr"))
old = list(csv.DictReader(open(sys.argv[2], encoding="utf-8-sig")))
for r in old:
    if r["domain"] in ("SAN", "GT", "SA-Atom", "NPU"):
        print("OLD", r["section"], r["domain"], r["desc"], r["post"], r["post_method"])
