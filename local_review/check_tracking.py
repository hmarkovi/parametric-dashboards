import csv, json, sys, re
from pathlib import Path
html = Path(sys.argv[1]).read_text(encoding="utf-8")
i = html.index("const D0 = ") + len("const D0 = ")
d = json.JSONDecoder().raw_decode(html[i:])[0]
t = d["tracking"]
print({k: v for k, v in t.items() if k != "rows"})
rows = t["rows"]
print(len(rows), "rows", {p: sum(1 for r in rows if r["p"] == p) for p in sorted({r["p"] for r in rows})})
p0 = 0
print([ (i, p["name"], p["units"]) for i, p in enumerate(d["programs"])][:5])
ref = Path(sys.argv[2]) if len(sys.argv) > 2 else None
if ref:
    old = list(csv.DictReader(ref.open(encoding="utf-8-sig")))
    pi = next(i for i, p in enumerate(d["programs"]) if p["name"] == "NVLAX62A0H25M10S649")
    new = [r for r in rows if r["p"] == pi]
    def key(sec, dom, corner): return (sec, dom, corner)
    oldmap = {}
    for r in old:
        m = re.search(r"(LFM|HFM|TFM)", r["desc"])
        oldmap[(r["section"], r["domain"], m.group(1) if m else "")] = r
    worst = []
    for r in new:
        o = oldmap.get((r["s"], r["d"], r.get("c", "")))
        if not o:
            print("NOT IN OLD", r["s"], r["d"], r.get("c")); continue
        def f(x):
            try: return float(x)
            except: return None
        for nk, ok in (("pre", "pre"), ("post", "post"), ("gb", "gb")):
            a, b = r.get(nk), f(o[ok])
            if (a is None) != (b is None) or (a is not None and abs(a - b) > 1e-3 * max(1, abs(b))):
                worst.append((r["s"], r["d"], r.get("c"), nk, a, b))
    print("diffs", len(worst))
    for w in worst[:60]: print(w)
