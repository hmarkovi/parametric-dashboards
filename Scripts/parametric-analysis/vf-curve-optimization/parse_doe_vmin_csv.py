"""Build the combined per-domain VF-curve CSV from the BAKE 100MHz DOE CSV attachments.

Input : the 4 per-DOE CSVs extracted from the mail (see msg_extract.py)
          DOE1A SCN_HUB, DOE1B ARR_HUB, DOE2 ARR_ATOM, DOE3 FUN_ATOM
Output: one CSV in the schema build_vf_curve_optimizer.py expects:
          Visual_ID,Test_Name,Core,X_Axis_Value,Frequency_GHz,Vmin_V,
          Sweep_Floor_V,At_Sweep_Floor,Notes

Rule: for every (unit, domain, frequency) the Vmin is the MAX over all test
modules (scan / array / functional blocks) that have a valid value there.
Modules without a value (blank, -9999, -9999_-9999, non numeric) are ignored,
so only tests that exist are used.

Usage:
  python parse_doe_vmin_csv.py --input-dir C:\\temp\\doe_msg -o data\\HUB_ATOM_100MHz_DOE_all_domains.csv
  python parse_doe_vmin_csv.py --input-dir C:\\temp\\doe_msg --gt-csv data\\GT_100MHz_DOE_all_units.csv -o ...
Stdlib only.
"""
import argparse
import csv
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path

FILES = {
    "SCN_HUB": "NVL_100MHz_DOE1A_SCN_HUB_By_VID_P646530EN.csv",
    "ARR_HUB": "NVL_100MHz_DOE1B_ARR_HUB_By_VID_P646530EN.csv",
    "ARR_ATOM": "NVL_100MHz_DOE2_ARR_ATOM_By_VID_P646532EN.csv",
    "FUN_ATOM": "P646346EN_SA_Atom_FUN_100MHz_DOE_Summary.csv",
}
VID_COLS = ("VID", "Visual_ID")
HDR = re.compile(r"^(?P<blk>.+?)[|_](?P<f>\d+)MHz$")
RANGE_SUFFIX = re.compile(r"_\d+_to_\d+$")
ATOM_PART = re.compile(r"_(FMIN|F2)$")

# block prefix -> domain
HUB_PREFIX = [
    ("CDCLK", "SACD_CDCLK"),
    ("CCLK", "SAC_CCLK"),
    ("PSCLK", "SAPS_PSCLK"),
    ("MEDIA", "SAM_MEDIA"),
    ("DPU", "DPU"),
    ("NCLK", "SAN_NCLK"),
    ("QCLK", "SAQ_QCLK"),
]
ATOM_DOMAIN = "SA_ATOM"
SPLIT_SCAN_ARRAY = {"SAN_NCLK"}  # domains reported as <name>_SCN and <name>_ARR
DEFAULT_FLOOR_V = 0.45
OUTLIER_GAP_V = 0.10  # max beats the next-highest module by more than this -> flagged
POP_OUTLIER_V = 0.20  # point is further than this from the domain median at that frequency -> flagged


def domain_of(doe, block):
    if doe in ("ARR_ATOM", "FUN_ATOM"):
        return ATOM_DOMAIN
    for pref, dom in HUB_PREFIX:
        if block.startswith(pref):
            if dom in SPLIT_SCAN_ARRAY:  # kept as separate scan / array domains
                return f"{dom}_{'SCN' if doe == 'SCN_HUB' else 'ARR'}"
            return dom
    raise ValueError(f"No domain mapping for block {block!r} ({doe})")


def module_label(doe, block):
    m = re.sub(r"_F1XSN$", "", block)
    m = RANGE_SUFFIX.sub("", m)
    m = ATOM_PART.sub("", m)
    return f"{doe}:{m}"


def parse_vmin(cell):
    c = (cell or "").strip()
    if not c:
        return None
    try:
        v = float(c)
    except ValueError:
        return None  # -9999_-9999 and other text sentinels
    return v if v > 0 else None  # -9999 etc.


MASTER = "NVL_100MHz_ALL_DOEs_Combined_By_VID_Master.csv"


def load_master(path):
    """Master CSV: columns '<DOE>|<BLOCK>|<f>MHz'. Returns ({vid: {(domain, module, f_mhz): vmin}}, {doe: n_units}).
    The master is a superset of the per-DOE attachments (the per-DOE FUN summary is blank for
    two units that the master and the mail table have), so it is the preferred source."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    hdr, data = rows[0], rows[1:]
    vid_idx = hdr.index("VID")
    cols = []
    for i, h in enumerate(hdr):
        p = h.split("|")
        if len(p) == 3 and p[0] in FILES and p[2].endswith("MHz"):
            cols.append((i, p[0], domain_of(p[0], p[1]), module_label(p[0], p[1]), int(p[2][:-3])))
    out, units = {}, Counter()
    for r in data:
        if len(r) <= vid_idx or not r[vid_idx].strip():
            continue
        vid = r[vid_idx].strip()
        d = out.setdefault(vid, {})
        seen = set()
        for i, doe, dom, mod, f in cols:
            v = parse_vmin(r[i] if i < len(r) else "")
            if v is not None:
                d[(dom, mod, f)] = v
                seen.add(doe)
        units.update(seen)
    return out, dict(units)


def load_doe(path, doe):
    """Return {vid: {(domain, module, freq_mhz): vmin}}."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    hdr, data = rows[0], rows[1:]
    vid_idx = next(i for i, h in enumerate(hdr) if h in VID_COLS)
    cols = []
    for i, h in enumerate(hdr):
        m = HDR.match(h)
        if not m or h.startswith("Baseline"):
            continue
        blk = m.group("blk")
        cols.append((i, domain_of(doe, blk), module_label(doe, blk), int(m.group("f"))))
    out = {}
    for r in data:
        if len(r) <= vid_idx or not r[vid_idx].strip():
            continue
        vid = r[vid_idx].strip()
        d = out.setdefault(vid, {})
        for i, dom, mod, f in cols:
            v = parse_vmin(r[i] if i < len(r) else "")
            if v is not None:
                d[(dom, mod, f)] = v
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input-dir", required=True, help="folder with the extracted DOE CSV attachments")
    ap.add_argument("-o", "--output", required=True)
    ap.add_argument("--gt-csv", help="optional GT CSV (already in target schema) appended unchanged")
    ap.add_argument("--floor-v", type=float, default=DEFAULT_FLOOR_V, help="sweep floor in V (default 0.45)")
    ap.add_argument("--min-freq-coverage", type=float, default=0.5,
                    help="drop a frequency when fewer than this fraction of the domain's units have data "
                         "there (default 0.5; 0 keeps everything)")
    ap.add_argument("--per-doe-files", action="store_true",
                    help="read the 4 per-DOE attachment CSVs instead of the master CSV")
    args = ap.parse_args()

    in_dir = Path(args.input_dir)
    per_vid = defaultdict(dict)  # vid -> {(dom, mod, f): v}
    doe_units = {}
    master_path = in_dir / MASTER
    if master_path.exists() and not args.per_doe_files:
        m, doe_units = load_master(master_path)
        per_vid.update(m)
        print(f"Source: master CSV {MASTER} ({len(m)} VIDs)")
    else:
        for doe, fn in FILES.items():
            d = load_doe(in_dir / fn, doe)
            doe_units[doe] = len(d)
            for vid, vals in d.items():
                per_vid[vid].update(vals)
        print("Source: per-DOE attachment CSVs")

    # (vid, dom, f) -> {module: v}
    cells = defaultdict(dict)
    for vid, vals in per_vid.items():
        for (dom, mod, f), v in vals.items():
            cells[(vid, dom, f)][mod] = v

    out_rows = []
    setter = defaultdict(Counter)       # dom -> module -> times it sets the max
    outliers = defaultdict(Counter)     # dom -> module -> dominant-outlier count
    outlier_examples = []
    for (vid, dom, f), mods in sorted(cells.items()):
        vmax = max(mods.values())
        setters = sorted(m for m, v in mods.items() if v == vmax)
        for m in setters:
            setter[dom][m] += 1
        is_out, detail = "False", ""
        if len(mods) >= 2 and len(setters) == 1:
            ranked = sorted(mods.items(), key=lambda kv: kv[1])
            second_mod, second = ranked[-2]
            if vmax - second > OUTLIER_GAP_V:
                outliers[dom][setters[0]] += 1
                outlier_examples.append((dom, vid, f, setters[0], vmax, second))
                is_out = "True"
                detail = (f"{setters[0].split(':', 1)[1]} = {vmax:.3f} V vs next-highest module "
                          f"{second_mod.split(':', 1)[1]} = {second:.3f} V (+{vmax - second:.3f} V)")
        out_rows.append({
            "Outlier": is_out,
            "Outlier_Detail": detail,
            "Visual_ID": vid,
            "Test_Name": dom,
            "Core": "",
            "X_Axis_Value": f"{f / 1000:g}",
            "Frequency_GHz": f"{f / 1000:g}",
            "Vmin_V": f"{vmax:.3f}",
            "Sweep_Floor_V": f"{args.floor_v:.3f}",
            "At_Sweep_Floor": "True" if vmax <= args.floor_v + 1e-9 else "False",
            "Notes": f"max of {len(mods)} module(s); set by {'|'.join(setters)}",
        })

    # drop sparsely covered frequencies (e.g. a point measured on only 2 of 42 units)
    units_in_dom = defaultdict(set)
    units_at = defaultdict(set)
    for r in out_rows:
        units_in_dom[r["Test_Name"]].add(r["Visual_ID"])
        units_at[(r["Test_Name"], r["Frequency_GHz"])].add(r["Visual_ID"])
    dropped = sorted((k, len(v), len(units_in_dom[k[0]])) for k, v in units_at.items()
                     if len(v) < args.min_freq_coverage * len(units_in_dom[k[0]]))
    drop_keys = {d[0] for d in dropped}
    out_rows = [r for r in out_rows if (r["Test_Name"], r["Frequency_GHz"]) not in drop_keys]
    for (dom, fq), have, tot in dropped:
        print(f"DROPPED sparse frequency: {dom} {fq} GHz (data on {have}/{tot} units)")

    fields = ["Visual_ID", "Test_Name", "Core", "X_Axis_Value", "Frequency_GHz",
              "Vmin_V", "Sweep_Floor_V", "At_Sweep_Floor", "Notes", "Outlier", "Outlier_Detail"]
    n_gt = 0
    gt_domains = set()
    gt_rows = []
    if args.gt_csv:
        with open(args.gt_csv, newline="", encoding="utf-8-sig") as g:
            for r in csv.DictReader(g):
                row = {k: r.get(k, "") for k in fields}
                row["Outlier"], row["Outlier_Detail"] = "False", ""
                gt_rows.append(row)
                gt_domains.add(r["Test_Name"])
                n_gt += 1
    all_rows = out_rows + gt_rows

    # population outliers: far from the domain median at the same frequency (works for
    # single-module domains too, where the module comparison above cannot apply)
    by_freq = defaultdict(list)
    for r in all_rows:
        by_freq[(r["Test_Name"], r["Frequency_GHz"])].append(float(r["Vmin_V"]))
    med = {k: statistics.median(v) for k, v in by_freq.items()}
    pop_count = Counter()
    for r in all_rows:
        v = float(r["Vmin_V"])
        m = med[(r["Test_Name"], r["Frequency_GHz"])]
        if abs(v - m) > POP_OUTLIER_V:
            pop_count[r["Test_Name"]] += 1
            msg = f"{v:.3f} V is {v - m:+.3f} V from the domain median {m:.3f} V at this frequency"
            if r["Outlier"] == "True":
                r["Outlier_Detail"] += "; " + msg
            else:
                r["Outlier"], r["Outlier_Detail"] = "True", msg

    with open(args.output, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(all_rows)

    # ---- validation summary ----
    print(f"Units per DOE file: {doe_units}")
    by_dom = defaultdict(lambda: {"vids": set(), "freqs": set(), "rows": 0})
    for r in out_rows:
        s = by_dom[r["Test_Name"]]
        s["vids"].add(r["Visual_ID"]); s["freqs"].add(r["Frequency_GHz"]); s["rows"] += 1
    print(f"\n{'domain':14}{'units':>6}{'freqs':>6}{'rows':>7}{'incomplete':>11}{'floor pts':>10}")
    for dom in sorted(by_dom):
        s = by_dom[dom]
        per_unit = Counter(r["Visual_ID"] for r in out_rows if r["Test_Name"] == dom)
        inc = sum(1 for c in per_unit.values() if c < len(s["freqs"]))
        floor = sum(1 for r in out_rows if r["Test_Name"] == dom and r["At_Sweep_Floor"] == "True")
        print(f"{dom:14}{len(s['vids']):>6}{len(s['freqs']):>6}{s['rows']:>7}{inc:>11}{floor:>10}")
    if args.gt_csv:
        print(f"GT rows appended unchanged: {n_gt} ({sorted(gt_domains)})")

    print("\nModule that sets the max (count of unit-frequency points):")
    for dom in sorted(setter):
        top = ", ".join(f"{m.split(':', 1)[1]}={c}" for m, c in setter[dom].most_common(6))
        print(f"  {dom:12} {top}")

    print(f"\nPopulation outliers (> {POP_OUTLIER_V} V from domain median per frequency): "
          + (", ".join(f"{d}={c}" for d, c in sorted(pop_count.items())) or "none"))
    print(f"Total flagged points: {sum(1 for r in all_rows if r['Outlier'] == 'True')} of {len(all_rows)}")
    print(f"\nDominant module outliers (max exceeds next module by > {OUTLIER_GAP_V} V; KEPT in data):")
    if not outliers:
        print("  none")
    for dom in sorted(outliers):
        print(f"  {dom:12} " + ", ".join(f"{m}={c}" for m, c in outliers[dom].most_common()))
    for ex in outlier_examples[:8]:
        print("   e.g. {} {} {:.3f}GHz {} {:.3f}V vs next {:.3f}V".format(
            ex[0], ex[1], ex[2] / 1000, ex[3], ex[4], ex[5]))

    # non-monotonic samples (Vmin should not drop as f rises)
    nonmono = defaultdict(int)
    series = defaultdict(list)
    for r in out_rows:
        series[(r["Test_Name"], r["Visual_ID"])].append((float(r["Frequency_GHz"]), float(r["Vmin_V"])))
    for (dom, vid), pts in series.items():
        pts.sort()
        if any(b[1] < a[1] - 1e-9 for a, b in zip(pts, pts[1:])):
            nonmono[dom] += 1
    print("\nSamples with a non-monotonic curve: " + (", ".join(f"{d}={c}" for d, c in sorted(nonmono.items())) or "none"))
    print(f"\nWrote {len(all_rows)} rows -> {args.output}")


if __name__ == "__main__":
    main()
