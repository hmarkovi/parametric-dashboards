"""Build the final unified 100MHz DOE CSV for build_vf_curve_optimizer.py.

Sources
  1. Run 6 SCN_HUB / ARR_HUB TRACE pull (get_test_results CSV, test names '<BLOCK>_<lo>_to_<hi>|freq:<MHz>').
     Value format '<vmin>|<floor>|<ceiling>|<iterations>' (a '_' pair for two slots); the first number
     is the Vmin; '-9999' or free text (failure strings) = no value.
  2. Optional Run 6 ATOM TRACE pulls (same format, SCN/ARR/FUN atom blocks) -> SA_ATOM.
  3. Base DOE CSV (old DOE incl. GT): domains covered by Run 6 are replaced, the rest are kept.
  4. Optional CDIE CSV (Test_Name CR / CCF / AT) renamed to CDIE_Core / CDIE_CCF / CDIE_Atom.

Rule per (unit, domain, frequency): Vmin = MAX over the modules that have a valid value.
Usage:
  python build_final_doe_csv.py --run6 run6_raw.csv --base data\\HUB_ATOM_GT_100MHz_DOE_all_domains.csv ^
      --cdie data\\HX28C_DenseVF_all13lots_percore.csv -o data\\NVL_100MHz_DOE_Final_Version.csv
Stdlib only.
"""
import argparse
import csv
import re
import statistics
from collections import Counter, defaultdict

from parse_doe_vmin_csv import (DEFAULT_FLOOR_V, HUB_PREFIX, OUTLIER_GAP_V,
                                POP_OUTLIER_V)

NAME = re.compile(r"^(?P<blk>[^|]+)\|freq:(?P<f>\d+)$")
RANGE = re.compile(r"_\d+_to_\d+$")
FIELDS = ["Visual_ID", "Test_Name", "Core", "X_Axis_Value", "Frequency_GHz", "Vmin_V",
          "Sweep_Floor_V", "At_Sweep_Floor", "Notes", "Outlier", "Outlier_Detail"]
CDIE_MAP = {"CR": "CDIE_Core", "CCF": "CDIE_CCF", "AT": "CDIE_Atom"}


def parse_vmin(value):
    first = (value or "").split("|")[0].split("_")[0].strip().lstrip("'")
    try:
        v = float(first)
    except ValueError:
        return None
    return v if v > 0 else None


def hub_domain(block):
    for pref, dom in HUB_PREFIX:
        if block.startswith(pref):
            if dom == "SAN_NCLK":
                return dom + ("_ARR" if "MBIST" in block else "_SCN")
            return dom
    raise ValueError(f"no domain for block {block!r}")


def hub_module(block):
    return ("ARR_HUB:" if "MBIST" in block else "SCN_HUB:") + RANGE.sub("", block)


def atom_domain(block):
    return "SA_ATOM"


def atom_module(block):
    return "ATOM:" + re.sub(r"_(FMIN|F2)$", "", RANGE.sub("", block))


def load_trace(path, domain_of, module_of, only=None):
    """-> {(vid, dom, f_mhz): {module: vmin}}; last occurrence of a repeated (unit, test) wins."""
    last = {}
    with open(path, newline="", encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            m = NAME.match(r["TestName"])
            if not m or (only and not only(m["blk"])):
                continue
            last[(r["VisualId"], r["TestName"])] = r["Value"]
    cells = defaultdict(dict)
    n_fail = 0
    for (vid, test), value in last.items():
        m = NAME.match(test)
        v = parse_vmin(value)
        if v is None:
            n_fail += 1
            continue
        cells[(vid, domain_of(m["blk"]), int(m["f"]))][module_of(m["blk"])] = v
    print(f"{path}: {len(last)} unit-test values, {n_fail} without a numeric Vmin")
    return cells


MODULE_GAP_MIN_DEV_V = 0.05  # module-gap flag also needs the unit to sit this far above the domain median


def make_rows(cells, floor_v):
    rows = []
    peaks = defaultdict(list)
    for (vid, dom, f), mods in cells.items():
        peaks[(dom, f)].append(max(mods.values()))
    med = {k: statistics.median(v) for k, v in peaks.items()}
    for (vid, dom, f), mods in sorted(cells.items()):
        vmax = max(mods.values())
        setters = sorted(m for m, v in mods.items() if v == vmax)
        is_out, detail = "False", ""
        if len(mods) >= 2 and len(setters) == 1:
            second_mod, second = sorted(mods.items(), key=lambda kv: kv[1])[-2]
            if vmax - second > OUTLIER_GAP_V and vmax - med[(dom, f)] > MODULE_GAP_MIN_DEV_V:
                is_out = "True"
                detail = (f"{setters[0].split(':', 1)[1]} = {vmax:.3f} V vs next-highest module "
                          f"{second_mod.split(':', 1)[1]} = {second:.3f} V (+{vmax - second:.3f} V)")
        rows.append({
            "Visual_ID": vid, "Test_Name": dom, "Core": "",
            "X_Axis_Value": f"{f / 1000:g}", "Frequency_GHz": f"{f / 1000:g}",
            "Vmin_V": f"{vmax:.3f}", "Sweep_Floor_V": f"{floor_v:.3f}",
            "At_Sweep_Floor": "True" if vmax <= floor_v + 1e-9 else "False",
            "Notes": f"Run 6; max of {len(mods)} module(s); set by {'|'.join(setters)}",
            "Outlier": is_out, "Outlier_Detail": detail,
        })
    return rows


def drop_sparse(rows, min_cov):
    units_in = defaultdict(set)
    units_at = defaultdict(set)
    for r in rows:
        units_in[r["Test_Name"]].add(r["Visual_ID"])
        units_at[(r["Test_Name"], r["Frequency_GHz"])].add(r["Visual_ID"])
    drop = {k for k, v in units_at.items() if len(v) < min_cov * len(units_in[k[0]])}
    for k in sorted(drop):
        print(f"DROPPED sparse frequency: {k[0]} {k[1]} GHz "
              f"({len(units_at[k])}/{len(units_in[k[0]])} units)")
    return [r for r in rows if (r["Test_Name"], r["Frequency_GHz"]) not in drop]


def flag_population(rows):
    by_freq = defaultdict(list)
    for r in rows:
        by_freq[(r["Test_Name"], r["Frequency_GHz"])].append(float(r["Vmin_V"]))
    med = {k: statistics.median(v) for k, v in by_freq.items()}
    for r in rows:
        v = float(r["Vmin_V"])
        m = med[(r["Test_Name"], r["Frequency_GHz"])]
        if abs(v - m) > POP_OUTLIER_V:
            msg = f"{v:.3f} V is {v - m:+.3f} V from the domain median {m:.3f} V at this frequency"
            if r["Outlier"] == "True":
                r["Outlier_Detail"] += "; " + msg
            else:
                r["Outlier"], r["Outlier_Detail"] = "True", msg


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run6", required=True, help="Run 6 SCN/ARR HUB get_test_results CSV")
    ap.add_argument("--atom", action="append", default=[], help="Run 6 ATOM get_test_results CSV (repeatable)")
    ap.add_argument("--base", required=True, help="old DOE CSV (target schema)")
    ap.add_argument("--cdie", help="CDIE per-core CSV (Test_Name CR/CCF/AT)")
    ap.add_argument("-o", "--output", required=True)
    ap.add_argument("--floor-v", type=float, default=DEFAULT_FLOOR_V)
    ap.add_argument("--min-freq-coverage", type=float, default=0.5)
    a = ap.parse_args()

    hub_cells = load_trace(a.run6, hub_domain, hub_module)
    new_rows = make_rows(hub_cells, a.floor_v)
    atom_cells = defaultdict(dict)
    for p in a.atom:
        for k, mods in load_trace(p, atom_domain, atom_module).items():
            atom_cells[k].update(mods)
    if atom_cells:
        new_rows += make_rows(atom_cells, a.floor_v)
    new_rows = drop_sparse(new_rows, a.min_freq_coverage)
    replaced = {r["Test_Name"] for r in new_rows}

    kept = []
    with open(a.base, newline="", encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            if r["Test_Name"] not in replaced:
                kept.append({k: r.get(k, "") for k in FIELDS})
    kept_domains = sorted({r["Test_Name"] for r in kept})
    print(f"Run 6 replaces: {sorted(replaced)}\nRetained from base: {kept_domains}")

    all_rows = new_rows + kept
    flag_population([r for r in all_rows if r["Notes"].startswith("Run 6")])

    cdie_rows = []
    if a.cdie:
        with open(a.cdie, newline="", encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                row = {k: r.get(k, "") for k in FIELDS}
                row["Test_Name"] = CDIE_MAP[r["Test_Name"]]
                row["Outlier"], row["Outlier_Detail"] = "False", ""
                cdie_rows.append(row)
    all_rows += cdie_rows

    with open(a.output, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(all_rows)

    by = defaultdict(lambda: [set(), set(), 0, 0])
    for r in all_rows:
        s = by[r["Test_Name"]]
        s[0].add(r["Visual_ID"]); s[1].add(r["Frequency_GHz"]); s[2] += 1
        s[3] += r["Outlier"] == "True"
    print(f"\n{'domain':22}{'units':>6}{'freqs':>6}{'rows':>8}{'outl':>6}")
    for d in sorted(by):
        s = by[d]
        print(f"{d:22}{len(s[0]):>6}{len(s[1]):>6}{s[2]:>8}{s[3]:>6}")
    print(f"total rows {len(all_rows)} -> {a.output}")


if __name__ == "__main__":
    main()
