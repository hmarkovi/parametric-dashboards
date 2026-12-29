"""Build burnt_units_bin_setters.csv: per unit, final Classhot functional bin, its description and the bin setter.

Inputs are the TRACE outputs written to the temp folder: get_bin_pareto CSVs (one per final Classhot job, with unit
visual IDs) and the get_bin_definitions result JSON saved by the TRACE script.
Bin setter = the test that assigned the bin in the unit's final Classhot run; test instance = last path segment.
"""
import csv
import glob
import json
import os
import sys
from pathlib import Path

tmp = os.environ["TEMP"]
defs_json = Path(sys.argv[1])
out = Path(sys.argv[2])

defs = {}
for e in json.load(open(defs_json, encoding="utf-8-sig")):
    b = e["resp"]["programGroups"][0]["previewBins"][0]
    defs[b["binNumber"]] = b

rows = []
for f in glob.glob(os.path.join(tmp, "trace-bin-pareto-*.csv")):
    job = os.path.basename(f).split("trace-bin-pareto-")[1].rsplit("-", 1)[0]
    bins = {}
    with open(f, newline="") as fh:
        for r in csv.DictReader(fh):
            if r["RecordType"] == "Bin":
                bins[r["Id"]] = r
            elif r["RecordType"] == "Unit":
                b = bins[r["ParentId"]]
                full = b["BinNumber"]
                fbin = str(int(full[:4]))
                d = defs.get(fbin, {})
                setter = b["BinSetter"]
                rows.append({
                    "Visual_ID": r["VisualId"],
                    "Final job (TRACE)": job,
                    "Classhot functional bin (TRACE)": fbin,
                    "Full bin (functional+interface)": full,
                    "Functional bin description": d.get("description", ""),
                    "Parent hard bin": f"{d.get('parentBinNumber', '')}:{d.get('parentBinName', '')}",
                    "Bin setter (test instance)": setter.rstrip("/").rsplit("/", 1)[-1] if setter else "",
                    "Bin setter path": setter,
                })
rows.sort(key=lambda x: x["Visual_ID"])
with open(out, "w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
print(f"Wrote {out} ({len(rows)} units)")
