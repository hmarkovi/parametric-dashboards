"""Lab infographic: SICC V1 cold units vs HDMT Tester / Thermal Head station.

A "station" is one HDMT Tester ID + Thermal Head Id pairing. A unit is "cold" when the
25M00-fitted Gaussian-mixture posterior for the low-temperature mode is > 0.5 (parameters
frozen on 25M00 and applied unchanged to 25M10).

Traffic light (pre-set, evaluated on stations with >= MIN_N units in BOTH programs):
  REPLACE  cold rate above the program average in both programs AND pooled one-sided
           Cochran-Mantel-Haenszel FDR q < 0.05 (stratified by program)
  INSPECT  above average in both programs, or pooled q < 0.05
  OK       otherwise
Primary series is SA; GT and IA/AT/CCF are shown as a cross-check.

Outputs: lab_infographic_SICC_low_temp.html, lab_station_table.csv
"""
import html as H
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

import build_sicc_v1_temp_bimodality as b
import validate_on_25M10 as v

OUT = Path(__file__).resolve().parent
TESTER = "Unit_Tester_ID"
HEAD = "Thermal Head Id_CLASSHOT"
MIN_N = 30
SERIES = {"SA": "SA", "GT": "GT", "IA/AT/CCF": "IA00"}


def low_flags(d, dom, key, g):
    x = pd.to_numeric(d[dom[key]["temp"]], errors="coerce")
    ok = x.notna()
    low = pd.Series(np.nan, index=d.index)
    low[ok] = (v.posterior_low(x[ok].values, g) > 0.5).astype(float)
    return low


def cmh_greater(tables):
    """One-sided CMH test that the station's cold odds are higher, stratified by program."""
    diff = var = 0.0
    for a, b_, c, d in tables:
        n1, n2, m1, m2 = a + b_, c + d, a + c, b_ + d
        n = n1 + n2
        if n < 2 or n1 == 0 or n2 == 0:
            continue
        diff += a - n1 * m1 / n
        var += n1 * n2 * m1 * m2 / (n * n * (n - 1))
    if var <= 0:
        return np.nan
    return float(stats.norm.sf(diff / np.sqrt(var)))


def station_table(d0, d1, low0, low1):
    def agg(d, low, tag):
        t = pd.DataFrame({TESTER: d[TESTER], HEAD: d[HEAD], "low": low}).dropna()
        g = t.groupby([TESTER, HEAD])["low"].agg(["size", "sum"])
        g.columns = [f"n_{tag}", f"k_{tag}"]
        return g

    j = agg(d0, low0, "M00").join(agg(d1, low1, "M10"), how="outer").fillna(0)
    tot = {t: (j[f"n_{t}"].sum(), j[f"k_{t}"].sum()) for t in ("M00", "M10")}
    for t in ("M00", "M10"):
        n_all, k_all = tot[t]
        j[f"rate_{t}"] = np.where(j[f"n_{t}"] > 0, j[f"k_{t}"] / j[f"n_{t}"].replace(0, np.nan), np.nan)
        j[f"lift_{t}"] = j[f"rate_{t}"] / (k_all / n_all)
    j["n_pool"] = j["n_M00"] + j["n_M10"]
    j["k_pool"] = j["k_M00"] + j["k_M10"]
    j["rate_pool"] = j["k_pool"] / j["n_pool"]
    j["rated"] = (j["n_M00"] >= MIN_N) & (j["n_M10"] >= MIN_N)

    p = []
    for _, r in j.iterrows():
        tabs = []
        for t in ("M00", "M10"):
            n_all, k_all = tot[t]
            n, k = r[f"n_{t}"], r[f"k_{t}"]
            tabs.append((k, n - k, k_all - k, (n_all - n) - (k_all - k)))
        p.append(cmh_greater(tabs))
    j["cmh_p"] = p
    j["q"] = np.nan
    m = j["rated"] & j["cmh_p"].notna()
    j.loc[m, "q"] = b.bh(j.loc[m, "cmh_p"].values)

    act = []
    for _, r in j.iterrows():
        if not r["rated"]:
            act.append("TOO FEW")
            continue
        both = r["lift_M00"] > 1 and r["lift_M10"] > 1
        sig = pd.notna(r["q"]) and r["q"] < 0.05
        act.append("REPLACE" if both and sig else "INSPECT" if (both or sig) else "OK")
    j["action"] = act
    return j.reset_index(), tot


def bar(rate, avg, scale, cls):
    w = min(rate / scale * 100, 100)
    a = min(avg / scale * 100, 100)
    return (f'<div class="track"><div class="fill {cls}" style="width:{w:.1f}%"></div>'
            f'<div class="avg" style="left:{a:.1f}%"></div></div>')


def card(r, avgs, scale, cross):
    cls = {"REPLACE": "red", "INSPECT": "amber", "OK": "green", "TOO FEW": "grey"}[r["action"]]
    label = {"REPLACE": "REPLACE", "INSPECT": "INSPECT", "OK": "OK", "TOO FEW": "TOO FEW UNITS"}[r["action"]]
    lift = r["rate_pool"] / ((avgs["M00"] * r["n_M00"] + avgs["M10"] * r["n_M10"]) / r["n_pool"])
    rows = ""
    for t, name in (("M00", "25M00"), ("M10", "25M10")):
        n = int(r[f"n_{t}"])
        rate = r[f"rate_{t}"] if n else 0
        rows += (f'<div class="row"><span class="pg">{name}</span>{bar(rate, avgs[t], scale, cls)}'
                 f'<span class="val">{int(r[f"k_{t}"])}/{n} = {rate*100:.0f}%</span></div>')
    cx = " &middot; ".join(f"{k}: {v_}" for k, v_ in cross.items())
    return (f'<div class="card {cls}"><div class="badge {cls}">{label}</div>'
            f'<div class="ids"><div><small>HDMT Tester</small><b>{H.escape(str(r[TESTER]))}</b></div>'
            f'<div><small>Thermal Head</small><b>{H.escape(str(r[HEAD]))}</b></div></div>'
            f'<div class="big">{int(r["k_pool"])} of {int(r["n_pool"])} units ran cold '
            f'<span>({r["rate_pool"]*100:.0f}%, {lift:.1f}&times; average)</span></div>'
            f'{rows}<div class="cross">Cross-check &ndash; {cx}</div></div>')


CSS = """
body{font-family:Segoe UI,Arial,sans-serif;margin:0;background:#f4f5f7;color:#1d2433}
.wrap{max-width:1180px;margin:0 auto;padding:24px}
h1{margin:0 0 4px;font-size:28px} .sub{color:#555;margin-bottom:18px}
.hero{background:#fff;border-left:8px solid #c62828;border-radius:8px;padding:18px 22px;margin-bottom:18px;box-shadow:0 1px 3px #0002}
.hero .t{font-size:22px;font-weight:600;margin-bottom:6px} .hero .d{font-size:15px;color:#333;line-height:1.5}
.what{background:#fff;border-radius:8px;padding:14px 22px;margin-bottom:18px;box-shadow:0 1px 3px #0002;font-size:14px;line-height:1.5}
h2{font-size:18px;margin:22px 0 10px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:14px}
.card{background:#fff;border-radius:8px;padding:14px 16px;box-shadow:0 1px 3px #0002;border-top:6px solid #999}
.card.red{border-top-color:#c62828}.card.amber{border-top-color:#ef9a00}.card.green{border-top-color:#2e7d32}.card.grey{border-top-color:#9e9e9e}
.badge{display:inline-block;color:#fff;font-weight:700;font-size:13px;padding:3px 10px;border-radius:12px;margin-bottom:8px}
.badge.red{background:#c62828}.badge.amber{background:#ef9a00}.badge.green{background:#2e7d32}.badge.grey{background:#9e9e9e}
.ids{display:flex;gap:18px;margin-bottom:8px} .ids small{display:block;color:#777;font-size:11px} .ids b{font-size:16px}
.big{font-size:15px;font-weight:600;margin-bottom:8px} .big span{font-weight:400;color:#555;font-size:13px}
.row{display:flex;align-items:center;gap:8px;margin:3px 0;font-size:12px}
.pg{width:46px;color:#555} .val{width:96px;text-align:right}
.track{position:relative;flex:1;height:12px;background:#eceff1;border-radius:6px}
.fill{height:12px;border-radius:6px}.fill.red{background:#c62828}.fill.amber{background:#ef9a00}.fill.green{background:#2e7d32}.fill.grey{background:#9e9e9e}
.avg{position:absolute;top:-3px;width:0;height:18px;border-left:2px dashed #1d2433}
.cross{margin-top:8px;font-size:11px;color:#666}
.legend{font-size:12px;color:#555;margin:6px 0 0}
.chart .line{display:flex;align-items:center;gap:10px;margin:4px 0;font-size:13px}
.chart .nm{width:330px;text-align:right}.chart .track{height:20px;border-radius:4px}.chart .fill{height:20px;border-radius:4px}
.chart .pc{width:140px}
.foot{font-size:12px;color:#666;line-height:1.5;margin-top:26px;border-top:1px solid #ccc;padding-top:10px}
table.t{border-collapse:collapse;font-size:12px}table.t td,table.t th{border:1px solid #ccc;padding:3px 8px;text-align:right;background:#fff}
"""


def main():
    d0, dom0, _ = b.load(v.M00, v.HW, None)
    d1, dom1, _ = b.load(v.M10, v.HW, None)

    tables, flags, gmm = {}, {}, {}
    for name, key in SERIES.items():
        x0 = pd.to_numeric(d0[dom0[key]["temp"]], errors="coerce").dropna()
        g = b.gmm2(x0.values)
        gmm[name] = g
        l0, l1 = low_flags(d0, dom0, key, g), low_flags(d1, dom1, key, g)
        tables[name], tot = station_table(d0, d1, l0, l1)
        flags[name] = tot
    st = tables["SA"]
    tot = flags["SA"]

    # Validation: station counts must account for every unit with tester, head and SA temperature
    for t, d in (("M00", d0), ("M10", d1)):
        n_expected = int(d[[TESTER, HEAD, dom0["SA"]["temp"]]].dropna().shape[0])
        assert int(st[f"n_{t}"].sum()) == n_expected, (t, int(st[f"n_{t}"].sum()), n_expected)

    avgs = {t: tot[t][1] / tot[t][0] for t in tot}
    cross = {}
    for _, r in st.iterrows():
        cross[(r[TESTER], r[HEAD])] = {}
        for name in ("GT", "IA/AT/CCF"):
            o = tables[name]
            m = o[(o[TESTER] == r[TESTER]) & (o[HEAD] == r[HEAD])]
            cross[(r[TESTER], r[HEAD])][name] = m["action"].iloc[0] if len(m) else "n/a"

    out_csv = st.copy()
    for name in ("GT", "IA/AT/CCF"):
        o = tables[name].set_index([TESTER, HEAD])["action"]
        out_csv[f"action_{name}"] = [o.get((a, c), "n/a") for a, c in zip(st[TESTER], st[HEAD])]
    out_csv.to_csv(OUT / "lab_station_table.csv", index=False)

    # Headline per program: REPLACE stations vs all other units
    rep = st[st["action"] == "REPLACE"]
    lines, excess, cold_total = [], 0.0, tot["M00"][1] + tot["M10"][1]
    for t, name in (("M00", "25M00"), ("M10", "25M10")):
        n_all, k_all = tot[t]
        n_r, k_r = rep[f"n_{t}"].sum(), rep[f"k_{t}"].sum()
        if n_r:
            rest = (k_all - k_r) / (n_all - n_r)
            excess += max(k_r - n_r * rest, 0)
            lines.append(f"{name}: {k_r/n_r*100:.0f}% of units on these stations ran cold vs {rest*100:.0f}% on all other stations "
                         f"({(k_r/n_r)/rest:.1f}&times;).")
    if len(rep):
        names = ", ".join(f"{r[TESTER]} / {r[HEAD]}" for _, r in rep.iterrows())
        hero_t = f"{len(rep)} station{'s' if len(rep) > 1 else ''} run cold units much more often: {H.escape(names)}"
        hero_d = ("<br>".join(lines) + f"<br>Replacing {'them' if len(rep) > 1 else 'it'} would be expected to remove about "
                  f"{excess:.0f} of the {int(cold_total)} cold units seen across both programs ({excess/cold_total*100:.0f}%).")
    else:
        hero_t = "No single station is conclusively responsible"
        hero_d = "Cold units are spread across the stations; see the inspect list."

    g = gmm["SA"]
    n_t, n_h, n_p = st[TESTER].nunique(), st[HEAD].nunique(), len(st)
    pairing = (f"There are {n_t} testers, {n_h} thermal heads and {n_p} distinct pairings in the data. "
               + ("Each tester is always used with the same head, so the data cannot say which of the two is at fault: "
                  "treat the tester and its thermal head as one station."
                  if n_p <= max(n_t, n_h) else
                  "Testers and heads occur in several combinations; compare cards that share a tester or a head."))

    order = {"REPLACE": 0, "INSPECT": 1, "OK": 2, "TOO FEW": 3}
    st_sorted = st.assign(_o=st["action"].map(order)).sort_values(["_o", "rate_pool"], ascending=[True, False])
    scale = max(st_sorted.loc[st_sorted["rated"], ["rate_M00", "rate_M10"]].max().max() * 1.15, 0.05)

    def section(title, acts):
        sub = st_sorted[st_sorted["action"].isin(acts)]
        if sub.empty:
            return ""
        cards = "".join(card(r, avgs, scale, cross[(r[TESTER], r[HEAD])]) for _, r in sub.iterrows())
        return f"<h2>{title}</h2><div class='grid'>{cards}</div>"

    rated = st_sorted[st_sorted["rated"]]
    cscale = max(rated["rate_pool"].max() * 1.15, 0.05)
    avg_pool = (tot["M00"][1] + tot["M10"][1]) / (tot["M00"][0] + tot["M10"][0])
    chart = ""
    for _, r in rated.iterrows():
        cls = {"REPLACE": "red", "INSPECT": "amber", "OK": "green"}[r["action"]]
        chart += (f'<div class="line"><div class="nm">{H.escape(str(r[TESTER]))} / {H.escape(str(r[HEAD]))}</div>'
                  f'{bar(r["rate_pool"], avg_pool, cscale, cls)}<div class="pc">{r["rate_pool"]*100:.0f}% ({int(r["k_pool"])}/{int(r["n_pool"])})</div></div>')

    few = st_sorted[st_sorted["action"] == "TOO FEW"]
    few_txt = ""
    if len(few):
        few_txt = ("<h2>Not rated (fewer than %d units in a program)</h2><p class='legend'>%s</p>" %
                   (MIN_N, "; ".join(f"{H.escape(str(r[TESTER]))} / {H.escape(str(r[HEAD]))} ({int(r['n_pool'])} units)"
                                     for _, r in few.iterrows())))

    page = f"""<!doctype html><html><head><meta charset="utf-8"><title>SICC cold units by test station</title>
<style>{CSS}</style></head><body><div class="wrap">
<h1>Cold units by test station</h1>
<div class="sub">NVLAX CLASSHOT, SICC V1 test temperature &middot; programs 25M00 and 25M10 &middot; {int(tot['M00'][0])} + {int(tot['M10'][0])} units</div>
<div class="hero"><div class="t">{hero_t}</div><div class="d">{hero_d}</div></div>
<div class="what"><b>What is a cold unit?</b> The V1 test temperature should be about {g['mu'][1]:.0f}&nbsp;&deg;C. About
{avgs['M00']*100:.0f}% (25M00) to {avgs['M10']*100:.0f}% (25M10) of units tested around {g['mu'][0]:.0f}&nbsp;&deg;C instead
(below {g['cut']:.1f}&nbsp;&deg;C). <b>Station</b> = HDMT Tester ID + Thermal Head ID. {pairing}
<div class="legend">Bars show the share of cold units; the dashed line is the program average.</div></div>
{section("Replace", ["REPLACE"])}
{section("Inspect", ["INSPECT"])}
<h2>All rated stations, pooled (dashed line = overall average {avg_pool*100:.0f}%)</h2><div class="chart">{chart}</div>
{section("OK", ["OK"])}
{few_txt}
<div class="foot"><b>How the rating works.</b> A unit is cold when it falls in the low-temperature mode of a two-component
Gaussian mixture fitted on 25M00 only and applied unchanged to 25M10. Stations need at least {MIN_N} units in each program to be rated.
REPLACE = above the program average in both programs and statistically significant when both programs are combined
(one-sided Cochran-Mantel-Haenszel test stratified by program, Benjamini-Hochberg q &lt; 0.05). INSPECT = above average in both programs
or significant, but not both. The effect is moderate and the HDMT Actuation Pan is not available in this data, so replace one station at
a time and re-measure the cold rate. Cross-check lines repeat the rating using the GT and IA/AT/CCF temperature series.</div>
</div></body></html>"""
    out = OUT / "lab_infographic_SICC_low_temp.html"
    out.write_text(page, encoding="utf-8")

    pd.set_option("display.width", 250)
    cols = [TESTER, HEAD, "n_M00", "k_M00", "n_M10", "k_M10", "rate_pool", "lift_M00", "lift_M10", "cmh_p", "q", "action"]
    print(st_sorted[cols].round(4).to_string(index=False))
    print("avg cold rate:", {k: round(v_, 4) for k, v_ in avgs.items()})
    print(out)


if __name__ == "__main__":
    main()
