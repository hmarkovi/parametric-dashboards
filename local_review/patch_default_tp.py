p = r"C:\Users\hmarkovi\Downloads\parametric-dashboards\local_review\full_scratch\Vmin_ByClassTP_ALL_20261220_parametric_tabs\Vmin_ByClassTP_ALL_20261220_parametric_tabs.html"
old = "return ((t && t.release_date) || '') + '|'"
new = "return ((t && t.release_date) || '0000-00-00') + '|'"
t = open(p, encoding="utf-8").read()
print("occurrences", t.count(old))
assert t.count(old) == 1
open(p, "w", encoding="utf-8", newline="").write(t.replace(old, new))
print("patched")
