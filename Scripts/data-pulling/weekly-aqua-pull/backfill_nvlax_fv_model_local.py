#!/usr/bin/env python3
"""Local-only backfill of NVLAX FV_MODEL final strings (VA-NA-<tok>-FV_MODEL_FINAL[<variant>]) for every TP file.

Used for the tracking-table total guardband (FV_MODEL - carried-forward Vmin). The weekly pull config
now requests the FV_MODEL tokens, so TPs pulled from now on carry them; this script fills the TPs that
were pulled earlier. Same method as backfill_nvlax_cdyn_atref_local.py (cached, resumable, no writes
to the shared weekly data): one <out>/<TP>_fv_model.csv per By-Class-TP-final/<TP>.csv, keyed by
(VISUAL_ID, LOTFROMFS). FV strings are stored verbatim (segments joined by '~').

Examples
  python backfill_nvlax_fv_model_local.py --whatif
  python backfill_nvlax_fv_model_local.py --only-file NVLAX62A0H25M1.csv
  python backfill_nvlax_fv_model_local.py
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from backfill_nvlax_cdyn_atref_local import (DEFAULT_ROOT, SOURCE_CONFIG, log, pull_chunk,  # noqa: E402
                                             read_keys)

csv.field_size_limit(2**31 - 1)
DEFAULT_OUT = Path(r"C:\Users\hmarkovi\Downloads\parametric-dashboards\local_backfill\fv_model")
COL_RX = re.compile(r"^VA-NA-(?P<tok>[A-Za-z0-9_]+)-FV_MODEL_FINAL\[(?P<var>[A-Za-z0-9_]*)\](?P<suffix>_CLASSHOT)?$")
SKIP_TOKEN_RX = re.compile(r"SRAM", re.I)


def build_config(dest: Path) -> Path:
    """Minimal report config: session data + only the *FV_MODEL* string tokens."""
    text = SOURCE_CONFIG.read_text(encoding="utf-8-sig")
    out: list[str] = []
    skip = False
    for line in text.splitlines():
        if line.startswith("@ Parameters Group :"):
            name = line.split(":", 1)[1].strip()
            if name in ("Parametric", "Raw Data"):
                skip = True
                continue
            if name == "String":
                skip = True
                out += ["@ Parameters Group : String",
                        "# Group Settings :  [ Data Type Position = None; Spm Option = False;  ]",
                        '\t@@ "0|*FV_MODEL*" : Operations = 6248, 6248|CLASSHOT;', ""]
                continue
            skip = False
        if skip and (line.startswith("####") or line.startswith("@ Report Format")):
            skip = False
        if not skip:
            out.append(line)
    body = re.split(r"\n@ Post Processing Definition", "\n".join(out))[0] + "\n"
    dest.write_text(body, encoding="utf-8")
    return dest


def read_chunk(raw: Path) -> tuple[list[str], dict[tuple[str, str], dict[str, str]], int]:
    with raw.open(encoding="utf-8-sig", errors="surrogateescape", newline="") as fh:
        rd = csv.reader(fh)
        header = next(rd)
        vi, li = header.index("VISUAL_ID"), header.index("LOTFROMFS")
        cols = [(i, c) for i, c in enumerate(header)
                if (m := COL_RX.match(c)) and not SKIP_TOKEN_RX.search(m["tok"])]
        out: dict[tuple[str, str], dict[str, str]] = {}
        n = 0
        for row in rd:
            n += 1
            vals = {c: (row[i].strip() if len(row) > i else "") for i, c in cols}
            key = (row[vi].strip().upper(), row[li].strip().upper())
            prev = out.get(key)
            if prev is None or sum(bool(v) for v in vals.values()) >= sum(bool(v) for v in prev.values()):
                out[key] = vals
    return [c for _, c in cols], out, n


REPORT_FIELDS = ["file", "units", "lots", "matched_units", "columns", "status"]


def load_report(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return {r["file"]: r for r in csv.DictReader(fh) if r.get("file") and r.get("status") != "planned"}  # drop stale what-if rows


def save_report(path: Path, rows: dict[str, dict]) -> None:
    """Atomic write; called after every TP so an interrupted run still shows what was written."""
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as fh:
        wr = csv.DictWriter(fh, fieldnames=REPORT_FIELDS, extrasaction="ignore")
        wr.writeheader()
        for name in sorted(rows):
            wr.writerow({k: rows[name].get(k, "") for k in REPORT_FIELDS})
    os.replace(tmp, path)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--only-file")
    ap.add_argument("--whatif", action="store_true")
    ap.add_argument("--skip-existing", action="store_true", help="Skip TPs whose sidecar already exists")
    ap.add_argument("--lots-per-chunk", type=int, default=10)
    ap.add_argument("--max-rows", type=int, default=150000)
    ap.add_argument("--timeout", type=int, default=3600)
    ap.add_argument("--program-pattern", default="NVLAX6*")
    ap.add_argument("--aqua-server", default="GER")
    ap.add_argument("--aqua-exe", default=str(Path(os.environ.get("LOCALAPPDATA", ".")) / "NVLAX" / "AquaCmdLine" / "AquaCmdLine.exe"))
    args = ap.parse_args()

    files = sorted(args.root.glob("NVLAX*.csv"))
    if args.only_file:
        files = [p for p in files if p.name.lower() == args.only_file.lower()]
    work = args.out / "_work"
    work.mkdir(parents=True, exist_ok=True)
    cfg = build_config(work / "fv_model_config.txt")
    report_path = args.out / "fv_model_backfill_report.csv"
    report = load_report(report_path)
    for path in files:
        keys, lots = read_keys(path)
        tp = path.stem
        dest = args.out / f"{tp}_fv_model.csv"
        log(f"{tp}: {len(keys)} units, {len(lots)} lots")
        row = {"file": path.name, "units": len(keys), "lots": len(lots), "matched_units": 0, "status": ""}
        if args.whatif:
            continue  # a what-if run never touches the report
        if not keys:
            row["status"] = "no keys"
            report[path.name] = row
            save_report(report_path, report)
            continue
        if args.skip_existing and dest.exists():
            prev = report.get(path.name, {})
            if prev.get("status") != "written":  # sidecar exists but the report has no record: count it
                with dest.open(encoding="utf-8-sig", newline="") as fh:
                    rd = csv.reader(fh)
                    hdr = next(rd)
                    n_rows = sum(1 for _ in rd)
                row.update(matched_units=n_rows, columns=max(len(hdr) - 4, 0), status="written")
                report[path.name] = row
                save_report(report_path, report)
            continue
        lookup: dict[tuple[str, str], dict[str, str]] = {}
        columns: list[str] = []
        chunks = [lots[i:i + args.lots_per_chunk] for i in range(0, len(lots), args.lots_per_chunk)]
        for n, chunk in enumerate(chunks, 1):
            tag = hashlib.sha1(",".join(chunk).encode()).hexdigest()[:10]
            cache = work / f"{tp}_{tag}.csv"
            if not cache.exists():
                raw = work / f"{tp}_{tag}_raw.csv"
                log(f"  chunk {n}/{len(chunks)}: pulling {len(chunk)} lot(s)")
                if pull_chunk(args, cfg, chunk, raw):
                    cols, part, nraw = read_chunk(raw)
                    raw.unlink(missing_ok=True)
                else:
                    cols, part, nraw = [], {}, 0
                with cache.open("w", encoding="utf-8", newline="") as fh:
                    wr = csv.writer(fh, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
                    wr.writerow(["VISUAL_ID", "LOTFROMFS", *cols])
                    for (vid, lot), v in part.items():
                        wr.writerow([vid, lot, *[v.get(c, "") for c in cols]])
                log(f"  chunk {n}/{len(chunks)}: raw rows={nraw}, units with data={len(part)}")
            with cache.open(encoding="utf-8", newline="") as fh:
                rd = csv.reader(fh)
                header = next(rd)
                for r in rd:
                    lookup[(r[0], r[1])] = dict(zip(header[2:], r[2:]))
                for c in header[2:]:
                    if c not in columns:
                        columns.append(c)
        columns.sort()
        matched = 0
        tmp = dest.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8-sig", newline="") as fh:
            wr = csv.writer(fh, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
            wr.writerow(["VISUAL_ID", "LOTFROMFS", "Lot_CLASSHOT", "Program Name_CLASSHOT", *columns])
            for (vid, lot), (clot, prog) in sorted(keys.items()):
                v = lookup.get((vid, lot))
                if v is None:
                    continue
                matched += 1
                wr.writerow([vid, lot, clot, prog, *[v.get(c, "") for c in columns]])
        os.replace(tmp, dest)
        row.update(matched_units=matched, status="written", columns=len(columns))
        log(f"{tp}: wrote {dest.name} matched {matched}/{len(keys)} units, {len(columns)} columns")
        report[path.name] = row
        save_report(report_path, report)
    log("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
