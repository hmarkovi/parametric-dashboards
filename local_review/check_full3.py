import json
p = r"C:\Users\hmarkovi\Downloads\parametric-dashboards\local_review\full_scratch\Vmin_ByClassTP_ALL_20261220_parametric_tabs\Vmin_ByClassTP_ALL_20261220_parametric_tabs.html"
t = open(p, encoding="utf-8").read()
j = t.find('"tracking":')
trk, _ = json.JSONDecoder().raw_decode(t[j + len('"tracking":'):])
for pi in (99, 90):
    print(pi, [(r["d"], r["c"], r["f"], r["post"], r["gb"], r["n"]) for r in trk["rows"] if r["p"] == pi and r["d"] == "GT"])
    print(pi, "cdyn", [(r["d"], r["post"], r["n"]) for r in trk["rows"] if r["p"] == pi and r["s"] == "CDYN"])
