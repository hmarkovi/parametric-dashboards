import json
p = r"C:\Users\hmarkovi\Downloads\parametric-dashboards\local_review\full_scratch\Vmin_ByClassTP_ALL_20261220_parametric_tabs\Vmin_ByClassTP_ALL_20261220_parametric_tabs.html"
t = open(p, encoding="utf-8").read()
dec = json.JSONDecoder()
j = t.find('"tracking":')
trk, _ = dec.raw_decode(t[j + len('"tracking":'):])
k = t.find('"programs":')
progs, _ = dec.raw_decode(t[k + len('"programs":'):].lstrip())
names = {i: pp["name"] for i, pp in enumerate(progs)}
print("gbPrograms", trk.get("gbPrograms"), "gbSidecars", trk.get("gbSidecars"))
gb = {}
for r in trk["rows"]:
    if r.get("gb") is not None:
        gb.setdefault(r["p"], []).append((r["d"], r["c"], r["gb"]))
for pi, v in gb.items():
    print(pi, names[pi], v[:6])
nvls = [i for i, n in names.items() if n.startswith("NVLS")]
print("NVLS idx", [(i, names[i]) for i in nvls][:4])
sub = [r for r in trk["rows"] if r["p"] == nvls[-1]]
print(sub[:3])
latest = max(i for i in names if not progs[i].get("cross"))
print("latest NVLAX", latest, names[latest])
