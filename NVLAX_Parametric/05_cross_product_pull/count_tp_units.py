"""Count Class units per released TP for every NVL product from Aqua (authoritative; TRACE find_jobs undercounts).

Builds a minimal report (Session Data: Program Name + LOTS End Date Time at 6248|CLASSHOT), pulls the last N days
per program prefix, and writes tp_units_aqua.csv + products.json candidates.

    python count_tp_units.py [--days 30] [--workers 3]
"""
from __future__ import annotations

import argparse
import copy
import json
import subprocess
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

from build_ups_reportconfig import build
from run_nvl_family_pull import AQUA_EXE, WORK_ROOT, run_aqua, log

HERE = Path(__file__).resolve().parent
KEEP = {"Program Name", "LOTS End Date Time"}
RELEASED = re.compile(r"^NVL\w{12}S6\d{2}$")


def minimal_map() -> dict:
    m = copy.deepcopy(json.loads((HERE / "ups_column_map.json").read_text()))
    groups = []
    for g in m["groups"]:
        if g["name"] != "Session Data":
            continue
        g["tests"] = [t for t in g["tests"] if t["name"] in KEEP]
        for t in g["tests"]:
            t["ops"] = ["6248|CLASSHOT"]
        groups.append(g)
    m["groups"] = groups
    m["post_processing"] = ""
    return m


def pull(prefix: str, days: int, work: Path, cfg: Path) -> pd.DataFrame:
    raw = work / f"count_{prefix}.csv"
    if not raw.exists():
        run_aqua(["-aquaserver", "GER", "-ReportConfig", str(cfg), "-outputfilename", str(raw),
                  "-programNames", prefix + "*", "-lastNDaysTestEnd", str(days)], raw, work / f"count_{prefix}.log")
    d = pd.read_csv(raw, dtype=str, keep_default_na=False)
    pc, ec = "Program Name_CLASSHOT", "LOTS End Date Time_CLASSHOT"
    d = d[d[pc].ne("")]
    d["end"] = pd.to_datetime(d[ec], errors="coerce", utc=True)
    g = d.groupby(pc).agg(units=("VISUAL_ID", "nunique"), lots=("LOTFROMFS", "nunique"), last_end=("end", "max")).reset_index()
    g = g.rename(columns={pc: "tp"})
    g["prefix"] = prefix
    g["released"] = g.tp.map(lambda x: len(x) == 19 and bool(RELEASED.match(x)))
    log(f"{prefix}: {len(d)} rows, {len(g)} programs")
    return g


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args()
    work = WORK_ROOT / "_count"
    work.mkdir(parents=True, exist_ok=True)
    cfg = work / "count_config.txt"
    cfg.write_text(build(minimal_map(), "NVLFAM_COUNT", "Csv"), encoding="utf-8", newline="\n")
    prods = json.loads((HERE / "products.json").read_text())["products"]
    prefixes = [p["prefix"] for p in prods.values()]
    with ThreadPoolExecutor(a.workers) as ex:
        parts = list(ex.map(lambda p: pull(p, a.days, work, cfg), prefixes))
    out = pd.concat(parts).sort_values(["prefix", "last_end"], ascending=[True, False])
    out.to_csv(work / "tp_units_aqua.csv", index=False)
    print(out[out.released].groupby("prefix").head(6).to_string(index=False))


if __name__ == "__main__":
    main()
