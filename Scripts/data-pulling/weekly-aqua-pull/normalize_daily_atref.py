"""Collapse '~'-joined AT_REF values in raw daily pulls (Vmin_YYYYMMDD.csv) to one numeric value.

Same rule as nvlax_atref_helpers.ps1: first numeric segment of each cell. Needed when a daily pull
was produced by a script without the collapse step. Idempotent; files without '~' are untouched.
A one-time backup is written to <root>\\_atref_backfill_backup\\<name>.preatref.bak before replacing.

Usage:
  python normalize_daily_atref.py [--root "R:\\...\\Weekly data pull"] [--whatif] [Vmin_20261108.csv ...]
"""
import argparse
import csv
import shutil
import sys
from pathlib import Path

csv.field_size_limit(2**31 - 1)
ROOT = r"R:\Products\NVL\NVL-AX\Weekly data pull"


def first_numeric(text):
    for seg in text.split("~"):
        seg = seg.strip()
        if not seg:
            continue
        try:
            v = float(seg)
        except ValueError:
            continue
        if v == v and v not in (float("inf"), float("-inf")):
            return seg
    return ""


def process(path, backup_dir, whatif):
    with open(path, newline="", encoding="utf-8-sig") as f:
        rdr = csv.reader(f)
        header = next(rdr)
        cols = [i for i, c in enumerate(header) if "AT_REF" in c.upper()]
        tmp = path.with_suffix(".csv.tmp")
        rows = changed = 0
        out = None if whatif else open(tmp, "w", newline="", encoding="utf-8-sig")
        try:
            w = csv.writer(out, quoting=csv.QUOTE_ALL) if out else None
            if w:
                w.writerow(header)
            for row in rdr:
                rows += 1
                for i in cols:
                    if i < len(row) and "~" in row[i]:
                        row[i] = first_numeric(row[i])
                        changed += 1
                if w:
                    w.writerow(row)
        finally:
            if out:
                out.close()
    print(f"{path.name}: rows={rows} atref_cols={len(cols)} cells_collapsed={changed}")
    if whatif or changed == 0:
        if not whatif and tmp.exists():
            tmp.unlink()
        return changed
    backup_dir.mkdir(exist_ok=True)
    bak = backup_dir / (path.name + ".preatref.bak")
    if not bak.exists():
        shutil.copy2(path, bak)
    tmp.replace(path)
    return changed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--whatif", action="store_true")
    ap.add_argument("files", nargs="*")
    a = ap.parse_args()
    root = Path(a.root)
    files = [root / f for f in a.files] if a.files else sorted(root.glob("Vmin_2???????.csv"))
    for p in files:
        process(p, root / "_atref_backfill_backup", a.whatif)


if __name__ == "__main__":
    main()
