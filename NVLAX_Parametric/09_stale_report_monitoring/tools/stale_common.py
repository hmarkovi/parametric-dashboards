"""Shared config, freshness probes and finding evaluation for the NVLAX stale-report monitor.

Probes are read-only. Every probe reports an age in hours (or None + a detail when the source cannot
be reached) so a stale report is detected by what the user sees (the site pointer) and not only by
what the pull task reports.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
REPO = PKG.parent.parent

DEFAULT_CONFIG: dict = {
    "site_data": r"\\HAGWWW1306.ger.corp.intel.com\binsplit-parametric$\data-selfservice-20261215",
    "site_url": "https://binsplit-parametric.intel.com/",
    "output_dir": r"R:\Products\NVL\NVL-AX\Weekly data pull",
    "published_dir": r"R:\Products\NVL\NVL-AX\Parametric tools automation\Published",
    "python": r"C:\Users\hmarkovi\AppData\Local\Programs\Python\Python312\python.exe",
    "thresholds_h": {
        "pull_max_age": 30,
        "report_max_age": 30,
        "pet_max_age": 30,
        "site_max_age": 30,
        "site_behind_report": 6,
    },
    "notify": {
        "smtp_host": "",
        "smtp_port": 25,
        "mail_from": "",
        "mail_to": [],
        "reminder_hours": 6,
        "outlook_fallback": True,
    },
    "state_dir": "",
    "max_fix_attempts": 2,
}


def deep_merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def load_config(path: str | Path | None = None) -> dict:
    cfg_path = Path(path) if path else PKG / "config" / "stale_monitor.config.json"
    cfg = dict(DEFAULT_CONFIG)
    if cfg_path.is_file():
        cfg = deep_merge(cfg, json.loads(cfg_path.read_text(encoding="utf-8-sig")))
    if not cfg.get("state_dir"):
        base = os.environ.get("LOCALAPPDATA") or str(Path.home())
        cfg["state_dir"] = str(Path(base) / "NVLAX" / "StaleMonitor")
    Path(cfg["state_dir"]).mkdir(parents=True, exist_ok=True)
    return cfg


def read_json(path: Path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001
        return None


def age_h(epoch: float | None, now: float) -> float | None:
    return None if epoch is None else round((now - epoch) / 3600, 2)


def mtime(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def parse_local_iso(text: str | None) -> float | None:
    if not text:
        return None
    try:
        return dt.datetime.fromisoformat(text).timestamp()
    except ValueError:
        return None


def latest_pull_file(output_dir: Path) -> Path | None:
    try:
        files = [p for p in output_dir.iterdir() if re.fullmatch(r"Vmin_\d{8}\.csv", p.name)]
    except OSError:
        return None
    return max(files, key=lambda p: p.name, default=None)


def collect_probes(cfg: dict, now: float | None = None) -> dict:
    """Return raw measurements. Missing sources are None so evaluate() can name the unreachable share."""
    now = time.time() if now is None else now
    site = Path(cfg["site_data"])
    out_dir = Path(cfg["output_dir"])
    pub = Path(cfg["published_dir"])
    pointer = read_json(site / "CURRENT.json")
    pull = latest_pull_file(out_dir)
    report_m = mtime(pub / "NVLAX_Parametric_Tracking_LATEST.html")
    pet_m = mtime(pub / "PET_SICC_LATEST.html")
    built = parse_local_iso((pointer or {}).get("built"))
    return {
        "now": now,
        "site_reachable": site.exists(),
        "output_reachable": out_dir.exists(),
        "published_reachable": pub.exists(),
        "pointer": pointer,
        "site_release": (pointer or {}).get("release"),
        "site_rows": (pointer or {}).get("rows"),
        "site_built_age_h": age_h(built, now),
        "pull_file": pull.name if pull else None,
        "pull_age_h": age_h(mtime(pull), now) if pull else None,
        "report_age_h": age_h(report_m, now),
        "pet_age_h": age_h(pet_m, now),
        "site_behind_report_h": None if built is None or report_m is None else round((report_m - built) / 3600, 2),
    }


def finding(code: str, severity: str, detail: str) -> dict:
    return {"code": code, "severity": severity, "detail": detail}


def evaluate(probes: dict, cfg: dict) -> list[dict]:
    t = cfg["thresholds_h"]
    out: list[dict] = []
    if not probes["site_reachable"]:
        out.append(finding("SITE_SHARE_UNREACHABLE", "critical", "site data share cannot be read"))
    elif probes["pointer"] is None:
        out.append(finding("SITE_POINTER_UNREADABLE", "critical", "CURRENT.json missing or unreadable"))
    elif probes["site_built_age_h"] is not None and probes["site_built_age_h"] > t["site_max_age"]:
        out.append(finding("SITE_STALE", "critical",
                           f"site serves release {probes['site_release']} built {probes['site_built_age_h']} h ago "
                           f"(limit {t['site_max_age']} h)"))
    if probes["pointer"] is not None and probes["site_behind_report_h"] is not None and probes["site_behind_report_h"] > t["site_behind_report"]:
        out.append(finding("SITE_BEHIND_REPORT", "warning",
                           f"published report is {probes['site_behind_report_h']} h newer than the site release"))
    if not probes["published_reachable"]:
        out.append(finding("PUBLISHED_UNREACHABLE", "critical", "Published folder cannot be read"))
    else:
        if probes["report_age_h"] is None or probes["report_age_h"] > t["report_max_age"]:
            out.append(finding("REPORT_STALE", "critical", f"report age {probes['report_age_h']} h (limit {t['report_max_age']} h)"))
        if probes["pet_age_h"] is None or probes["pet_age_h"] > t["pet_max_age"]:
            out.append(finding("PET_STALE", "warning", f"PET SICC age {probes['pet_age_h']} h (limit {t['pet_max_age']} h)"))
    if not probes["output_reachable"]:
        out.append(finding("OUTPUT_SHARE_UNREACHABLE", "critical", "Weekly data pull folder cannot be read"))
    elif probes["pull_age_h"] is None or probes["pull_age_h"] > t["pull_max_age"]:
        out.append(finding("PULL_STALE", "critical", f"latest pull {probes['pull_file']} age {probes['pull_age_h']} h (limit {t['pull_max_age']} h)"))
    return out


def codes(findings: list[dict]) -> list[str]:
    return sorted({f["code"] for f in findings})
