"""Per-unit store for the NVLAX parametric report: every unit, every column of the CSV sources, Parquet (zstd).

Layout (same as weekly_parquet_store.py, so build_parametric_tabs.py --input-parquet reads it unchanged):
    parquet/TP=<program>/data.parquet   one partition per program; a Visual ID + lot key lives in exactly ONE partition
    manifest.json                       per-partition rows and unmapped tokens
    ledger.json                         one entry per ingested source file (size, mtime, rows, keys, verification)

Ingest merges one source at a time (oldest rank first: cross-product, per-TP CSV, daily CSV) with the established cell-level
upsert: the newest non-empty cell wins, empty cells are filled from older rows.  A key already in the store is updated in its
partition even when the new row carries another program, so partitions never overlap and the report needs no de-duplication.
Raw sources are not needed after a verified ingest; `retention` lists (and with --apply deletes) the ones past the window.
The store keeps EVERY column of the CSV sources (UPM/UPS, ILAS, hardware ids, DFF ...), so deleting them loses nothing; the report
reads only its own columns from it.  Cross-product Parquet sources keep their report columns (the files themselves are never deleted).
`export` writes any slice (program / lot / visual id / column pattern) to CSV or Parquet for manual analysis.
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

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import weekly_parquet_store as ws  # noqa: E402

DEFAULT_ROOT = Path(r"R:\Products\NVL\NVL-AX\Weekly data pull")
DEFAULT_STORE = DEFAULT_ROOT / "Parquet_store_full"
DEFAULT_CROSS_DIR = Path(r"R:\Products\NVL\NVL-AX\Cross product comper")
DEFAULT_RAW_WEEKS = 3
NO_PROGRAM = "_NOPROG"
DAILY_RX = re.compile(r"Vmin_(\d{8})\.csv")


def tp_dirname(program: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.+-]", "_", program)


def load_ledger(store: Path) -> dict:
    path = store / "ledger.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"version": 1, "sources": {}}


def save_ledger(store: Path, ledger: dict) -> None:
    ledger["updated"] = dt.datetime.now().isoformat(timespec="seconds")
    ws.atomic_write_text(store / "ledger.json", json.dumps(ledger, indent=1, sort_keys=True))


def partitions(store: Path) -> dict[str, Path]:
    return {p.parent.name[3:]: p for p in sorted((store / "parquet").glob("TP=*/data.parquet"))}


def load_index(store: Path) -> dict[str, str]:
    """key -> partition name for every unit in the store."""
    index: dict[str, str] = {}
    for tp, part in partitions(store).items():
        import pyarrow.parquet as pq
        cols = [c for c in ws.KEY_COLS if c in pq.read_schema(part).names]
        for key in ws.make_key(pd.read_parquet(part, columns=cols)):
            index[key] = tp
    return index


def write_partition(store: Path, tp: str, frame: pd.DataFrame) -> None:
    part = ws.part_path(store, tp)
    part.parent.mkdir(parents=True, exist_ok=True)
    tmp = part.with_name("data.parquet.tmp")
    frame.to_parquet(tmp, engine="pyarrow", compression="zstd", index=False)
    back = pd.read_parquet(tmp, columns=[c for c in ws.KEY_COLS if c in frame.columns])
    if len(back) != len(frame) or set(ws.make_key(back)) != set(ws.make_key(frame)):
        tmp.unlink()
        raise SystemExit(f"Parquet verification failed for partition {tp}; the partition was not replaced.")
    os.replace(tmp, part)


def ingest_source(path: Path, store: Path, index: dict[str, str], manifest: dict, all_columns: bool = True) -> dict:
    try:
        df, d, why = ws.read_source_frame(path, all_columns=all_columns)
    except Exception as exc:
        return {"status": f"skipped: source read failed: {type(exc).__name__}: {exc}"}
    if df is None:
        return {"status": f"skipped: {why}"}
    prog = df[d.prog_col].fillna("").astype(str).str.strip() if d.prog_col in df else pd.Series("", index=df.index)
    prog = prog.where(prog.ne("") & prog.str.lower().ne("nan"), NO_PROGRAM).map(tp_dirname)
    keys = ws.make_key(df)
    own = prog.groupby(keys.to_numpy()).transform("last")  # one partition per key even when the file repeats it
    known = keys.map(index)
    target = known.fillna(own)
    new_keys = int(keys[known.isna()].nunique())
    for tp, sub in df.groupby(target.to_numpy(), sort=True):
        part = ws.part_path(store, tp)
        old = pd.read_parquet(part) if part.exists() else None
        merged = ws.upsert(old, sub.copy())
        del old
        write_partition(store, tp, merged)
        for key in ws.make_key(merged):
            index[key] = tp
        entry = manifest["tps"].setdefault(tp, {})
        entry.update(rows=int(len(merged)), columns=int(merged.shape[1]), updated=dt.datetime.now().isoformat(timespec="seconds"))
        have = {(u["family"], u["token"]): u for u in entry.get("unmapped", [])}
        for u in d.unmapped:
            k = (u["family"], u["token"])
            if k not in have or u.get("count", 0) > have[k].get("count", 0):
                have[k] = u
        entry["unmapped"] = list(have.values())
        del merged
    missing = set(keys) - set(index)
    if missing:
        raise SystemExit(f"Verification failed for {path.name}: {len(missing)} key(s) are not in the store.")
    stat = path.stat()
    return {
        "status": "ingested", "size": stat.st_size, "mtime": stat.st_mtime, "rows": int(len(df)),
        "keys": int(keys.nunique()), "new_keys": new_keys, "verified": True,
        "ingested": dt.datetime.now().isoformat(timespec="seconds"),
    }


def collect_sources(root: Path, csv_dir: Path, cross_dir: Path | None) -> list[Path]:
    import build_daily_report as bdr  # lazy: build_daily_report imports this module too
    return bdr.collect_sources(root, csv_dir, cross_dir)


def ingest_all(root: Path, store: Path, csv_dir: Path | None = None, cross_dir: Path | None = None, all_columns: bool = True) -> int:
    """Ingest every new or changed source (oldest rank first).  Returns the number of sources ingested."""
    csv_dir = csv_dir or root / "By-Class-TP-final"
    sources = collect_sources(root, csv_dir, cross_dir)
    with ws.store_lock(store):
        ledger, manifest = load_ledger(store), ws.load_manifest(store)
        index: dict[str, str] | None = None
        done = 0
        for path in sources:
            stat = path.stat()
            led = ledger["sources"].get(str(path))
            if led and led.get("size") == stat.st_size and led.get("mtime") == stat.st_mtime and led.get("verified"):
                continue
            if index is None:
                index = load_index(store)
            res = ingest_source(path, store, index, manifest, all_columns)
            if res["status"] == "ingested":
                ledger["sources"][str(path)] = res
                done += 1
                print(f"{path.name}: rows={res['rows']} keys={res['keys']} new={res['new_keys']} (store {len(index)} units)", flush=True)
            else:
                ledger["sources"][str(path)] = {**(led or {}), "last_status": res["status"]}
                print(f"{path.name}: {res['status']}", flush=True)
            ws.save_manifest(store, manifest)
            save_ledger(store, ledger)
        print(f"ingest done: {done} new/changed source(s); {len(sources) - done} unchanged or skipped")
    return done


def cmd_ingest(args) -> int:
    ingest_all(Path(args.root), Path(args.store), Path(args.csv_dir) if args.csv_dir else None,
               None if args.no_cross else Path(args.cross_dir), not args.report_columns_only)
    return 0


def cmd_export(args) -> int:
    """Write a slice of the store for manual analysis: --tp / --lot / --visual-id filters, --columns glob patterns."""
    import fnmatch
    import pyarrow.parquet as pq
    store = Path(args.store)
    frames = []
    for tp, part in partitions(store).items():
        if args.tp and not any(fnmatch.fnmatch(tp.upper(), t.upper()) for t in args.tp):
            continue
        names = pq.read_schema(part).names
        cols = [c for c in names if c in ws.KEY_COLS or not args.columns or any(fnmatch.fnmatch(c, p) for p in args.columns)]
        df = pq.read_table(part, columns=cols).to_pandas()
        if args.lot and "LOTFROMFS" in df:
            df = df[df["LOTFROMFS"].astype(str).str.upper().isin({x.upper() for x in args.lot})]
        if args.visual_id:
            df = df[df["VISUAL_ID"].astype(str).str.upper().isin({x.upper() for x in args.visual_id})]
        if len(df):
            df.insert(0, "TP", tp)
            frames.append(df)
    if not frames:
        print("no rows match")
        return 1
    out = pd.concat(frames, ignore_index=True)
    path = Path(args.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix.lower() == ".parquet":
        out.to_parquet(path, index=False, compression="zstd")
    else:
        out.to_csv(path, index=False)
    print(f"{len(out)} unit(s), {out.shape[1]} column(s) -> {path}")
    return 0


def cmd_status(args) -> int:
    store = Path(args.store)
    manifest, ledger = ws.load_manifest(store), load_ledger(store)
    total = 0
    for tp, e in sorted(manifest["tps"].items()):
        total += e.get("rows", 0)
        print(f"{tp}: rows={e.get('rows')} columns={e.get('columns')}")
    size = sum(p.stat().st_size for p in partitions(store).values())
    print(f"{len(manifest['tps'])} partition(s), {total} units, {size / 1e6:.1f} MB; {len(ledger['sources'])} source(s) in the ledger")
    return 0


def cmd_verify(args) -> int:
    """Every key lives in exactly one partition (the report reads partitions without de-duplication)."""
    seen: dict[str, str] = {}
    dup = 0
    for tp, part in partitions(Path(args.store)).items():
        import pyarrow.parquet as pq
        cols = [c for c in ws.KEY_COLS if c in pq.read_schema(part).names]
        for key in ws.make_key(pd.read_parquet(part, columns=cols)):
            if key in seen:
                dup += 1
            seen[key] = tp
    print(f"{len(seen)} unique keys, {dup} key(s) present in more than one row/partition")
    return 1 if dup else 0


def source_age_days(path: Path, now: dt.datetime) -> int:
    m = DAILY_RX.fullmatch(path.name)
    stamp = dt.datetime.strptime(m.group(1), "%Y%m%d") if m else dt.datetime.fromtimestamp(path.stat().st_mtime)
    return (now - stamp).days


def retention(store: Path, weeks: int, apply: bool, cross_dir: Path | None) -> list[dict]:
    """Raw-source retention.  A source is eligible only when it is verified in the ledger, unchanged since the ingest and
    every one of its keys is in the store.  Cross-product Parquet files belong to the cross-product pipeline: never deleted here."""
    ledger = load_ledger(store)
    now, rows, index = dt.datetime.now(), [], None
    for name, led in sorted(ledger["sources"].items()):
        path = Path(name)
        if not path.exists():
            continue
        age = source_age_days(path, now)
        row = {"source": name, "age_days": age, "bytes": path.stat().st_size, "action": "keep (within window)"}
        if path.suffix.lower() == ".parquet":
            row["action"] = "keep (cross-product pipeline owns it)"
        elif age > weeks * 7:
            stat = path.stat()
            if not led.get("verified") or led.get("size") != stat.st_size or led.get("mtime") != stat.st_mtime:
                row["action"] = "keep (changed since ingest or not verified)"
            else:
                index = index if index is not None else load_index(store)
                if not ws.csv_keys(path) <= set(index):
                    row["action"] = "keep (keys missing from the store)"
                elif apply:
                    path.unlink()
                    row["action"] = "DELETED"
                else:
                    row["action"] = "eligible for deletion (report only)"
        rows.append(row)
    return rows


def cmd_retention(args) -> int:
    rows = retention(Path(args.store), args.weeks, args.apply, None)
    eligible = [r for r in rows if r["action"].startswith(("eligible", "DELETED"))]
    for r in rows:
        print(f"{Path(r['source']).name}: {r['age_days']} d, {r['bytes'] / 1e6:.0f} MB -> {r['action']}")
    print(f"{len(eligible)} of {len(rows)} source(s) eligible, {sum(r['bytes'] for r in eligible) / 1e9:.2f} GB")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("ingest", cmd_ingest), ("status", cmd_status), ("retention", cmd_retention), ("verify", cmd_verify), ("export", cmd_export)):
        p = sub.add_parser(name)
        p.add_argument("--root", default=str(DEFAULT_ROOT))
        p.add_argument("--csv-dir", default="")
        p.add_argument("--cross-dir", default=str(DEFAULT_CROSS_DIR))
        p.add_argument("--no-cross", action="store_true")
        p.add_argument("--store", default=str(DEFAULT_STORE))
        p.add_argument("--weeks", type=int, default=DEFAULT_RAW_WEEKS, help="retention: raw sources older than this many weeks")
        p.add_argument("--apply", action="store_true", help="retention: delete eligible sources (default is report only)")
        p.add_argument("--report-columns-only", action="store_true", help="ingest: keep only the report columns (default: every column)")
        p.add_argument("--tp", nargs="*", default=[], help="export: program name patterns, e.g. NVLAX62A0H25*")
        p.add_argument("--lot", nargs="*", default=[], help="export: LOTFROMFS values")
        p.add_argument("--visual-id", nargs="*", default=[], help="export: visual ids")
        p.add_argument("--columns", nargs="*", default=[], help="export: column name patterns (keys are always kept), e.g. 'ILAS*' 'Socket*'")
        p.add_argument("--out", default="", help="export: output .csv or .parquet")
        p.set_defaults(fn=fn)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())

# IMPLEMENTATION-TAG: UNIT-STORE-FULL; STATUS: DONE-UNVALIDATED; SNAPSHOT: store-flow-20261223
