import json
p = r"C:\Users\hmarkovi\Downloads\parametric-dashboards\local_review\full_scratch\Vmin_ByClassTP_ALL_20261220_parametric_tabs\Vmin_ByClassTP_ALL_20261220_parametric_tabs.html"
t = open(p, encoding="utf-8").read()
j = t.find('"tpchar":')
tc, _ = json.JSONDecoder().raw_decode(t[j + len('"tpchar":'):])
for r in tc["rows"]:
    if r["tp_key_s"].startswith("NVLAX"):
        print(r["tp_key_s"], r.get("release_date"), r.get("milestone"))
