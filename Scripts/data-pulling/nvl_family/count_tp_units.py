"""Count Class units per released TP for every NVL product from Aqua (authoritative; TRACE find_jobs undercounts).

Builds a minimal report (Session Data: Program Name + LOTS End Date Time at 6248|CLASSHOT), pulls the last N days
per program prefix, and writes tp_units_aqua.csv + products.json candidates.

    python count_tp_units.py [--days 30] [--workers 3]
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import os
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


def pull(prefix: str, days: int, work: Path, cfg: Path, refresh: bool = False) -> pd.DataFrame:
    raw = work / f"count_{prefix}.csv"
    if refresh or not raw.exists():
        log(f"Aqua TP-count query started: {prefix} (last {days} days)")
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


def select_latest_products(products: dict, counts: pd.DataFrame, days: int) -> dict:
    """Apply the documented released-TP rule to fresh Aqua unit counts."""
    updated = copy.deepcopy(products)
    for product, info in updated.items():
        eligible = counts[(counts["prefix"] == info["prefix"]) & counts["released"] &
                  (counts["units"] > 0) & counts["last_end"].notna()].copy()
        if eligible.empty:
            log(f"{product}: no released TP with units in the last {days} days; retaining configured TP")
            continue
        large = eligible[eligible["units"] > 1000]
        pool = large if not large.empty else eligible
        chosen = pool.sort_values(["last_end", "units", "tp"], ascending=[False, False, False]).iloc[0]
        tp = str(chosen["tp"])
        info.update({
            "tp": tp,
            "devrevstep": tp[len(info["prefix"]) + 1:len(info["prefix"]) + 3],
            "units_30d": int(chosen["units"]),
            "last_end": pd.Timestamp(chosen["last_end"]).date().isoformat(),
            "rule": ">1000 units" if not large.empty else "newest TP with units",
        })
        log(f"{product}: selected {tp} ({info['units_30d']} units; last end {info['last_end']}; {info['rule']})")
    return updated


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--refresh", action="store_true", help="re-run Aqua even when cached prefix-count CSVs exist")
    ap.add_argument("--update-products", action="store_true", help="atomically update products.json using the documented released-TP rule")
    a = ap.parse_args()
    work = WORK_ROOT / "_count"
    work.mkdir(parents=True, exist_ok=True)
    cfg = work / "count_config.txt"
    cfg.write_text(build(minimal_map(), "NVLFAM_COUNT", "Csv"), encoding="utf-8", newline="\n")
    prods = json.loads((HERE / "products.json").read_text())["products"]
    prefixes = [p["prefix"] for p in prods.values()]
    with ThreadPoolExecutor(a.workers) as ex:
        parts = list(ex.map(lambda p: pull(p, a.days, work, cfg, a.refresh), prefixes))
    out = pd.concat(parts).sort_values(["prefix", "last_end"], ascending=[True, False])
    out.to_csv(work / "tp_units_aqua.csv", index=False)
    print(out[out.released].groupby("prefix").head(6).to_string(index=False))
    if a.update_products:
        updated = select_latest_products(prods, out, a.days)
        config_path = HERE / "products.json"
        backup = work / f"products_before_update_{dt.datetime.now():%Y%m%d_%H%M%S}.json"
        backup.write_text(config_path.read_text(encoding="utf-8"), encoding="utf-8")
        temp = config_path.with_suffix(".json.tmp")
        temp.write_text(json.dumps({"_comment": json.loads(config_path.read_text(encoding="utf-8"))["_comment"],
                                    "selected_on": dt.date.today().isoformat(), "products": updated}, indent=2) + "\n",
                        encoding="utf-8")
        os.replace(temp, config_path)
        log(f"updated product selections; prior config backed up to {backup}")


if __name__ == "__main__":
    main()
