"""Partial TP characterization rows for the cross-product TPs (NVLHX, NVLP, NVLS).

There are no "TP Build Reports" release mails for these products, so a row is built from what is reachable:
  * the cross-product pull (Cross product comper: manifest + parquet) -> TP name, stepping, first/last Class unit date
  * the I-drive fuse release folders (I:\\fuse\\release\\NVL\\<product>) -> best-matching fuse folder (stepping + folder date)
  * Atlas (Databricks) -> milestone of the stepping that was reached (actual, else trend, date <= last unit date)
Rows are upserted into TP_characterization.csv/.parquet next to the NVLAX rows (existing rows are untouched).
Release date = first Class unit of the 30-day pull, so it is an upper bound of the real release date.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_tp_characterization as btc  # noqa: E402

CROSS_DIR = Path(r"R:\Products\NVL\NVL-AX\Cross product comper")
FUSE_ROOT = Path(r"I:\fuse\release\NVL")
# product key -> (fuse folder, fuse name prefix, Atlas project)
PRODUCTS = {
    "HX": ("NVL_HX", "NVL_HX_", "Nova Lake HX Product"),
    "P": ("NVL_P", "NVL_P_", "Nova Lake P (B0) Product"),
    "S8C": ("NVL_S_8C", "NVL_S_8C_", "Nova Lake S 8C Product"),
    "S16C": ("NVL_S_16C", "NVL_S_16C_", "Nova Lake S 16C Product"),
    "S28C": ("NVL_S_28C", "NVL_S_28C_", "Nova Lake S 28C Product"),
    "S28C_bLLC": ("NVL_S_28C_BLLC", "NVL_S_28C_BLLC_", "Nova Lake S 28C BLLC Product"),
    "S52C_bLLC": ("NVL_S_52C_BLLC", "NVL_S_52C_BLLC_", "Nova Lake S 52C BLLC Product"),
}
# Atlas milestone -> short label (same wording as the mail based rows where possible)
MS_LABEL = {"Class Power On": "ClassPO", "PO Start": "PO", "ES1": "EVS1", "ES2": "EVS2", "QS": "QS", "PRQ": "PRQ"}
MS_ORDER = ["Class Power On", "PO Start", "ES1", "ES2", "QS", "PRQ"]
DATE_COL = "LOTS End Date Time_CLASSHOT"


def class_dates(parquet: Path) -> tuple[dt.date, dt.date, int]:
    t = pd.read_parquet(parquet, columns=[DATE_COL])
    d = pd.to_datetime(t[DATE_COL].astype(str).str[:19], errors="coerce").dropna()
    return d.min().date(), d.max().date(), int(len(t))


def fuse_candidates(prefix: str, folder: str) -> pd.DataFrame:
    root = FUSE_ROOT / folder
    rows = []
    for e in os.scandir(root):
        if not e.is_dir() or not e.name.upper().startswith(prefix.upper()):
            continue
        m = re.search(r"_([A-C])(x|\d)_", e.name, re.I)
        if not m or not re.search(r"\d{2}WW\d{2}", e.name):
            continue
        rows.append({"fuse_folder": e.name, "letter": m.group(1).upper(), "digit": m.group(2).lower(),
                     "folder_date": dt.datetime.fromtimestamp(e.stat().st_mtime).date()})
    return pd.DataFrame(rows)


def pick_fuse(cands: pd.DataFrame, stepping: str, first_seen: dt.date) -> str:
    if cands.empty:
        return ""
    c = cands[(cands["letter"] == stepping[0]) & (cands["digit"].isin(["x", stepping[1]]))]
    if c.empty:
        return ""
    before = c[c["folder_date"] <= first_seen]
    pick = before.sort_values("folder_date").iloc[-1] if len(before) else c.sort_values("folder_date").iloc[0]
    return pick["fuse_folder"]


def reached_milestone(atlas: dict, stepping: str, last_seen: dt.date) -> dict:
    best = None
    for ms in MS_ORDER:
        d = atlas.get(f"[{stepping}] {ms}")
        if not d:
            continue
        for basis, col in (("actual", "actual__finish__wwyy"), ("trend", "trend__wwyy")):
            ww, date = btc.parse_wwyy(d.get(col))
            if date and date <= last_seen:
                if best is None or date >= best["date"]:
                    best = {"ms": ms, "ww": ww, "date": date, "basis": basis}
                break
    return best or {}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cross-dir", default=str(CROSS_DIR))
    ap.add_argument("--out-dir", default=str(btc.DEFAULT_OUT_DIR))
    ap.add_argument("--env", default=str(btc.REPO_ROOT / ".env"))
    ap.add_argument("--near-weeks", type=float, default=4.0)
    ap.add_argument("--no-atlas", action="store_true")
    a = ap.parse_args(argv)

    env = btc.load_env(Path(a.env))
    atlas_cache: dict[str, dict] = {}
    rows = []
    for key, (folder, prefix, project) in PRODUCTS.items():
        # newest pull of the product (file names: <key>_<TP>_UPS_ILAS_<yyyymmdd>)
        mans = sorted(Path(a.cross_dir).glob(f"{key}_NVL*_UPS_ILAS_*.manifest.json"), key=lambda p: p.stat().st_mtime)
        if not mans:
            print(f"[{key}] no cross-product pull")
            continue
        man = json.loads(mans[-1].read_text(encoding="utf-8"))
        tp, stepping = man["tp"], man.get("devrevstep", "")
        pq = mans[-1].with_suffix("").with_suffix(".parquet")
        first, last, n = class_dates(pq)
        try:
            cands = fuse_candidates(prefix, folder)
        except OSError as e:
            print(f"[{key}] fuse folder not readable: {e}")
            cands = pd.DataFrame()
        fuse_folder = pick_fuse(cands, stepping, first) if stepping else ""
        row = {"tp": tp, "tp_key": tp[:14], "tp_key_s": tp[:17], "release_date": first.isoformat(),
               "release_mail_subject": "", "built_date": "", "product": key, "stepping": stepping,
               "milestone": "", "fuse_folder": (fuse_folder + " (est.)") if fuse_folder else "",
               "units_in_pull": n,
               "changes_summary": "Partial row: no release mail. Release date = first Class unit in the 30-day pull "
                                  "(upper bound); fuse folder = nearest earlier release of the stepping (estimate); "
                                  "milestone = latest Atlas milestone of the stepping reached by the last unit date."}
        if not a.no_atlas:
            try:
                if project not in atlas_cache:
                    atlas_cache[project] = btc.atlas_milestones(env, project)
                hit = reached_milestone(atlas_cache[project], stepping, last)
                if hit:
                    row["milestone"] = MS_LABEL[hit["ms"]]
                    row["atlas_milestone"] = f"[{stepping}] {hit['ms']}"
                    row["atlas_date"] = hit["date"].isoformat()
                    wk = round((hit["date"] - first).days / 7, 1)
                    row["weeks_release_to_atlas"] = wk
                    row["milestone_near"] = abs(wk) <= a.near_weeks
                else:
                    row["atlas_milestone"] = f"[{stepping}] none reached"
            except Exception as e:  # Atlas must never block the table
                print(f"[{key}] Atlas failed: {e}")
        rows.append(row)
        print(f"[{key}] {tp} step={stepping} first={first} last={last} fuse={fuse_folder or '-'} ms={row['milestone'] or '-'}")

    new = pd.DataFrame(rows)
    if new.empty:
        return 0
    merged = btc.upsert(new, Path(a.out_dir))
    out = Path(a.out_dir)
    tmp = out / "TP_characterization.csv.tmp"
    merged.to_csv(tmp, index=False, encoding="utf-8-sig")
    os.replace(tmp, out / "TP_characterization.csv")
    tmp_p = out / "TP_characterization.parquet.tmp"
    merged.astype(str).to_parquet(tmp_p, index=False)
    os.replace(tmp_p, out / "TP_characterization.parquet")
    print(f"[out] {len(merged)} TPs -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
