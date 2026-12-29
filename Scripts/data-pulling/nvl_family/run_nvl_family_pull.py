"""On-demand NVL-family Class TP UPS + ILAS pull.

Per product: run the lean Aqua -ReportConfig for the selected released Class TP, clean the
result to the NVLAX conventions, run the ILAS pull (NVLAX ILAS script, generic _VMIN_ parser),
merge on VISUAL_ID + LOTFROMFS (ILAS_ prefix) and write CSV + zstd Parquet + manifest.

    python run_nvl_family_pull.py --product HX [--vids V1,V2] [--days 30] [--no-ilas] [--no-publish]

Stages are cached in --work-dir; reruns reuse raw.csv unless --force is given.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
AQUA_EXE = r"\\ger.corp.intel.com\ec\proj\ha\stav\DIS_Downloads\AquaHbase\AquaCMDClient\Client\AquaCmdLine.exe"
ILAS_PS1 = REPO / "Scripts" / "parametric-analysis" / "ilas" / "aqua_nvlax_ilas_vmin_analysis.ps1"
PUBLISH_DIR = Path(r"R:\Products\NVL\NVL-AX\Cross product comper")
WORK_ROOT = Path(r"R:\Products\NVL\NVL-AX\Cross product comper\_work")

VID, LOT = "VISUAL_ID", "LOTFROMFS"
ATREF_RE = re.compile(r"^VA-NA-(?P<d>[A-Za-z0-9_]+)-(SICC_TESTER_AT_REF|SICC_SYSTEM_AT_REF|CDYN_AT_REF)(_CLASSHOT)?$")
LEGACY_ATREF_RE = re.compile(r"^VA-NA-SUMMARY-RESULTS\[[A-Za-z0-9_]+::SICC_(SYSTEM|TESTER)_AT_REF\](_CLASSHOT)?$")
ATREF_COMMENT = "AtRef_Parse_Comment"


def log(msg: str) -> None:
    print(f"[{dt.datetime.now():%H:%M:%S}] {msg}", flush=True)


def run_aqua(args: list[str], out_file: Path, log_file: Path, poll: int = 20, max_hours: float = 6) -> None:
    """Run AquaCmdLine, wait for exit; fail on ERROR in log or missing output."""
    err_file = log_file.with_suffix(".err")
    if out_file.exists():
        out_file.unlink()
    with open(log_file, "w") as so, open(err_file, "w") as se:
        p = subprocess.Popen([AQUA_EXE, *args], stdout=so, stderr=se, creationflags=0x08000000)
        t0 = time.time()
        while p.poll() is None:
            if time.time() - t0 > max_hours * 3600:
                p.kill()
                raise TimeoutError(f"Aqua exceeded {max_hours} h")
            time.sleep(poll)
    text = log_file.read_text(errors="replace") + err_file.read_text(errors="replace")
    if "ERROR" in text.upper().replace("ERRORS: 0", "") and not out_file.exists():
        raise RuntimeError(f"Aqua error, see {log_file}:\n{text[-800:]}")
    if not out_file.exists() or out_file.stat().st_size == 0:
        raise RuntimeError(f"Aqua produced no output, see {log_file}:\n{text[-800:]}")


def collapse_atref(text: str):
    """NVLAX rule: '~' joined segments -> first numeric; returns (value, status)."""
    if text is None or (isinstance(text, float) and pd.isna(text)) or str(text).strip() == "":
        return "", "empty"
    segs = [s.strip() for s in str(text).split("~") if s.strip()]
    nums, first, bad = [], None, 0
    for s in segs:
        try:
            v = float(s)
            if v != v or v in (float("inf"), float("-inf")):
                raise ValueError
            nums.append(v)
            first = first if first is not None else s
        except ValueError:
            bad += 1
    if not nums:
        return "", "non_numeric"
    if bad:
        return first, "partial_non_numeric"
    if len(nums) == 1:
        return first, "scalar"
    tol = max(1e-9, abs(nums[0]) * 1e-6)
    return first, "collapsed" if max(abs(n - nums[0]) for n in nums) <= tol else "mixed_segments"


def clean_ups(df: pd.DataFrame, tp: str | None, drop_regex: str) -> tuple[pd.DataFrame, dict]:
    stats: dict = {"raw_rows": len(df), "raw_cols": df.shape[1]}
    drop_re = re.compile(drop_regex)
    df = df[[c for c in df.columns if not drop_re.search(c)]]
    stats["cols_after_drop_flow_blocks"] = df.shape[1]

    empty_legacy = [c for c in df.columns if LEGACY_ATREF_RE.match(c) and df[c].fillna("").str.strip().eq("").all()]
    df = df.drop(columns=empty_legacy + [c for c in df.columns if c.startswith("DS-IN-NA-GSDS_D_S::UPSVFPASSFLOW")])

    # keep units tested at CLASSHOT on the selected TP
    prog = "Program Name_CLASSHOT"
    if tp and prog in df.columns:
        before = len(df)
        df = df[df[prog].fillna("").str.strip().eq(tp)]
        stats["rows_dropped_not_tp"] = before - len(df)
    step = "DevRevStep_CLASSHOT"
    if step in df.columns:
        df = df[df[step].fillna("").str.strip().ne("")]
    # one row per VISUAL_ID + LOTFROMFS, latest CLASSHOT end time
    endc = "LOTS End Date Time_CLASSHOT"
    if endc in df.columns:
        df = df.assign(_e=pd.to_datetime(df[endc], errors="coerce", utc=True)).sort_values("_e").drop(columns="_e")
    before = len(df)
    df = df.drop_duplicates([VID, LOT], keep="last")
    stats["rows_dropped_dupe_vid_lot"] = before - len(df)

    ref = [c for c in df.columns if ATREF_RE.match(c) or LEGACY_ATREF_RE.match(c)]
    comments = [[] for _ in range(len(df))]
    for c in ref:
        col = df[c].tolist()
        out = []
        for i, v in enumerate(col):
            val, st = collapse_atref(v)
            out.append(val)
            if st in ("mixed_segments", "partial_non_numeric", "non_numeric"):
                comments[i].append(f"{st}: {c}")
        df[c] = out
    df[ATREF_COMMENT] = [" | ".join(x) for x in comments]
    stats["atref_columns"] = len(ref)
    stats["atref_flagged_rows"] = sum(1 for x in comments if x)
    return df.reset_index(drop=True), stats


ILAS_REPORT = r"hmarkovi\ILAS_VMIN_DTS"
ILAS_BATCH = 450          # 450 VIDs x 14 chars stays under the ~7000-char command-line guard used by the NVLAX script
ILAS_PARALLEL = 3


def _ilas_batch(i: int, vids: list[str], tp: str, raw_dir: Path) -> Path:
    out = raw_dir / f"ilas_raw_{i:04d}.csv"
    if out.exists() and out.stat().st_size > 0:
        return out
    for attempt in (1, 2):
        try:
            run_aqua(["-aquaserver", "GER", "-reportpath", ILAS_REPORT, "-outputfilename", str(out),
                      "-programNames", tp, "-operations", "6248", "-visualIds", ",".join(vids), "-lotsfromfs"],
                     out, raw_dir / f"ilas_raw_{i:04d}.log")
            return out
        except Exception as e:  # noqa: BLE001
            log(f"ILAS batch {i} attempt {attempt} failed: {str(e)[:200]}")
    raise RuntimeError(f"ILAS batch {i} failed twice")


def run_ilas(tp: str, ups: pd.DataFrame, work: Path, days: int) -> tuple[pd.DataFrame | None, str]:
    import ilas_py
    from concurrent.futures import ThreadPoolExecutor
    raw_dir = work / "ilas_raw"
    raw_dir.mkdir(exist_ok=True)
    vids = sorted(set(ups[VID].str.strip().str.upper()))
    bad = [v for v in vids if not v.isalnum()]  # EFUSE_*-style IDs are rejected by the Aqua visual-ID filter
    if bad:
        log(f"ILAS: skipping {len(bad)} non-alphanumeric VIDs (e.g. {bad[0]})")
        vids = [v for v in vids if v.isalnum()]
    batches = [vids[i:i + ILAS_BATCH] for i in range(0, len(vids), ILAS_BATCH)]
    log(f"ILAS: {len(vids)} VIDs in {len(batches)} batch(es)")
    try:
        with ThreadPoolExecutor(ILAS_PARALLEL) as ex:
            files = list(ex.map(lambda t: _ilas_batch(t[0], t[1], tp, raw_dir), enumerate(batches)))
    except Exception as e:  # noqa: BLE001
        return None, f"ILAS_FAILED: {str(e)[:300]}"
    recs = []
    for f in files:
        raw = pd.read_csv(f, dtype=str, keep_default_na=False, low_memory=False)
        r, _ = ilas_py.parse_stacked(raw)
        recs.append(r)
    rec = pd.concat(recs, ignore_index=True)
    if rec.empty:
        return None, "ILAS_FAILED: no VMIN records parsed"
    summ = ilas_py.build_summary(rec)
    summ.to_csv(work / "ilas_summary.csv", index=False)
    return summ, "OK"


def merge_ilas(ups: pd.DataFrame, il: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    import ilas_py
    il = il.astype(object).rename(columns={"VisualID": VID, "LotFromFs": LOT})
    il[VID] = il[VID].str.strip().str.upper()
    il[LOT] = il[LOT].str.strip()
    data_cols = [c for c in il.columns if c not in (VID, LOT)]
    il = il.rename(columns={c: f"ILAS_{c}" for c in data_cols}).drop_duplicates([VID, LOT])
    key = ups[VID].str.strip().str.upper()
    ups = ups.assign(**{VID: key})
    merged = ups.merge(il, on=[VID, LOT], how="left")
    merged = ilas_py.clear_without_upsvf(merged, [f"ILAS_{c}" for c in data_cols])
    return merged, len(data_cols)


def to_typed(df: pd.DataFrame) -> pd.DataFrame:
    for c in df.columns:
        if c in (VID, LOT) or df[c].dtype != object:
            continue
        s = df[c].replace("", pd.NA)
        n = pd.to_numeric(s, errors="coerce")
        if n.notna().sum() == s.notna().sum():
            df[c] = n
        else:
            df[c] = s.astype("string")
    return df


def family_counts(cols: list[str]) -> dict:
    fam = {"ILAS": 0, "UPM": 0, "SICC": 0, "CDYN": 0, "UPSVF": 0, "DTS": 0, "DLCP": 0, "BIN": 0, "DFF": 0, "other": 0}
    for c in cols:
        u = c.upper()
        if u.startswith("ILAS_"): fam["ILAS"] += 1
        elif "DLCP" in u: fam["DLCP"] += 1
        elif "UPM" in u and "DFF" not in u: fam["UPM"] += 1
        elif u.startswith("DFF"): fam["DFF"] += 1
        elif "SICC" in u: fam["SICC"] += 1
        elif "CDYN" in u: fam["CDYN"] += 1
        elif "UPSVF" in u: fam["UPSVF"] += 1
        elif "DTS" in u: fam["DTS"] += 1
        elif "_BIN" in u: fam["BIN"] += 1
        else: fam["other"] += 1
    return fam


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--product", required=True)
    ap.add_argument("--tp", help="override the TP from products.json")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--vids", help="comma separated VISUAL_IDs (trial runs); replaces the program/date filter")
    ap.add_argument("--max-rows", type=int, default=150000)
    ap.add_argument("--sample", type=int, default=0, help="keep only the first N units after cleaning (trial runs)")
    ap.add_argument("--no-ilas", action="store_true")
    ap.add_argument("--no-publish", action="store_true", help="write to the work dir only")
    ap.add_argument("--force", action="store_true", help="re-run Aqua even if raw.csv exists")
    ap.add_argument("--work-dir")
    a = ap.parse_args()

    prod = json.loads((HERE / "products.json").read_text())["products"][a.product]
    tp = a.tp or prod["tp"]
    cmap = json.loads((HERE / "ups_column_map.json").read_text())
    work = Path(a.work_dir) if a.work_dir else WORK_ROOT / a.product
    work.mkdir(parents=True, exist_ok=True)
    stamp = dt.date.today().strftime("%Y%m%d")

    cfg, raw = work / "ups_config.txt", work / "raw.csv"
    subprocess.run([sys.executable, str(HERE / "build_ups_reportconfig.py"), "--map", str(HERE / "ups_column_map.json"),
                    "--out", str(cfg), "--name", f"NVLFAM_{a.product}", "--format", "Csv"], check=True)

    if a.force or not raw.exists():
        args = ["-aquaserver", "GER", "-ReportConfig", str(cfg), "-outputfilename", str(raw)]
        if a.vids:
            args += ["-visualIds", a.vids]
        else:
            args += ["-programNames", tp, "-lastNDaysTestEnd", str(a.days), "-dataSampling", str(a.max_rows)]
        log(f"Aqua UPS pull {a.product} {tp}")
        run_aqua(args, raw, work / "ups_aqua.log")
    else:
        log(f"reusing {raw}")

    df = pd.read_csv(raw, dtype=str, keep_default_na=False, low_memory=False)
    ups, stats = clean_ups(df, None if a.vids else tp, cmap["post_drop_columns_regex"])
    log(f"UPS cleaned: {stats}")
    if ups.empty:
        raise SystemExit("No units after cleaning")
    if a.sample:
        ups = ups.head(a.sample).reset_index(drop=True)
        log(f"sample: kept {len(ups)} units")

    ilas_status, ilas_cols = "SKIPPED", 0
    if not a.no_ilas:
        log("ILAS pull")
        s, ilas_status = run_ilas(tp, ups, work, a.days)
        if s is not None:
            ups, ilas_cols = merge_ilas(ups, s)
            log(f"ILAS merged: {ilas_cols} columns")
        else:
            log(ilas_status)

    final = to_typed(ups)
    base = f"{a.product}_{tp}_UPS_ILAS_{stamp}"
    dest = work if a.no_publish else PUBLISH_DIR
    dest.mkdir(parents=True, exist_ok=True)
    final.to_csv(dest / f"{base}.csv", index=False)
    final.to_parquet(dest / f"{base}.parquet", engine="pyarrow", compression="zstd", index=False)
    manifest = {
        "product": a.product, "tp": tp, "devrevstep": prod["devrevstep"], "pulled": dt.datetime.now().isoformat(timespec="seconds"),
        "days": a.days, "units": int(len(final)), "columns": int(final.shape[1]), "ilas_status": ilas_status,
        "ilas_columns": ilas_cols, "ilas_units_with_data": int(final.filter(like="ILAS_").notna().any(axis=1).sum()) if ilas_cols else 0,
        "families": family_counts(list(final.columns)), "cleaning": stats, "selection_rule": prod["rule"],
    }
    (dest / f"{base}.manifest.json").write_text(json.dumps(manifest, indent=2))
    (work / "columns.txt").write_text("\n".join(final.columns))
    log(f"wrote {dest / base}.* : {len(final)} units x {final.shape[1]} cols")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
