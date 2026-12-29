import json
from pathlib import Path
import tracking_visual_review as v1
import tracking_manager_v2 as v2

m = json.loads((v1.INPUT / "tracking_table_25M10_review_metadata.json").read_text(encoding="utf-8"))
for p, d in m["source_sha256"].items():
    pp = Path(p)
    now = v2.file_hash(pp) if pp.exists() else "MISSING"
    print("OK " if now == d else "CHG", p, pp.stat().st_mtime if pp.exists() else "")
