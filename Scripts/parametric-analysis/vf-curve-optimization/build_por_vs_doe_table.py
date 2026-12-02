"""Basic table: 100 MHz DOE Vmin vs the POR normalized VF curve (Class TP, Vmin at UPM target) per SA domain.

POR  = vmin_fits.csv written by build_parametric_tabs.py (Selection = Class TP, VminAtTarget per domain / corner frequency).
DOE  = combined per-domain CSV written by parse_doe_vmin_csv.py (median over units at each frequency).

For every POR corner (F1..Fn) of a domain the DOE median Vmin is taken at that frequency (exact match, else linear
interpolation between the two neighbouring DOE frequencies, else "missing").  Delta = DOE - POR in mV.
Stdlib only.
"""
from __future__ import annotations

import argparse
import csv
import html
import statistics
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_DOE = HERE / "data" / "HUB_ATOM_GT_100MHz_DOE_all_domains.csv"
FITS_ROOT = Path(r"R:\Products\NVL\NVL-AX\Weekly data pull\By-Class-TP-final_ALL")
DEFAULT_OUT = Path(r"R:\Products\NVL\NVL-AX\Analysis\100MHZ DOE")

# DOE domain (Test_Name) -> POR domain (Domain column of vmin_fits.csv)
DOE_TO_POR = {
    "SACD_CDCLK": "SACD",
    "SAC_CCLK": "SAC",
    "SAPS_PSCLK": "SAPS",
    "SAM_MEDIA": "SAME",
    "DPU": "SADPU",
    "SAQ_QCLK": "SAQ",
    "SAN_NCLK_SCN": "SAN",
    "SAN_NCLK_ARR": "SAN",
    "SA_ATOM": "SA-Atom",
}
FREQ_TOL = 0.002      # GHz; DOE frequency counts as the POR frequency within this distance
MATCH_MV = 5.0        # |delta| below this is "Match"
FLOOR_SHARE = 0.5     # DOE median point is floor-limited when at least this share of units sit on the sweep floor


def latest_fits(root: Path) -> Path:
    cands = sorted(root.glob("Vmin_ByClassTP_ALL_*_parametric_tabs/vmin_fits.csv"))
    if not cands:
        raise SystemExit(f"no vmin_fits.csv under {root}")
    return cands[-1]


def read_por(path: Path, token: str, program: str | None):
    """{POR domain: [(corner, freq, vmin, n, method)]}, program name, UPM target."""
    rows = list(csv.DictReader(open(path, newline="")))
    progs = sorted({r["Selection"] for r in rows if token in r["Selection"]})
    if program:
        progs = [p for p in progs if p == program]
    if not progs:
        raise SystemExit(f"no Selection containing {token!r} in {path}")
    prog = progs[0]
    por: dict[str, list] = defaultdict(list)
    target = None
    for r in rows:
        if r["Selection"] != prog or r["PU"] != "U1PU2":
            continue
        por[r["Domain"]].append((float(r["FreqGHz"]), float(r["VminAtTarget"]), int(r["N"]), r["Method"]))
        target = r["Target"]
    out = {}
    for dom, pts in por.items():
        pts = sorted(set(pts))
        out[dom] = [(f"F{i + 1}", f, v, n, m) for i, (f, v, n, m) in enumerate(pts)]
    return out, prog, target


def role(i: int, n: int) -> str:
    if i == 0:
        return "LFM"
    if n >= 3 and i == n - 1:
        return "TFM"
    if i == n - 2 and n >= 3 or (n == 2 and i == 1):
        return "HFM"
    return ""


def read_doe(path: Path):
    """{doe domain: {freq: [(vmin, at_floor)]}}"""
    d = defaultdict(lambda: defaultdict(list))
    for r in csv.DictReader(open(path, newline="")):
        if r["Test_Name"] not in DOE_TO_POR:
            continue
        d[r["Test_Name"]][round(float(r["Frequency_GHz"]), 4)].append((float(r["Vmin_V"]), r["At_Sweep_Floor"] == "True"))
    return d


def doe_at(curve: dict, f: float):
    """(median, n, floor_share, how) or None when the DOE has no point at / around f."""
    def stat(fr):
        vals = curve[fr]
        return statistics.median(v for v, _ in vals), len(vals), sum(1 for _, fl in vals if fl) / len(vals)

    for fr in curve:
        if abs(fr - f) <= FREQ_TOL:
            return (*stat(fr), "exact")
    lo = [fr for fr in curve if fr < f]
    hi = [fr for fr in curve if fr > f]
    if not lo or not hi:
        return None
    a, b = max(lo), min(hi)
    (va, na, fa), (vb, nb, fb) = stat(a), stat(b)
    t = (f - a) / (b - a)
    return va + t * (vb - va), min(na, nb), max(fa, fb), f"interpolated {a:g}-{b:g} GHz"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--doe-csv", default=str(DEFAULT_DOE))
    ap.add_argument("--fits-csv", default=None, help="vmin_fits.csv of build_parametric_tabs.py (default: latest By-Class-TP-final_ALL)")
    ap.add_argument("--por-token", default="25H00", help="substring selecting the POR Class TP")
    ap.add_argument("--program", default=None, help="exact Class TP name when several match")
    ap.add_argument("-o", "--out-dir", default=str(DEFAULT_OUT))
    args = ap.parse_args()

    fits = Path(args.fits_csv) if args.fits_csv else latest_fits(FITS_ROOT)
    por, prog, target = read_por(fits, args.por_token, args.program)
    doe = read_doe(Path(args.doe_csv))

    rows = []
    for dname in DOE_TO_POR:
        if dname not in doe:
            continue
        pdom = DOE_TO_POR[dname]
        pts = por.get(pdom, [])
        for i, (corner, f, pv, pn, pm) in enumerate(pts):
            res = doe_at(doe[dname], f)
            row = {"DOE_Domain": dname, "POR_Domain": pdom, "Corner": corner, "Role": role(i, len(pts)), "POR_Freq_GHz": f,
                   "POR_Vmin_V": pv, "POR_Method": pm, "DOE_Vmin_V": "", "Delta_mV": "", "DOE_Units": "", "DOE_Basis": "",
                   "Status": "Missing", "Note": f"DOE max {max(doe[dname]):g} GHz" if f > max(doe[dname]) else "no DOE point"}
            if res:
                v, n, fs, how = res
                delta = (v - pv) * 1000.0
                row.update(DOE_Vmin_V=round(v, 4), Delta_mV=round(delta, 1), DOE_Units=n, DOE_Basis=how, Note="",
                           Status="Match" if abs(delta) < MATCH_MV else ("Lower" if delta < 0 else "Higher"))
                if fs >= FLOOR_SHARE:
                    row["Note"] = f"DOE at sweep floor on {fs:.0%} of units (true Vmin may be lower)"
            rows.append(row)

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    cols = list(rows[0])
    stem = f"NVL_100MHz_DOE_vs_POR_{args.por_token}_VF_table"
    csv_path = out / f"{stem}.csv"
    with open(csv_path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)

    def cell(r, key, fmt=None):
        v = r[key]
        return "" if v == "" else (fmt(v) if fmt else str(v))

    body = []
    prev = None
    for r in rows:
        key = (r["DOE_Domain"])
        first = key != prev
        prev = key
        cls = {"Lower": "lo", "Higher": "hi", "Match": "ok", "Missing": "ms"}[r["Status"]]
        delta = "" if r["Delta_mV"] == "" else f"{r['Delta_mV']:+.1f}"
        body.append(
            f"<tr class='{'top' if first else ''}'><td>{html.escape(r['DOE_Domain']) if first else ''}</td>"
            f"<td>{html.escape(r['POR_Domain']) if first else ''}</td>"
            f"<td>{r['Corner']}{' (' + r['Role'] + ')' if r['Role'] else ''}</td>"
            f"<td class='n'>{r['POR_Freq_GHz']:g}</td><td class='n'>{r['POR_Vmin_V']:.4f}</td>"
            f"<td class='n'>{cell(r, 'DOE_Vmin_V', lambda v: f'{v:.4f}')}</td><td class='n {cls}'>{delta}</td>"
            f"<td class='{cls}'>{r['Status']}</td><td class='n'>{r['DOE_Units']}</td>"
            f"<td>{html.escape(r['DOE_Basis'])}</td><td>{html.escape(r['Note'])}</td></tr>"
        )
    page = f"""<!doctype html><html><head><meta charset="utf-8"><title>NVL 100 MHz DOE vs POR {args.por_token} VF</title>
<style>
body{{font:13px Segoe UI,Arial,sans-serif;margin:18px;color:#222}}
h2{{margin:0 0 4px}} .sub{{color:#555;margin-bottom:10px}}
table{{border-collapse:collapse}} th,td{{border:1px solid #ccc;padding:3px 8px}}
th{{background:#eef1f5;position:sticky;top:0}} td.n{{text-align:right;font-variant-numeric:tabular-nums}}
tr.top td{{border-top:2px solid #666}}
.lo{{background:#d9f2d9}} .hi{{background:#f7d4d4}} .ok{{background:#f3f3f3}} .ms{{background:#e0e0e0;color:#666;font-style:italic}}
.note{{margin-top:10px;color:#444;max-width:1000px;line-height:1.45}}
</style></head><body>
<h2>100 MHz DOE vs POR {args.por_token} normalized VF</h2>
<div class="sub">POR: {html.escape(prog)} (Vmin at UPM target {html.escape(str(target))}), source {html.escape(str(fits))}<br>
DOE: median Vmin over units at the POR frequency, source {html.escape(Path(args.doe_csv).name)}. Delta = DOE - POR (mV): negative = DOE lower.</div>
<table><tr><th>DOE domain</th><th>POR domain</th><th>POR corner</th><th>POR GHz</th><th>POR Vmin (V)</th><th>DOE Vmin (V)</th>
<th>Delta (mV)</th><th>Status</th><th>DOE units</th><th>DOE basis</th><th>Note</th></tr>
{''.join(body)}</table>
<div class="note">Corner roles: F1 = LFM, highest corner = TFM, the corner below it = HFM (domains with two corners: F1 = LFM, F2 = HFM); other corners are intermediate.
Status: Match when |delta| &lt; {MATCH_MV:g} mV; Missing when the DOE has no point at or around the POR frequency.
SAN has two DOE curves (scan and array NCLK) compared against the same POR SAN points. SAIOC and SAVPU have no DOE data.</div>
</body></html>"""
    html_path = out / f"{stem}.html"
    html_path.write_text(page, encoding="utf-8")
    print(f"POR program: {prog}  fits: {fits}")
    print(f"rows: {len(rows)}  -> {html_path}\n      {csv_path}")
    for r in rows:
        print(f"{r['DOE_Domain']:14s} {r['Corner']}{('/' + r['Role']) if r['Role'] else '':5s} {r['POR_Freq_GHz']:>6g} GHz  "
              f"POR {r['POR_Vmin_V']:.4f}  DOE {str(r['DOE_Vmin_V']):>7s}  d={str(r['Delta_mV']):>7s}  {r['Status']:8s} {r['Note']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
