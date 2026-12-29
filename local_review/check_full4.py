import json
p = r"C:\Users\hmarkovi\Downloads\parametric-dashboards\local_review\full_scratch\Vmin_ByClassTP_ALL_20261220_parametric_tabs\Vmin_ByClassTP_ALL_20261220_parametric_tabs.html"
t = open(p, encoding="utf-8").read()
j = t.find('"programs":')
progs, _ = json.JSONDecoder().raw_decode(t[j + len('"programs":'):])
print(len(progs), list(progs[0].keys()))
for i, q in enumerate(progs):
    if not q.get("cross"):
        print(i, {k: q[k] for k in q if k not in ("tpchar",)})
j = t.find('"tpchar":')
tc, _ = json.JSONDecoder().raw_decode(t[j + len('"tpchar":'):])
print(tc.keys() if isinstance(tc, dict) else type(tc))
for r in tc["rows"][:40]:
    print({k: r.get(k) for k in ("tp_key_s", "milestone", "release_date", "stepping")})
