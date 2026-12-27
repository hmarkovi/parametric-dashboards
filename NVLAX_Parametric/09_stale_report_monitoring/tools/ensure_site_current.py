"""Publish the latest report to the website when the site is behind it (stage complete store + refresh, gates on).

    python ensure_site_current.py [--config path] [--dry-run] [--no-notify] [--behind-h 1]

Called from the end of the 5AM daily chain and from the 13:00 watchdog. Idempotent: does nothing when the site
release is already as new as the published report. Never used: --force, manual copies, CURRENT.json edits.
It publishes only when the daily pull, report and PET are themselves fresh; otherwise it exits 2 and the
sentinel/triage handle the upstream problem (a stale report must never be pushed to the site).

Exit 0 = site current or published, 1 = tried and failed, 2 = skipped (upstream stale or share unreachable).
Appends an incident to incident_kb/incidents.jsonl only when a publish was attempted.
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import notifier  # noqa: E402
import stale_common as sc  # noqa: E402
import triage_and_fix as tf  # noqa: E402

SITE_CODES = {"SITE_STALE", "SITE_BEHIND_REPORT"}
UPSTREAM_CODES = {"PULL_STALE", "REPORT_STALE", "PET_STALE"}
UNREACHABLE_CODES = {"SITE_SHARE_UNREACHABLE", "OUTPUT_SHARE_UNREACHABLE", "PUBLISHED_UNREACHABLE", "SITE_POINTER_UNREADABLE"}


def decide(findings: list[dict]) -> str:
    """current | publish | skip_upstream | skip_unreachable"""
    c = set(sc.codes(findings))
    if c & UNREACHABLE_CODES:
        return "skip_unreachable"
    if not c & SITE_CODES:
        return "current"
    if c & UPSTREAM_CODES:
        return "skip_upstream"
    return "publish"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-notify", action="store_true")
    ap.add_argument("--behind-h", type=float, default=1.0, help="publish when the report is this many hours newer than the site")
    a = ap.parse_args(argv)
    cfg = copy.deepcopy(sc.load_config(a.config))
    cfg["thresholds_h"]["site_behind_report"] = a.behind_h
    findings = sc.evaluate(sc.collect_probes(cfg), cfg)
    decision = decide(findings)
    if decision == "current":
        print(json.dumps({"ok": True, "decision": decision, "message": "site is current"}))
        return 0
    if decision != "publish":
        print(json.dumps({"ok": False, "decision": decision, "codes": sc.codes(findings)}))
        return 2
    step = tf.act_refresh_site(cfg, a.dry_run)
    print(json.dumps({"decision": decision, "step": step}))
    if a.dry_run:
        return 0
    time.sleep(5)
    remaining = sc.evaluate(sc.collect_probes(cfg), cfg)
    remaining_site = [f for f in remaining if f["code"] in SITE_CODES]
    outcome = "fixed" if not remaining_site else "unresolved"
    tf.record_incident({"ts": dt.datetime.now().isoformat(timespec="seconds"), "initial_codes": sc.codes(findings),
                        "remaining_codes": sc.codes(remaining_site), "steps": [step], "outcome": outcome,
                        "matched_signature": None, "source": "ensure_site_current"})
    if outcome != "fixed" and not a.no_notify:
        notifier.process(remaining_site, cfg, extra_note=f"ensure_site_current could not publish: {json.dumps(step)}\n")
    print(json.dumps({"outcome": outcome, "remaining": sc.codes(remaining_site)}))
    return 0 if outcome == "fixed" else 1


if __name__ == "__main__":
    sys.exit(main())
