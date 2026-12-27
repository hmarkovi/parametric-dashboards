"""NVLAX Sort CDYN data layer: configuration, curation and the incremental Sort store.

Store layout (all under paths.sort_store of sort_cdyn_config.json):
    parquet/dielet=<U2|U4|U5>/week=<YYYY-Www>/data.parquet   one row per die (latest valid Sort run), wide
    ledger.json                                              ingest ledger, curation log, drift findings, freshness
    config_snapshot_<n>.json                                 copy of the config version used for the last ingest

Row schema (meta columns, then one float column per CDYN token = token core name, e.g. CAL_PTH_LC_V1_PP_CDYN_CORE0):
    DIELET DIE_KEY VISUAL_ID SORT_LOT SORT_WAFER SORT_X SORT_Y PROGRAM DEVREVSTEP SORT_END SORT_WEEK TESTER FACILITY
    FUNC_BIN REACHED_CLASS SOURCE SOURCE_REF INGESTED_UTC

Sources are adapters that return a delta DataFrame in that schema; `merge_delta` is the single writer:
    class_store   - local per-unit Parquet store of the weekly Class pull (units that reached Class; full history)
    trace         - TRACE Sort jobs (all Sort material, recent window); see sort_cdyn_trace_adapter.py
    aqua_sort     - Aqua Sort report (all Sort material); adapter pending an exported Sort ReportConfig

CLI:  python sort_cdyn_store.py ingest-class-store [--full]   |   status   |   verify
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import re
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
CONFIG_PATH = HERE / "sort_cdyn_config.json"
META = ["DIELET", "DIE_KEY", "VISUAL_ID", "SORT_LOT", "SORT_WAFER", "SORT_X", "SORT_Y", "PROGRAM", "DEVREVSTEP",
        "SORT_END", "SORT_WEEK", "TESTER", "FACILITY", "FUNC_BIN", "REACHED_CLASS", "SOURCE", "SOURCE_REF",
        "INGESTED_UTC"]
LEDGER_SCHEMA = 1
_NUM_RX = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][-+]?\d+)?")
CDYN_COL_RX = re.compile(r"^PTH_POWER_[A-Z0-9]+::POWER_X_(?P<core>.+?)_SORT_U1\.(?P<d>U\d)$")


# ---- configuration -------------------------------------------------------------------------------------------
def load_config(path: Path | str | None = None) -> dict:
    cfg = json.loads(Path(path or CONFIG_PATH).read_text(encoding="utf-8"))
    for rule in cfg["token_rules"]:
        rule["_rx"] = re.compile(rule["regex"])
    cfg["_prefix_rx"] = re.compile(cfg["token_prefix_regex"])
    return cfg


def sort_store_root(cfg: dict) -> Path:
    return Path(cfg["paths"]["sort_store"])


# ---- token catalogue -----------------------------------------------------------------------------------------
def token_core(column: str, cfg: dict) -> tuple[str, str] | None:
    """(core name without SCREEN_x_BEGIN prefix, dielet) of a Sort CDYN column of the Class store, else None."""
    m = CDYN_COL_RX.match(column)
    if not m or "CDYN" not in m.group("core").upper():
        return None
    return cfg["_prefix_rx"].sub("", m.group("core")), m.group("d")


def parse_token(core: str, dielet: str, cfg: dict) -> dict | None:
    """Token attributes {dielet, domain, v, var, sub, inst, logical} or None when no rule matches."""
    for rule in cfg["token_rules"]:
        if rule["dielet"] != dielet:
            continue
        m = rule["_rx"].match(core)
        if not m:
            continue
        g = m.groupdict()
        sub = g.get("sub") or rule.get("sub") or ""
        inst = g.get("inst") or rule.get("inst") or ""
        var = g.get("var") or ""
        # logical token: the LC and OG variants of one measurement share it (they must be equal)
        logical = f"{rule['domain']}|{sub}|{g['v']}|{inst}"
        return {"dielet": dielet, "domain": rule["domain"], "v": g["v"], "var": var, "sub": sub, "inst": inst,
                "logical": logical, "core": core}
    return None


def build_catalog(columns: list[str], dielet: str, cfg: dict) -> tuple[pd.DataFrame, list[str]]:
    """(catalog of mapped tokens, list of unmapped CDYN token cores) for the store columns of one dielet."""
    rows, unmapped = [], []
    for c in columns:
        if c in META:
            continue
        info = parse_token(c, dielet, cfg)
        if info:
            rows.append(info)
        else:
            unmapped.append(c)
    return pd.DataFrame(rows), unmapped


# ---- curation ------------------------------------------------------------------------------------------------
def collapse_value(value) -> float:
    """Numeric value of a cell; '~'-joined / ';'-joined repeats collapse to their median."""
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return np.nan
    if isinstance(value, (int, float, np.integer, np.floating)):
        return float(value)
    text = str(value).strip()
    if not text:
        return np.nan
    vals = []
    for part in re.split(r"[~;,|]+", text):
        m = _NUM_RX.search(part.strip())
        if m:
            vals.append(float(m.group(0)))
    return float(np.median(vals)) if vals else np.nan


def collapse_series(s: pd.Series) -> tuple[pd.Series, int]:
    """(numeric series, number of cells that needed a repeat-collapse)."""
    if pd.api.types.is_float_dtype(s) or pd.api.types.is_integer_dtype(s):
        return s.astype("float64"), 0
    repeats = int(s.astype("string").str.contains(r"[~;|]", regex=True, na=False).sum())
    return s.map(collapse_value).astype("float64"), repeats


def _clean_text(s: pd.Series) -> pd.Series:
    out = s.astype("string").str.strip()
    return out.where(out.notna() & (out != "") & (out.str.lower() != "nan"), pd.NA)


def _clean_coord(s: pd.Series) -> pd.Series:
    num = pd.to_numeric(s, errors="coerce")
    txt = num.round().astype("Int64").astype("string")
    return txt.where(num.notna(), _clean_text(s))


def iso_week(ts: pd.Series) -> pd.Series:
    iso = ts.dt.isocalendar()
    wk = iso["year"].astype("Int64").astype("string") + "-W" + iso["week"].astype("Int64").astype("string").str.zfill(2)
    return wk.where(ts.notna(), pd.NA)


def curate(raw: pd.DataFrame, dielet: str, cfg: dict, source: str, source_ref: str,
           reached_class: bool, log: dict) -> pd.DataFrame:
    """Normalise one raw frame (already restricted to the dielet's programs) to the store schema.
    `raw` must carry the meta columns under their short names (program, end, devrev, lot, wafer, x, y, ...) and the
    token columns named by their token core. Exclusions are counted into `log`."""
    out = pd.DataFrame(index=raw.index)
    out["DIELET"] = dielet
    out["VISUAL_ID"] = _clean_text(raw["visual_id"]) if "visual_id" in raw else pd.NA
    out["SORT_LOT"] = _clean_text(raw["lot"]) if "lot" in raw else pd.NA
    out["SORT_WAFER"] = _clean_coord(raw["wafer"]) if "wafer" in raw else pd.NA
    out["SORT_X"] = _clean_coord(raw["x"]) if "x" in raw else pd.NA
    out["SORT_Y"] = _clean_coord(raw["y"]) if "y" in raw else pd.NA
    out["PROGRAM"] = _clean_text(raw["program"]).str.upper()
    out["DEVREVSTEP"] = _clean_text(raw["devrev"]) if "devrev" in raw else pd.NA
    out["SORT_END"] = pd.to_datetime(raw["end"], errors="coerce", utc=True)
    out["SORT_WEEK"] = iso_week(out["SORT_END"])
    out["TESTER"] = _clean_text(raw["tester"]) if "tester" in raw else pd.NA
    out["FACILITY"] = _clean_text(raw["facility"]) if "facility" in raw else pd.NA
    out["FUNC_BIN"] = pd.to_numeric(raw["func_bin"], errors="coerce").astype("Int64") if "func_bin" in raw else pd.NA
    out["REACHED_CLASS"] = bool(reached_class)
    out["SOURCE"] = source
    out["SOURCE_REF"] = source_ref

    has_die = out[["SORT_LOT", "SORT_WAFER", "SORT_X", "SORT_Y"]].notna().all(axis=1)
    die_key = (dielet + "|" + out["SORT_LOT"].fillna("") + "|" + out["SORT_WAFER"].fillna("") + "|"
               + out["SORT_X"].fillna("") + "|" + out["SORT_Y"].fillna(""))
    out["DIE_KEY"] = die_key.where(has_die, dielet + "|V:" + out["VISUAL_ID"].fillna(""))
    log["rows_no_die_identity"] = log.get("rows_no_die_identity", 0) + int((~has_die).sum())

    tok_cols = [c for c in raw.columns if c not in {"visual_id", "lot", "wafer", "x", "y", "program", "end", "devrev",
                                                   "tester", "facility", "func_bin", "end_ww"}]
    vmin = float(cfg["curation"]["min_valid_value"])
    for c in tok_cols:
        vals, repeats = collapse_series(raw[c])
        bad = vals.notna() & ((vals <= vmin) | ~np.isfinite(vals))
        log["repeat_collapsed_cells"] = log.get("repeat_collapsed_cells", 0) + repeats
        log["nonpositive_or_nonfinite_cells"] = log.get("nonpositive_or_nonfinite_cells", 0) + int(bad.sum())
        out[c] = vals.where(~bad)
    out["INGESTED_UTC"] = pd.Timestamp.now(tz="UTC").floor("s")

    keep = out["SORT_END"].notna() & out["PROGRAM"].notna()
    log["rows_no_end_or_program"] = log.get("rows_no_end_or_program", 0) + int((~keep).sum())
    out = out.loc[keep]
    value_cols = [c for c in out.columns if c not in META]
    empty = out[value_cols].isna().all(axis=1) if value_cols else pd.Series(True, index=out.index)
    log["rows_no_cdyn_value"] = log.get("rows_no_cdyn_value", 0) + int(empty.sum())
    return out.loc[~empty]


def dedupe_latest(df: pd.DataFrame, log: dict | None = None) -> pd.DataFrame:
    """One row per die: the latest Sort run (ties: the row that was seen last)."""
    if df.empty:
        return df
    d = df.reset_index(drop=True)
    d["_ord"] = np.arange(len(d))
    d = d.sort_values(["DIE_KEY", "SORT_END", "_ord"]).drop_duplicates("DIE_KEY", keep="last").drop(columns="_ord")
    if log is not None:
        log["duplicate_die_rows_dropped"] = log.get("duplicate_die_rows_dropped", 0) + (len(df) - len(d))
    return d.reset_index(drop=True)


# ---- store IO ------------------------------------------------------------------------------------------------
def _atomic_write_parquet(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".parquet.tmp")
    pq.write_table(pa.Table.from_pandas(df, preserve_index=False), tmp, compression="zstd")
    os.replace(tmp, path)


def week_files(cfg: dict, dielet: str | None = None) -> list[Path]:
    pat = f"dielet={dielet or '*'}/week=*/data.parquet"
    return sorted((sort_store_root(cfg) / "parquet").glob(pat))


def read_store(cfg: dict, dielet: str | None = None, columns: list[str] | None = None) -> pd.DataFrame:
    frames = [pd.read_parquet(p, columns=columns) for p in week_files(cfg, dielet)]
    frames = [f for f in frames if not f.empty]
    return pd.concat(frames, ignore_index=True, sort=False) if frames else pd.DataFrame()


def read_ledger(cfg: dict) -> dict:
    p = sort_store_root(cfg) / "ledger.json"
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - a damaged ledger means "re-ingest everything"
            pass
    return {"schema": LEDGER_SCHEMA, "sources": {}, "runs": [], "unmapped_tokens": {}, "latest_sort_end": {}}


def write_ledger(cfg: dict, ledger: dict) -> None:
    root = sort_store_root(cfg)
    root.mkdir(parents=True, exist_ok=True)
    tmp = root / "ledger.json.tmp"
    tmp.write_text(json.dumps(ledger, indent=1, default=str), encoding="utf-8")
    os.replace(tmp, root / "ledger.json")


def merge_delta(cfg: dict, dielet: str, delta: pd.DataFrame, log: dict) -> dict:
    """Merge a curated delta into the dielet's weekly files. Returns {weeks_written, rows_added, rows_replaced}."""
    if delta.empty:
        return {"weeks_written": 0, "rows_added": 0, "rows_replaced": 0}
    delta = dedupe_latest(delta, log)
    files = {p.parent.name.split("=", 1)[1]: p for p in week_files(cfg, dielet)}
    # latest known end per die over the whole dielet (key columns only)
    known = {}
    for wk, p in files.items():
        k = pd.read_parquet(p, columns=["DIE_KEY", "SORT_END"])
        for key, end in zip(k["DIE_KEY"], k["SORT_END"]):
            known[key] = (wk, end)
    newer = []
    stale_weeks: dict[str, set] = {}
    for key, end in zip(delta["DIE_KEY"], delta["SORT_END"]):
        old = known.get(key)
        if old is None:
            newer.append(True)
        elif end > old[1] or (end == old[1]):
            newer.append(True)
            stale_weeks.setdefault(old[0], set()).add(key)
        else:
            newer.append(False)
    log["delta_older_than_store"] = log.get("delta_older_than_store", 0) + int((~np.array(newer, dtype=bool)).sum())
    delta = delta.loc[np.array(newer, dtype=bool)]
    replaced = sum(len(v) for v in stale_weeks.values())
    touched = set(delta["SORT_WEEK"].dropna().unique()) | set(stale_weeks)
    written = 0
    for wk in sorted(touched):
        parts = []
        if wk in files:
            old = pd.read_parquet(files[wk])
            drop = set(stale_weeks.get(wk, ())) | set(delta["DIE_KEY"])
            parts.append(old.loc[~old["DIE_KEY"].isin(drop)])
        parts.append(delta.loc[delta["SORT_WEEK"] == wk])
        merged = pd.concat([p for p in parts if not p.empty], ignore_index=True, sort=False) if any(
            not p.empty for p in parts) else pd.DataFrame()
        path = sort_store_root(cfg) / "parquet" / f"dielet={dielet}" / f"week={wk}" / "data.parquet"
        if merged.empty:
            if path.exists():
                path.unlink()
            continue
        merged = merged[[c for c in META if c in merged.columns] + sorted(c for c in merged.columns if c not in META)]
        _atomic_write_parquet(merged, path)
        written += 1
    return {"weeks_written": written, "rows_added": int(len(delta)), "rows_replaced": int(replaced)}


# ---- adapter: Class Parquet store ----------------------------------------------------------------------------
def _class_partitions(cfg: dict) -> list[Path]:
    root = Path(cfg["paths"]["class_store"]) / "parquet"
    return sorted(root.glob("TP=*/data.parquet"))


def ingest_class_store(cfg: dict, full: bool = False, only: list[str] | None = None) -> dict:
    """Extract every target-program row of the Class store into the Sort store (changed partitions only)."""
    ledger = read_ledger(cfg)
    seen = ledger["sources"].setdefault("class_store", {})
    parts = _class_partitions(cfg)
    if only:
        parts = [p for p in parts if p.parent.name in only]
    todo = []
    for p in parts:
        st = p.stat()
        sig = {"size": st.st_size, "mtime_ns": st.st_mtime_ns}
        if full or seen.get(p.parent.name) != sig:
            todo.append((p, sig))
    run = {"started": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "source": "class_store",
           "partitions_total": len(parts), "partitions_changed": len(todo), "dielets": {}}
    mc = cfg["meta_columns"]
    per_d: dict[str, list[pd.DataFrame]] = {d: [] for d in cfg["dielets"]}
    logs = {d: {} for d in cfg["dielets"]}
    cols_seen: dict[str, set] = {d: set() for d in cfg["dielets"]}
    for p, sig in todo:
        schema_names = pq.read_schema(p).names
        name_set = set(schema_names)
        cdyn_cols = {c: token_core(c, cfg) for c in schema_names}
        cdyn_cols = {c: v for c, v in cdyn_cols.items() if v}
        for d, dcfg in cfg["dielets"].items():
            prog_col = mc["program"].format(d=d)
            end_col = mc["end"].format(d=d)
            if prog_col not in name_set or end_col not in name_set:
                continue
            tok = {c: v[0] for c, v in cdyn_cols.items() if v[1] == d}
            cols_seen[d] |= set(tok.values())
            want = {k: mc[k].format(d=d) for k in mc if mc[k].format(d=d) in name_set}
            read = sorted(set(want.values()) | set(tok))
            tbl = pq.read_table(p, columns=read).to_pandas()
            sel = tbl[prog_col].astype("string").str.upper().str.startswith(dcfg["program_prefix"], na=False)
            if not sel.any():
                continue
            tbl = tbl.loc[sel]
            raw = pd.DataFrame(index=tbl.index)
            for k, col in want.items():
                raw[k] = tbl[col]
            for col, core in tok.items():
                raw[core] = tbl[col]
            per_d[d].append(curate(raw, d, cfg, "class_store", p.parent.name, True, logs[d]))
    ledger_unmapped = ledger.setdefault("unmapped_tokens", {})
    for d in cfg["dielets"]:
        frames = [f for f in per_d[d] if not f.empty]
        delta = dedupe_latest(pd.concat(frames, ignore_index=True, sort=False), logs[d]) if frames else pd.DataFrame()
        if cols_seen[d]:
            _, unmapped = build_catalog(sorted(cols_seen[d]), d, cfg)
            if unmapped:
                ledger_unmapped[d] = sorted(set(ledger_unmapped.get(d, [])) | set(unmapped))
        res = merge_delta(cfg, d, delta, logs[d]) if not delta.empty else {"weeks_written": 0, "rows_added": 0,
                                                                             "rows_replaced": 0}
        run["dielets"][d] = {**res, "curation": logs[d], "delta_rows": int(len(delta))}
        if not delta.empty:
            ledger["latest_sort_end"][d] = max(str(delta["SORT_END"].max()), ledger["latest_sort_end"].get(d, ""))
    for p, sig in todo:
        seen[p.parent.name] = sig
    run["finished"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    ledger["runs"] = (ledger.get("runs", []) + [run])[-60:]
    ledger["schema"] = LEDGER_SCHEMA
    ledger["config_version"] = cfg.get("config_version")
    write_ledger(cfg, ledger)
    snap = sort_store_root(cfg) / f"config_snapshot_v{cfg.get('config_version')}.json"
    shutil.copyfile(CONFIG_PATH, snap)
    return run


# ---- status / verify -----------------------------------------------------------------------------------------
def store_summary(cfg: dict) -> pd.DataFrame:
    rows = []
    for d in cfg["dielets"]:
        df = read_store(cfg, d, ["DIE_KEY", "PROGRAM", "SORT_END", "REACHED_CLASS", "SOURCE"])
        if df.empty:
            rows.append({"DIELET": d, "rows": 0})
            continue
        rows.append({"DIELET": d, "rows": len(df), "dies": df["DIE_KEY"].nunique(), "programs": df["PROGRAM"].nunique(),
                     "first_end": df["SORT_END"].min(), "last_end": df["SORT_END"].max(),
                     "reached_class": int(df["REACHED_CLASS"].sum())})
    return pd.DataFrame(rows)


def verify(cfg: dict) -> list[str]:
    """Integrity problems of the store (empty list = healthy)."""
    problems = []
    for d in cfg["dielets"]:
        seen = {}
        for p in week_files(cfg, d):
            wk = p.parent.name.split("=", 1)[1]
            df = pd.read_parquet(p, columns=["DIE_KEY", "SORT_WEEK", "DIELET"])
            if not (df["SORT_WEEK"] == wk).all():
                problems.append(f"{d} {wk}: rows with a different SORT_WEEK")
            if (df["DIELET"] != d).any():
                problems.append(f"{d} {wk}: rows of another dielet")
            for key in df["DIE_KEY"]:
                if key in seen:
                    problems.append(f"{d}: die {key} in {seen[key]} and {wk}")
                seen[key] = wk
        led = read_ledger(cfg)
        if led.get("unmapped_tokens", {}).get(d):
            problems.append(f"{d}: unmapped CDYN tokens {led['unmapped_tokens'][d]}")
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["ingest-class-store", "status", "verify"])
    ap.add_argument("--full", action="store_true", help="re-read every Class partition")
    ap.add_argument("--config", default=None)
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    if a.cmd == "ingest-class-store":
        run = ingest_class_store(cfg, full=a.full)
        print(json.dumps(run, indent=1, default=str))
        return 0
    if a.cmd == "status":
        print(store_summary(cfg).to_string(index=False))
        return 0
    probs = verify(cfg)
    print("\n".join(probs) if probs else "store OK")
    return 1 if probs else 0


if __name__ == "__main__":
    sys.exit(main())
