import json
p = r"C:\Users\hmarkovi\Downloads\parametric-dashboards\local_review\full_scratch\Vmin_ByClassTP_ALL_20261220_parametric_tabs\Vmin_ByClassTP_ALL_20261220_parametric_tabs.html"
t = open(p, encoding="utf-8").read()
j = t.find('"programs":')
progs, _ = json.JSONDecoder().raw_decode(t[j + len('"programs":'):].lstrip())
print(len(progs))
for i, x in enumerate(progs[:40]):
    print(i, x["name"], x["units"], x["tag"])
