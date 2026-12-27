"""Sentinel: read-only freshness check that raises an email when the site or its inputs are stale.

Run on an always-on host (the IIS server recommended) every 30-60 minutes. It never changes data.
    python check_freshness.py [--config path] [--no-notify]
Exit 0 = fresh, 1 = findings raised. Writes status.json and heartbeat.json in the state dir.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import notifier  # noqa: E402
import stale_common as sc  # noqa: E402


def last_attempt_note(cfg: dict) -> str:
    """One-line context for alert mails: last site refresh audit record and last triage incident."""
    parts = []
    audit = Path(os.environ.get("LOCALAPPDATA", "")) / "NVLAX" / "SiteSnapshotRefresh" / "refresh-audit.jsonl"
    for label, path in (("Last site refresh attempt", audit), ("Last triage incident", sc.PKG / "incident_kb" / "incidents.jsonl")):
        try:
            line = path.read_text(encoding="utf-8").strip().splitlines()[-1]
            parts.append(f"{label}: {line[:300]}")
        except Exception:  # noqa: BLE001
            continue
    return "\n".join(parts)


def run(cfg: dict, notify: bool = True) -> dict:
    probes = sc.collect_probes(cfg)
    findings = sc.evaluate(probes, cfg)
    state = Path(cfg["state_dir"])
    status = {"checked_epoch": probes["now"], "ok": not findings, "findings": findings,
              "probes": {k: v for k, v in probes.items() if k != "pointer"}}
    (state / "status.json").write_text(json.dumps(status, indent=2), encoding="utf-8")
    (state / "heartbeat.json").write_text(json.dumps({"epoch": time.time()}), encoding="utf-8")
    status["notification"] = notifier.process(findings, cfg, extra_note=last_attempt_note(cfg) if findings else "") if notify else None
    return status


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config")
    ap.add_argument("--no-notify", action="store_true")
    a = ap.parse_args(argv)
    status = run(sc.load_config(a.config), notify=not a.no_notify)
    print(json.dumps({"ok": status["ok"], "findings": status["findings"], "notification": status["notification"]}, indent=2))
    return 0 if status["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
