import json
from pathlib import Path
import tracking_manager_v2 as v2
import tracking_manager_review as manager
import tracking_visual_review as v1

meta = json.loads((v1.INPUT / "tracking_table_25M10_review_metadata.json").read_text(encoding="utf-8"))
payload, pi, _ = manager.load_builder_payload(Path(meta["source_cohort_stats_report"]))
curves = v2.load_curves(manager.MODEL)
print({t: (p[0][0], p[-1][0], len(p)) for t, p in curves.items()})
rows = v2.build_rows(v1.INPUT, payload, pi, curves, [])
for r in rows:
    pre = "-" if r["pre"] is None else f"{r['pre']:.4f}"
    post = "-" if r["post"] is None else f"{r['post']:.4f}"
    gap = "-" if r["gap"] is None else f"{r['gap']*100:+.1f}%"
    print(f"{r['section']:5} {r['domain']:8} {r.get('desc',''):16} pre={pre:8}{r['pre_method']:13} post={post:8} {r['post_method'][:22]:22} gap={gap:8} s2t={r.get('s2t')}")
