"""Build a TEST sidecar from the single-lot probe so the v2 pipeline/HTML can be checked before the full backfill ends."""
import csv
import sys
from pathlib import Path

sys.path.insert(0, r"C:\Users\hmarkovi\Downloads\parametric-dashboards\Scripts\data-pulling\weekly-aqua-pull")
from backfill_nvlax_cdyn_atref_local import collapse_chunk  # noqa: E402

raw = Path(__file__).with_name("probe_raw.csv")
cols, part, n = collapse_chunk(raw)
dest = Path(__file__).with_name("test_sidecar.csv")
with dest.open("w", encoding="utf-8-sig", newline="") as fh:
    wr = csv.writer(fh, quoting=csv.QUOTE_ALL)
    wr.writerow(["VISUAL_ID", "LOTFROMFS", *sorted(cols), "Parse_Comment"])
    for (vid, lot), v in part.items():
        wr.writerow([vid, lot, *[v.get(c, "") for c in sorted(cols)], v.get("Parse_Comment", "")])
print(n, len(part), len(cols), dest)
