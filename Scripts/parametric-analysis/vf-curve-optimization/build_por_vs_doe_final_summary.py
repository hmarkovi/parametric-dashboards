"""Summary check: every domain of the final 100 MHz DOE (HUB/SA, SA-Atom, GT, CDIE Core/CCF/Atom) vs the POR 25H Class TP.

POR = vmin_fits.csv of build_parametric_tabs.py, Selection containing the token (default 25H00), Vmin at the UPM target
      per corner frequency (median over the POR cores / duplicate rows of a corner).
DOE = NVL_100MHz_DOE_Final_Version.csv written by build_final_doe_csv.py (median over units / core samples).

Per POR corner the DOE median is taken at that frequency (exact, else linear interpolation, else missing).
Delta = DOE - POR in mV.  Writes a per-domain summary plus the per-corner detail (HTML + CSV).  Stdlib only.
"""
from __future__ import annotations

import argparse
import csv
import html
import statistics
from collections import defaultdict
from pathlib import Path

from build_por_vs_doe_table import FITS_ROOT, FLOOR_SHARE, MATCH_MV, doe_at, latest_fits, role

HERE = Path(__file__).resolve().parent
DEFAULT_DOE = HERE / "data" / "NVL_100MHz_DOE_Final_Version.csv"
DEFAULT_OUT = Path(r"R:\Products\NVL\NVL-AX\Analysis\100MHZ DOE")

# DOE domain -> (group, PU, POR domain)
MAP = {
    "SACD_CDCLK": ("HUB / SA", "U1PU2", "SACD"),
    "SAC_CCLK": ("HUB / SA", "U1PU2", "SAC"),
    "SAPS_PSCLK": ("HUB / SA", "U1PU2", "SAPS"),
    "SAM_MEDIA": ("HUB / SA", "U1PU2", "SAME"),
    "DPU": ("HUB / SA", "U1PU2", "SADPU"),
    "SAQ_QCLK": ("HUB / SA", "U1PU2", "SAQ"),
    "SAN_NCLK_SCN": ("HUB / SA", "U1PU2", "SAN"),
    "SAN_NCLK_ARR": ("HUB / SA", "U1PU2", "SAN"),
    "SA_ATOM": ("HUB / SA", "U1PU2", "SA-Atom"),
    "GT_SCN_100MHz_DOE": ("GT", "U1PU4", "GT"),
    "CDIE_Core": ("CDIE", "U1PU5", "CR"),
    "CDIE_CCF": ("CDIE", "U1PU5", "Ring"),
    "CDIE_Atom": ("CDIE", "U1PU5", "Atom"),
}
NO_DOE_POR = ["SAIOC", "SAVPU"]


def read_por(path: Path, token: str):
    rows = list(csv.DictReader(open(path, newline="")))
    progs = sorted({r["Selection"] for r in rows if token in r["Selection"]})
    if not progs:
        raise SystemExit(f"no Selection containing {token!r} in {path}")
    prog = progs[0]
    acc = defaultdict(lambda: defaultdict(list))  # (pu, domain) -> freq -> [vmin]
    target = {}
    for r in rows:
        if r["Selection"] != prog:
            continue
        acc[(r["PU"], r["Domain"])][round(float(r["FreqGHz"]), 4)].append(float(r["VminAtTarget"]))
        target[(r["PU"], r["Domain"])] = r["Target"]
    por = {k: [(f, statistics.median(v), len(v)) for f, v in sorted(d.items())] for k, d in acc.items()}
    return por, prog, target


def read_doe(path: Path):
    d = defaultdict(lambda: defaultdict(list))
    for r in csv.DictReader(open(path, newline="", encoding="utf-8-sig")):
        if r["Test_Name"] in MAP:
            d[r["Test_Name"]][round(float(r["Frequency_GHz"]), 4)].append((float(r["Vmin_V"]), r["At_Sweep_Floor"] == "True"))
    return d


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--doe-csv", default=str(DEFAULT_DOE))
    ap.add_argument("--fits-csv", default=None)
    ap.add_argument("--por-token", default="25H00")
    ap.add_argument("-o", "--out-dir", default=str(DEFAULT_OUT))
    a = ap.parse_args()

    fits = Path(a.fits_csv) if a.fits_csv else latest_fits(FITS_ROOT)
    por, prog, target = read_por(fits, a.por_token)
    doe = read_doe(Path(a.doe_csv))

    rows = []
    for dname, (grp, pu, pdom) in MAP.items():
        if dname not in doe:
            continue
        pts = por.get((pu, pdom), [])
        for i, (f, pv, n) in enumerate(pts):
            row = {"Group": grp, "DOE_Domain": dname, "POR_Domain": f"{pu}/{pdom}", "Corner": f"F{i + 1}",
                   "Role": role(i, len(pts)), "POR_Freq_GHz": f, "POR_Vmin_V": round(pv, 4), "DOE_Vmin_V": "",
                   "Delta_mV": "", "DOE_Units": "", "DOE_Basis": "", "Status": "Missing",
                   "Note": f"DOE max {max(doe[dname]):g} GHz" if f > max(doe[dname]) else "no DOE point"}
            res = doe_at(doe[dname], f)
            if res:
                v, cnt, fs, how = res
                delta = (v - pv) * 1000.0
                row.update(DOE_Vmin_V=round(v, 4), Delta_mV=round(delta, 1), DOE_Units=cnt, DOE_Basis=how, Note="",
                           Status="Match" if abs(delta) < MATCH_MV else ("Lower" if delta < 0 else "Higher"))
                if fs >= FLOOR_SHARE:
                    row["Note"] = f"DOE at sweep floor on {fs:.0%} of units"
            rows.append(row)

    summ = []
    for dname in MAP:
        rs = [r for r in rows if r["DOE_Domain"] == dname]
        if not rs:
            continue
        have = [r for r in rs if r["Delta_mV"] != ""]
        d = [r["Delta_mV"] for r in have]
        worst = max(have, key=lambda r: abs(r["Delta_mV"])) if have else None
        summ.append({
            "Group": MAP[dname][0], "DOE_Domain": dname, "POR_Domain": rs[0]["POR_Domain"], "Corners": len(rs),
            "Match": sum(r["Status"] == "Match" for r in rs), "Lower": sum(r["Status"] == "Lower" for r in rs),
            "Higher": sum(r["Status"] == "Higher" for r in rs), "Missing": sum(r["Status"] == "Missing" for r in rs),
            "Mean_Delta_mV": round(statistics.mean(d), 1) if d else "", "Max_Abs_Delta_mV": round(max(abs(x) for x in d), 1) if d else "",
            "Worst_Corner": f"{worst['Corner']} @ {worst['POR_Freq_GHz']:g} GHz ({worst['Delta_mV']:+.1f})" if worst else "",
        })

    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"NVL_100MHz_DOE_Final_vs_POR_{a.por_token}_summary"
    with open(out / f"{stem}.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    cls_of = {"Lower": "lo", "Higher": "hi", "Match": "ok", "Missing": "ms"}
    srows = []
    for s in summ:
        dc = ""
        if s["Mean_Delta_mV"] != "":
            dc = "ok" if abs(s["Mean_Delta_mV"]) < MATCH_MV else ("lo" if s["Mean_Delta_mV"] < 0 else "hi")
        md = "" if s["Mean_Delta_mV"] == "" else f"{s['Mean_Delta_mV']:+.1f}"
        mx = "" if s["Max_Abs_Delta_mV"] == "" else f"{s['Max_Abs_Delta_mV']:.1f}"
        srows.append(
            f"<tr><td>{s['Group']}</td><td>{html.escape(s['DOE_Domain'])}</td><td>{html.escape(s['POR_Domain'])}</td>"
            f"<td class='n'>{s['Corners']}</td><td class='n ok'>{s['Match']}</td><td class='n lo'>{s['Lower']}</td>"
            f"<td class='n hi'>{s['Higher']}</td><td class='n ms'>{s['Missing']}</td><td class='n {dc}'>{md}</td>"
            f"<td class='n'>{mx}</td><td>{html.escape(s['Worst_Corner'])}</td></tr>")
    drows, prev = [], None
    for r in rows:
        first = r["DOE_Domain"] != prev
        prev = r["DOE_Domain"]
        cls = cls_of[r["Status"]]
        delta = "" if r["Delta_mV"] == "" else f"{r['Delta_mV']:+.1f}"
        dv = "" if r["DOE_Vmin_V"] == "" else f"{r['DOE_Vmin_V']:.4f}"
        drows.append(
            f"<tr class='{'top' if first else ''}'><td>{html.escape(r['DOE_Domain']) if first else ''}</td>"
            f"<td>{html.escape(r['POR_Domain']) if first else ''}</td>"
            f"<td>{r['Corner']}{' (' + r['Role'] + ')' if r['Role'] else ''}</td><td class='n'>{r['POR_Freq_GHz']:g}</td>"
            f"<td class='n'>{r['POR_Vmin_V']:.4f}</td><td class='n'>{dv}</td><td class='n {cls}'>{delta}</td>"
            f"<td class='{cls}'>{r['Status']}</td><td class='n'>{r['DOE_Units']}</td><td>{html.escape(r['DOE_Basis'])}</td>"
            f"<td>{html.escape(r['Note'])}</td></tr>")
    tgt = sorted({f"{k[1]}: {v}" for k, v in target.items() if k in {(m[1], m[2]) for m in MAP.values()}})
    page = f"""<!doctype html><html><head><meta charset="utf-8"><title>100 MHz DOE Final Version vs POR {a.por_token}</title>
<style>
body{{font:13px Segoe UI,Arial,sans-serif;margin:18px;color:#222}}
h2{{margin:0 0 4px}} h3{{margin:18px 0 6px}} .sub{{color:#555;margin-bottom:10px;max-width:1100px;line-height:1.45}}
table{{border-collapse:collapse}} th,td{{border:1px solid #ccc;padding:3px 8px}}
th{{background:#eef1f5;position:sticky;top:0}} td.n{{text-align:right;font-variant-numeric:tabular-nums}}
tr.top td{{border-top:2px solid #666}}
.lo{{background:#d9f2d9}} .hi{{background:#f7d4d4}} .ok{{background:#f3f3f3}} .ms{{background:#e0e0e0;color:#666;font-style:italic}}
.note{{margin-top:10px;color:#444;max-width:1100px;line-height:1.45}}
</style></head><body>
<h2>100 MHz DOE (Final Version) vs POR {a.por_token}</h2>
<div class="sub">POR: {html.escape(prog)} (Class TP), Vmin at UPM target ({html.escape('; '.join(tgt))}), source {html.escape(str(fits))}<br>
DOE: median Vmin over units (per-core samples for CDIE) at the POR frequency, source {html.escape(Path(a.doe_csv).name)}.
Delta = DOE - POR (mV): negative = DOE lower.</div>
<h3>Summary per domain</h3>
<table><tr><th>Group</th><th>DOE domain</th><th>POR domain</th><th>POR corners</th><th>Match</th><th>Lower</th><th>Higher</th><th>Missing</th>
<th>Mean delta (mV)</th><th>Max |delta| (mV)</th><th>Worst corner (delta mV)</th></tr>{''.join(srows)}</table>
<h3>Detail per POR corner</h3>
<table><tr><th>DOE domain</th><th>POR PU/domain</th><th>POR corner</th><th>POR GHz</th><th>POR Vmin (V)</th><th>DOE Vmin (V)</th>
<th>Delta (mV)</th><th>Status</th><th>DOE units</th><th>DOE basis</th><th>Note</th></tr>{''.join(drows)}</table>
<div class="note">Corner roles: F1 = LFM, highest corner = TFM, the corner below it = HFM (two-corner domains: F1 = LFM, F2 = HFM); others are intermediate.
Status: Match when |delta| &lt; {MATCH_MV:g} mV; Missing when the DOE has no point at or around the POR frequency.
POR values per corner are the median over the POR core / duplicate rows. Mapping: CDIE_Core = CR, CDIE_CCF = Ring, CDIE_Atom = Atom (PU U1PU5); GT = U1PU4 GT;
SAN has two DOE curves (scan and array NCLK) compared against the same POR SAN points. {', '.join(NO_DOE_POR)} have no DOE data.
CDIE curves come from the earlier dense-VF lots (averaged over DOE lots), not from the Run 6 DOE.</div>
</body></html>"""
    (out / f"{stem}.html").write_text(page, encoding="utf-8")
    print(f"POR: {prog}  fits: {fits}\n-> {out / (stem + '.html')}")
    print(f"{'domain':20}{'n':>3}{'match':>6}{'low':>5}{'high':>5}{'miss':>5}{'mean':>8}{'max':>7}  worst")
    for s in summ:
        print(f"{s['DOE_Domain']:20}{s['Corners']:>3}{s['Match']:>6}{s['Lower']:>5}{s['Higher']:>5}{s['Missing']:>5}"
              f"{str(s['Mean_Delta_mV']):>8}{str(s['Max_Abs_Delta_mV']):>7}  {s['Worst_Corner']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
