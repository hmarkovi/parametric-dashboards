import json, re, collections, sys
p = r"C:\Users\hmarkovi\Downloads\parametric-dashboards\local_review\full_scratch\Vmin_ByClassTP_ALL_20261220_parametric_tabs\Vmin_ByClassTP_ALL_20261220_parametric_tabs.html"
t = open(p, encoding="utf-8").read()
j = t.find('"tracking":')
dec = json.JSONDecoder()
trk, end = dec.raw_decode(t[j + len('"tracking":'):])
rows = trk["rows"]
print("keys", [k for k in trk if k != "rows"], "rows", len(rows))
progs = collections.Counter(r["p"] for r in rows)
print("programs with rows", len(progs))
print("series", collections.Counter(r["s"] for r in rows))
print("domains", sorted({r["d"] for r in rows}))
print("cdyn domains", sorted({r["d"] for r in rows if r["s"] == "CDYN"}))
print("gb rows", sum(1 for r in rows if r.get("gb") is not None), "programs with gb", len({r["p"] for r in rows if r.get("gb") is not None}))
# program names
m = re.search(r'"programs":\s*\[', t)
k = t.find('"programs":')
progs_json, _ = dec.raw_decode(t[k + len('"programs":'):].lstrip())
names = {i: (pp["name"], pp.get("cross")) for i, pp in enumerate(progs_json)}
cross_rows = collections.Counter(names[r["p"]][0] for r in rows if names.get(r["p"], (0, 0))[1])
print("cross programs with rows:", dict(cross_rows))
for nm in list(cross_rows)[:3]:
    sub = [r for r in rows if names[r["p"]][0] == nm]
    print(nm, "n rows", len(sub), "pre None", sum(1 for r in sub if r["pre"] is None), "gb", sum(1 for r in sub if r.get("gb") is not None),
          "cdyn", sum(1 for r in sub if r["s"] == "CDYN"))
# 2 s.f. is client-side; check UPM targets
for key in ("U1PU2", "U1PU4", "U1PU5"):
    mm = re.search(r'"%s":\s*\{[^}]{0,200}' % key, t)
    print(key, mm.group(0)[:120] if mm else None)
# old payload keys
for key in ('"vmin"', '"sicc"', '"dts"', '"issues"', '"programs"'):
    print(key, t.count(key) > 0)
