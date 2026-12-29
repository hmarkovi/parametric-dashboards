"""Learning loop: update signatures.json from incidents.jsonl and write learned_summary.md.

    python learn_from_incidents.py

For each incident the key is (sorted initial codes + first blocking reason). Keys matching a known
signature increment its count and last_seen; unseen keys are added as status "needs_review" so the
triage agent / owner confirms the cause and fix text. Idempotent: counts are recomputed from the log.
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

KB = Path(__file__).resolve().parents[1] / "incident_kb"


def reason_of(entry: dict) -> str | None:
    for step in entry.get("steps", []):
        r = step.get("reason") or step.get("dry_probe")
        if r:
            return r
    return None


def main() -> int:
    sigs = json.loads((KB / "signatures.json").read_text(encoding="utf-8"))
    by_id = {s["id"]: s for s in sigs}
    incidents = [json.loads(l) for l in (KB / "incidents.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    counts, last_seen = Counter(), {}
    for inc in incidents:
        sid = inc.get("matched_signature")
        if not sid:
            key = "SIG-AUTO-" + "-".join(inc.get("initial_codes", []) or ["UNKNOWN"]) + "-" + str(reason_of(inc) or "none")
            sid = key
            if sid not in by_id:
                by_id[sid] = {"id": sid, "codes": inc.get("initial_codes", []), "reason": reason_of(inc),
                              "cause": "unknown - review needed", "fix": "unknown", "status": "needs_review"}
        counts[sid] += 1
        last_seen[sid] = inc["ts"]
    for sid, sig in by_id.items():
        sig["count"] = counts.get(sid, 0)
        if sid in last_seen:
            sig["last_seen"] = last_seen[sid]
    out = sorted(by_id.values(), key=lambda s: -s["count"])
    (KB / "signatures.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    lines = ["# Learned stale-report causes", "", f"{len(incidents)} incidents, {len(out)} signatures.", ""]
    for s in out:
        lines += [f"## {s['id']} ({s['status']}, seen {s['count']}x)", f"- cause: {s['cause']}", f"- fix: {s['fix']}", ""]
    (KB / "learned_summary.md").write_text("\n".join(lines), encoding="utf-8")
    review = [s["id"] for s in out if s["status"] == "needs_review"]
    print(json.dumps({"incidents": len(incidents), "signatures": len(out), "needs_review": review}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
