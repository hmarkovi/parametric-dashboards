"""Triage + safe auto-fix for a stale NVLAX report / site, following triage_flowchart.mmd.

    python triage_and_fix.py [--config path] [--dry-run] [--no-notify] [--allow-pull]

Whitelisted actions only (everything else is reported as needs_human):
  rebuild_report   build_daily_report.py --root <output_dir>            (only when the daily pull is fresh)
  refresh_site     refresh_snapshot.py --poll-once  (dry-run first, never --force)
  stage_and_refresh  stage_complete_store.py into a NEW folder, then refresh_snapshot.py --store <it>
                     (only for reason parquet_row_shrink_gate: the R: store holds NVLAX only, the site is complete)
  rerun_daily_pull the 5AM wrapper script (off unless --allow-pull; needs the signed-in user session)
Never used: --force, manual copies into the site share, release deletion, task or IIS changes.
Each run is appended to incident_kb/incidents.jsonl and verified by re-probing (max N attempts).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import notifier  # noqa: E402
import stale_common as sc  # noqa: E402

KB = sc.PKG / "incident_kb"
TOOLS_SITE = sc.REPO / "NVLAX_Parametric" / "08_django_site" / "tools"
REFRESH = TOOLS_SITE / "refresh_snapshot.py"
STAGE = TOOLS_SITE / "stage_complete_store.py"
BUILD = sc.REPO / "Scripts" / "parametric-analysis" / "parametric-tabs" / "build_daily_report.py"
DAILY_PULL = sc.REPO / "NVLAX_Parametric" / "01_daily_pull_ups_ilas" / "run_nvlax62a0h25_daily_full_analysis.ps1"


def run(cmd: list[str], timeout: int) -> dict:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return {"rc": r.returncode, "out": r.stdout[-4000:], "err": r.stderr[-2000:]}
    except subprocess.TimeoutExpired:
        return {"rc": -9, "out": "", "err": f"timeout after {timeout}s"}


def last_json(text: str) -> dict:
    for line in reversed(text.strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                continue
    return {}


def refresh(cfg: dict, dry: bool, store: Path | None = None) -> dict:
    cmd = [cfg["python"], str(REFRESH), "--poll-once"]
    if dry:
        cmd.append("--dry-run")
    if store:
        cmd += ["--store", str(store)]
    res = run(cmd, 3600)
    # refresh_snapshot prints success JSON to stdout but BLOCKED JSON to stderr (exit 2): read both.
    parsed = last_json(res["out"]) or last_json(res["err"])
    if not parsed:
        parsed = {"status": "no_result", "reason": f"refresh_no_json_rc{res['rc']}"}
    return {**parsed, "rc": res["rc"], "stderr": res["err"][-300:]}


def stage_store(cfg: dict) -> Path:
    """Complete store = live release partitions + latest aggregate upserted. Always a NEW folder."""
    pointer = sc.read_json(Path(cfg["site_data"]) / "CURRENT.json") or {}
    src = Path(cfg["site_data"]) / "releases" / str(pointer.get("release"))
    aggs = sorted((Path(cfg["output_dir"]) / "By-Class-TP-final_ALL").glob("Vmin_ByClassTP_ALL_????????.csv"))
    unit_store = Path(cfg["output_dir"]) / "Parquet_store_full"  # the nightly build keeps this instead of a merged CSV
    if (unit_store / "parquet").is_dir():
        aggs = [unit_store]
    if not (src / "parquet").is_dir() or not aggs:
        raise RuntimeError("no live release partitions or no aggregate (per-unit store or CSV) to stage from")
    base = Path(cfg["state_dir"]) / "staged"
    dest = base / f"store_{dt.datetime.now():%Y%m%d_%H%M%S}"
    res = run([cfg["python"], str(STAGE), "--aggregate", str(aggs[-1]), "--source-store", str(src), "--staged-store", str(dest)], 7200)
    if res["rc"] != 0:
        raise RuntimeError(f"stage_complete_store failed rc={res['rc']}: {res['err'] or res['out'][-300:]}")
    for old in sorted(base.glob("store_*"))[:-2]:
        shutil.rmtree(old, ignore_errors=True)
    return dest


def act_refresh_site(cfg: dict, dry_run: bool) -> dict:
    probe = refresh(cfg, dry=True)
    reason = probe.get("reason") or probe.get("status")
    step = {"action": "refresh_site", "dry_probe": reason}
    if probe.get("status") == "dry-run-ready":
        if dry_run:
            return {**step, "result": "would_publish"}
        live = refresh(cfg, dry=False)
        return {**step, "result": live.get("status", "unknown"), "release": live.get("release")}
    if reason == "parquet_row_shrink_gate":
        if dry_run:
            return {**step, "result": "would_stage_and_refresh"}
        staged = stage_store(cfg)
        dry2 = refresh(cfg, dry=True, store=staged)
        if dry2.get("status") != "dry-run-ready":
            return {**step, "action": "stage_and_refresh", "result": "needs_human", "reason": dry2.get("reason") or dry2.get("status")}
        live = refresh(cfg, dry=False, store=staged)
        return {**step, "action": "stage_and_refresh", "result": live.get("status", "unknown"), "release": live.get("release")}
    return {**step, "result": "needs_human", "reason": reason}


def plan_and_act(findings: list[dict], probes: dict, cfg: dict, dry_run: bool, allow_pull: bool) -> dict:
    c = set(sc.codes(findings))
    if c & {"SITE_SHARE_UNREACHABLE", "OUTPUT_SHARE_UNREACHABLE", "PUBLISHED_UNREACHABLE", "SITE_POINTER_UNREADABLE"}:
        return {"action": "none", "result": "needs_human", "reason": "share_or_pointer_unreachable"}
    if "PULL_STALE" in c:
        if not allow_pull:
            return {"action": "rerun_daily_pull", "result": "needs_human", "reason": "daily_pull_stale (rerun needs --allow-pull and the signed-in session)"}
        if dry_run:
            return {"action": "rerun_daily_pull", "result": "would_run"}
        res = run(["pwsh.exe", "-NoProfile", "-File", str(DAILY_PULL)], 3 * 3600)
        return {"action": "rerun_daily_pull", "result": "ok" if res["rc"] == 0 else "failed", "rc": res["rc"]}
    if c & {"REPORT_STALE", "PET_STALE"}:
        if dry_run:
            return {"action": "rebuild_report", "result": "would_run"}
        res = run([cfg["python"], str(BUILD), "--root", cfg["output_dir"]], 3600)
        return {"action": "rebuild_report", "result": "ok" if res["rc"] == 0 else "failed", "rc": res["rc"], "err": res["err"][-300:]}
    if c & {"SITE_STALE", "SITE_BEHIND_REPORT"}:
        return act_refresh_site(cfg, dry_run)
    return {"action": "none", "result": "needs_human", "reason": "no whitelisted action"}


def known_cause(codes_: list[str], steps: list[dict]) -> dict | None:
    try:
        sigs = json.loads((KB / "signatures.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    reasons = {r for s in steps for r in (s.get("reason"), s.get("dry_probe")) if r}
    for sig in sigs:
        if sig.get("reason") in reasons:
            return sig
    return None


def record_incident(entry: dict) -> None:
    KB.mkdir(exist_ok=True)
    with (KB / "incidents.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config")
    ap.add_argument("--dry-run", action="store_true", help="plan only; change nothing")
    ap.add_argument("--no-notify", action="store_true")
    ap.add_argument("--allow-pull", action="store_true")
    a = ap.parse_args(argv)
    cfg = sc.load_config(a.config)
    probes = sc.collect_probes(cfg)
    findings = sc.evaluate(probes, cfg)
    if not findings:
        print(json.dumps({"ok": True, "message": "fresh; nothing to do"}))
        if not a.no_notify:
            notifier.process([], cfg)
        return 0
    initial = sc.codes(findings)
    steps: list[dict] = []
    for _ in range(int(cfg["max_fix_attempts"])):
        step = plan_and_act(findings, probes, cfg, a.dry_run, a.allow_pull)
        steps.append(step)
        print(json.dumps(step))
        if a.dry_run or step["result"] in ("needs_human", "failed"):
            break
        time.sleep(5)
        probes = sc.collect_probes(cfg)
        findings = sc.evaluate(probes, cfg)
        if not findings:
            break
    outcome = "dry_run" if a.dry_run else ("fixed" if not findings else "unresolved")
    sig = known_cause(initial, steps)
    entry = {"ts": dt.datetime.now().isoformat(timespec="seconds"), "source": "triage", "initial_codes": initial,
             "remaining_codes": sc.codes(findings), "steps": steps, "outcome": outcome,
             "matched_signature": sig.get("id") if sig else None}
    if outcome == "unresolved" and not sig:
        note_unknown = "UNKNOWN CAUSE: no known signature matched; this needs a human and a new signature.\n"
    else:
        note_unknown = ""
    if not a.dry_run:
        record_incident(entry)
    note = note_unknown + f"Auto-triage outcome: {outcome}\nSteps: {json.dumps(steps)}\n"
    if sig:
        note += f"Known pattern {sig['id']}: {sig.get('cause')}\nSuggested fix: {sig.get('fix')}\n"
    if not a.no_notify and not a.dry_run:
        notifier.process(findings, cfg, extra_note=note)
    print(json.dumps(entry, indent=2))
    return 0 if outcome in ("fixed", "dry_run") else 1


if __name__ == "__main__":
    sys.exit(main())

# IMPLEMENTATION-TAG: TRIAGE-STORE-CONSUMER; STATUS: DONE-UNVALIDATED; SNAPSHOT: store-flow-20261223
