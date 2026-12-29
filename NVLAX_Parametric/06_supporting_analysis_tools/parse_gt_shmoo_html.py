#!/usr/bin/env python3
"""Convert GT 100 MHz DOE shmoo summary HTMLs (SCN_GT_Shmoo_*.html) into the VF
Curve Optimizer's input CSV schema (Visual_ID,Test_Name,Core,X_Axis_Value,
Frequency_GHz,Vmin_V,Sweep_Floor_V,At_Sweep_Floor,Notes).

Source layout (per HTML): a summary table with one row per unit x shmoo. The
last cell of each row is a `lineShmoo` strip whose cells carry the Vmin per
frequency step and a background colour:
  #83FF33  Good VMin  -> Vmin_V = cell value, At_Sweep_Floor = False
  green    All pass   -> passes at the sweep floor, At_Sweep_Floor = True
  yellow / pink / red (speckle / ceiling / all fail) -> skipped

Frequency mapping comes from read_me_please.xlsx next to the HTMLs
("0->0.1GHz and 9->1.0GHz" per file); the file-name range is used as a
cross-check. A mismatch aborts the run.

Unit identity: the "(n)" suffix of a VID is NOT a core - it differs per file
for the same unit. Units are keyed by base VID (suffix stripped). A base VID
that appears more than once inside one file is treated as K independent
repeat samples (Core = 1..K); every sample spans all frequencies, re-using
the file's only/last run where a file has fewer runs than K.

Standard library only.
"""

import argparse
import csv
import html
import re
import statistics
import sys
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

DEFAULT_DIR = r"R:\Products\NVL\NVL-AX\Analysis\100MHZ DOE"
DEFAULT_TEST_NAME = "GT_SCN_100MHz_DOE"
STEP_GHZ = 0.1

ROW_RE = re.compile(
    r"<tr><td>(?P<itf>[^<]*)</td><td>(?P<vid>[^<]*)</td>"
    r"<td><a [^>]*>(?P<shmoo>[^<]*)</a></td>"
    r'<td><table id="lineShmoo"><tr>(?P<cells>.*?)</tr></table></td></tr>',
    re.S,
)
CELL_RE = re.compile(r'<td bgcolor="(?P<color>[^"]+)">(?P<val>[^<]*)</td>')
VID_RE = re.compile(r"^(?P<base>.+?)(?:\((?P<suffix>\d+)\))?$")

GOOD = "#83FF33"
ALL_PASS = "green"


def _ghz(text):
    return float(text.replace("P", "."))


def read_readme_map(xlsx_path):
    """{html file name: (lo_ghz, last_index, hi_ghz)} parsed from the readme."""
    with zipfile.ZipFile(xlsx_path) as z:
        strings = [
            html.unescape(re.sub(r"<[^>]+>", "", s))
            for s in re.findall(r"<si>(.*?)</si>", z.read("xl/sharedStrings.xml").decode("utf8"), re.S)
        ]
        sheet = z.read("xl/worksheets/sheet1.xml").decode("utf8")
    rows = {}
    for r in re.findall(r"<row [^>]*>(.*?)</row>", sheet, re.S):
        cells = re.findall(r'<c r="([A-Z]+)\d+"([^>]*?)(?:/>|>(.*?)</c>)', r, re.S)
        vals = {}
        for col, attrs, inner in cells:
            m = re.search(r"<v>(\d+)</v>", inner or "")
            if m and 't="s"' in attrs:
                vals[col] = strings[int(m.group(1))].strip()
        rows[len(rows)] = vals
    out = {}
    for vals in rows.values():
        name = vals.get("C", "")
        mapping = vals.get("E", "")
        m = re.search(r"0\s*->\s*([\d.]+)\s*GHz\s*and\s*(\d+)\s*->\s*([\d.]+)\s*GHz", mapping, re.I)
        if name.lower().endswith(".html") and m:
            out[name] = (float(m.group(1)), int(m.group(2)), float(m.group(3)))
    return out


def parse_html(path):
    """Returns list of dicts: vid, base, suffix, shmoo, cells [(color, value)]."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    rows = []
    for m in ROW_RE.finditer(text):
        vm = VID_RE.match(m.group("vid").strip())
        cells = [(c.group("color"), c.group("val").strip()) for c in CELL_RE.finditer(m.group("cells"))]
        rows.append({
            "vid": m.group("vid").strip(),
            "base": vm.group("base"),
            "suffix": int(vm.group("suffix")) if vm.group("suffix") else 0,
            "shmoo": m.group("shmoo"),
            "itf": m.group("itf"),
            "cells": cells,
        })
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input-dir", default=DEFAULT_DIR, help="Folder holding the SCN_GT_Shmoo_*.html files and read_me_please.xlsx")
    ap.add_argument("-o", "--output", required=True, help="Output CSV path (VF Curve Optimizer schema)")
    ap.add_argument("--test-name", default=DEFAULT_TEST_NAME, help="Value for the Test_Name (domain) column")
    ap.add_argument("--sweep-floor", type=float, default=0.5, help="Voltage floor of the shmoo (all-pass cells are censored here)")
    args = ap.parse_args()

    in_dir = Path(args.input_dir)
    files = sorted(in_dir.glob("SCN_GT_Shmoo_*.html"))
    if not files:
        sys.exit(f"No SCN_GT_Shmoo_*.html found in {in_dir}")
    readme = read_readme_map(in_dir / "read_me_please.xlsx")

    # ---- Parse every file and resolve its frequency axis -----------------
    per_file = []  # (file name, {idx: ghz}, rows)
    for f in files:
        if f.name not in readme:
            sys.exit(f"{f.name}: not listed in read_me_please.xlsx")
        lo, last_idx, hi = readme[f.name]
        n_expected = last_idx + 1
        # cross-check readme vs file-name range
        # name tail: ..._<lo>GHZ_<hi>GHZ_<n>Units.html (GHZ may be missing on <lo>)
        parts = f.stem.split("_")
        n_lo = _ghz(re.sub(r"GHZ$", "", parts[-3], flags=re.I))
        n_hi = _ghz(re.sub(r"GHZ$", "", parts[-2], flags=re.I))
        if abs(n_lo - lo) > 1e-9 or abs(n_hi - hi) > 1e-9:
            sys.exit(f"{f.name}: file-name range {n_lo}-{n_hi} != readme {lo}-{hi}")
        if abs(lo + last_idx * STEP_GHZ - hi) > 1e-9:
            sys.exit(f"{f.name}: readme range {lo}-{hi} is not {STEP_GHZ} GHz steps over {n_expected} points")
        freq_of = {i: round(lo + i * STEP_GHZ, 4) for i in range(n_expected)}
        rows = parse_html(f)
        bad = [r for r in rows if len(r["cells"]) != n_expected]
        if bad:
            sys.exit(f"{f.name}: {len(bad)} rows have != {n_expected} strip cells (e.g. {bad[0]['vid']}: {len(bad[0]['cells'])})")
        per_file.append((f.name, freq_of, rows))
        print(f"{f.name}: {len(rows)} rows, {len({r['base'] for r in rows})} unique base VIDs, "
              f"{lo}-{hi} GHz ({n_expected} points)")

    # ---- Runs per (base VID, file), ordered by suffix then file order -----
    runs = defaultdict(lambda: defaultdict(list))  # base -> file -> [row,...]
    for name, _, rows in per_file:
        for i, r in enumerate(rows):
            runs[r["base"]][name].append((r["suffix"], i, r))
    for base in runs:
        for name in runs[base]:
            runs[base][name].sort(key=lambda t: (t[0], t[1]))

    # ---- Build output rows ----------------------------------------------
    out = []
    color_counts = Counter()
    for base, by_file in sorted(runs.items()):
        k_max = max(len(v) for v in by_file.values())
        for k in range(k_max):
            core = "" if k_max == 1 else str(k + 1)
            for name, freq_of, _ in per_file:
                if name not in by_file:
                    continue
                file_runs = by_file[name]
                used = min(k, len(file_runs) - 1)
                row = file_runs[used][2]
                reused = len(file_runs) < k_max and k_max > 1
                for idx, (color, val) in enumerate(row["cells"]):
                    color_counts[color] += 1
                    try:
                        v = float(val)
                    except ValueError:
                        continue
                    note_bits = [f"{row['vid']}"]
                    if reused:
                        note_bits.append("file has fewer runs than repeats; run re-used")
                    if color == GOOD:
                        at_floor = False
                    elif color == ALL_PASS:
                        at_floor = True
                        note_bits.append("All pass at sweep floor; true Vmin may be lower")
                    else:
                        continue  # speckle / ceiling / all-fail
                    out.append([base, args.test_name, core, idx, freq_of[idx], round(v, 4),
                                args.sweep_floor, at_floor, "; ".join(note_bits)])

    out.sort(key=lambda r: (r[0], r[2], r[4]))
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Visual_ID", "Test_Name", "Core", "X_Axis_Value", "Frequency_GHz", "Vmin_V",
                    "Sweep_Floor_V", "At_Sweep_Floor", "Notes"])
        w.writerows(out)

    # ---- Validation summary ---------------------------------------------
    all_freqs = sorted({r[4] for r in out})
    samples = defaultdict(dict)
    for base, _, core, _, f, v, _, af, _ in out:
        samples[(base, core)][f] = (v, af)
    complete = sum(1 for s in samples.values() if len(s) == len(all_freqs))
    print(f"\nWrote {out_path} ({len(out)} rows)")
    print(f"  {len(runs)} unique base VIDs -> {len(samples)} samples; {len(all_freqs)} frequencies "
          f"({all_freqs[0]}-{all_freqs[-1]} GHz); complete samples: {complete}/{len(samples)}")
    print("  cell colours seen (all files): " + ", ".join(f"{c}={n}" for c, n in color_counts.most_common()))
    print(f"  floor-censored (All pass) points: {sum(1 for r in out if r[7])}")
    repeats = sorted(b for b, bf in runs.items() if max(len(v) for v in bf.values()) > 1)
    print(f"  base VIDs with repeats ({len(repeats)}): {', '.join(repeats)}")

    by_freq = defaultdict(list)
    for r in out:
        if not r[7]:
            by_freq[r[4]].append(r[5])
    print("  median Vmin (non-floor points) around file boundaries:")
    for f in (1.0, 1.1, 2.0, 2.1):
        if by_freq.get(f):
            print(f"    {f:.1f} GHz: median {statistics.median(by_freq[f]):.3f} V (n={len(by_freq[f])})")

    nonmono, flat = [], []
    for (base, core), s in samples.items():
        vs = [s[f][0] for f in sorted(s)]
        if any(b < a - 1e-9 for a, b in zip(vs, vs[1:])):
            nonmono.append(f"{base}#{core}" if core else base)
        if len(s) == len(all_freqs) and max(vs) - min(vs) < 1e-9:
            flat.append(f"{base}#{core}" if core else base)
    print(f"  samples with non-monotonic Vmin: {len(nonmono)}")
    print(f"  samples flat across all frequencies: {len(flat)} {flat[:10]}")


if __name__ == "__main__":
    main()
