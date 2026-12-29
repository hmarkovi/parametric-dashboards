#!/usr/bin/env python3
"""Local-only backfill of NVLAX system-side CDYN at ref (VA-NA-<tok>-CDYN_AT_REF) for every TP file.

Why: the weekly pull report only requests VA-NA-*-CDYN_TESTER_AT_REF, so By-Class-TP-final has no
system-side CDYN column. Probing AQUA showed the system value is VA-NA-<tok>-CDYN_AT_REF
(system / tester is a constant per domain, e.g. ATA 0.98, IAA 0.72, CCFA 0.62).

This script NEVER writes to the shared weekly data. For each By-Class-TP-final/<TP>.csv it
  1. reads only VISUAL_ID, LOTFROMFS, Lot_CLASSHOT, Program Name_CLASSHOT,
  2. pulls the CDYN at-ref tokens from AQUA lot-chunk by lot-chunk (cached, resumable),
  3. collapses '~' concatenated values with the shared rule (first numeric; flagged if mixed),
  4. writes <out>/<TP>_cdyn_atref.csv keyed by (VISUAL_ID, LOTFROMFS).
A summary lands in <out>/cdyn_atref_backfill_report.csv.

Examples
  python backfill_nvlax_cdyn_atref_local.py --whatif
  python backfill_nvlax_cdyn_atref_local.py --only-file NVLAX62A0H25M1.csv
  python backfill_nvlax_cdyn_atref_local.py
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from backfill_nvlax_atref_cdyn import collapse_cell, wait_stable  # noqa: E402

csv.field_size_limit(2**31 - 1)
HERE = Path(__file__).resolve().parent
DEFAULT_ROOT = Path(r"R:\Products\NVL\NVL-AX\Weekly data pull\By-Class-TP-final")
DEFAULT_OUT = Path(r"C:\Users\hmarkovi\Downloads\parametric-dashboards\local_backfill\cdyn_atref")
SOURCE_CONFIG = HERE / "config" / "NVLAX_6248only_AllBins_ReportConfig.txt"
TOKENS = ("VA-NA-*-CDYN_AT_REF", "VA-NA-*-CDYN_TESTER_AT_REF")
COL_RX = re.compile(r"^VA-NA-(?P<tok>[A-Za-z0-9_]+)-(?P<measure>CDYN_AT_REF|CDYN_TESTER_AT_REF)_CLASSHOT$")
KEY_COLS = ("VISUAL_ID", "LOTFROMFS", "Lot_CLASSHOT", "Program Name_CLASSHOT")


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def build_config(dest: Path) -> Path:
    """Minimal report config: session data + only the CDYN at-ref string tokens (no parsed groups)."""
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
                        "# Group Settings :  [ Data Type Position = None; Spm Option = False;  ]"]
                out += [f'\t@@ "{i}|{t}" : Operations = 6248|CLASSHOT;' for i, t in enumerate(TOKENS)]
                out.append("")
                continue
            skip = False
        if skip and (line.startswith("####") or line.startswith("@ Report Format")):
            skip = False
        if not skip:
            out.append(line)
    body = re.split(r"\n@ Post Processing Definition", "\n".join(out))[0] + "\n"
    dest.write_text(body, encoding="utf-8")
    return dest


def read_keys(path: Path) -> tuple[dict[tuple[str, str], tuple[str, str]], list[str]]:
    keys: dict[tuple[str, str], tuple[str, str]] = {}
    with path.open(encoding="utf-8-sig", errors="surrogateescape", newline="") as fh:
        rd = csv.reader(fh)
        header = next(rd)
        idx = {c: header.index(c) for c in KEY_COLS if c in header}
        if "VISUAL_ID" not in idx or "Lot_CLASSHOT" not in idx:
            return {}, []
        for row in rd:
            vid = row[idx["VISUAL_ID"]].strip().upper() if len(row) > idx["VISUAL_ID"] else ""
            lot = row[idx["LOTFROMFS"]].strip().upper() if "LOTFROMFS" in idx and len(row) > idx["LOTFROMFS"] else ""
            clot = row[idx["Lot_CLASSHOT"]].strip() if len(row) > idx["Lot_CLASSHOT"] else ""
            prog = row[idx["Program Name_CLASSHOT"]].strip() if "Program Name_CLASSHOT" in idx else ""
            if vid:
                keys[(vid, lot)] = (clot, prog)
    return keys, sorted({v[0] for v in keys.values() if v[0]})


def pull_chunk(args, cfg: Path, lots: list[str], raw: Path) -> bool:
    cmd = [args.aqua_exe, "-aquaserver", args.aqua_server, "-ReportConfig", str(cfg),
           "-outputfilename", str(raw), "-programNames", args.program_pattern,
           "-operations", "6248", "-dataSampling", str(args.max_rows), "-lots", ",".join(lots)]
    for attempt in (1, 2):
        raw.unlink(missing_ok=True)
        started = time.time()
        logf = raw.with_suffix(".aqua.log")
        with logf.open("w", encoding="utf-8", errors="replace") as lf:
            proc = subprocess.Popen(cmd, stdout=lf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
            while True:
                try:
                    proc.wait(timeout=5)
                    break
                except subprocess.TimeoutExpired:
                    if time.time() - started > args.timeout:
                        proc.kill()
                        break
        tail = logf.read_text(encoding="utf-8", errors="replace").strip()[-300:]
        if proc.returncode == 0 and "without any result" in tail.lower() and not raw.exists():
            return False
        if proc.returncode == 0 and wait_stable(raw, 120):
            return True
        log(f"  AQUA attempt {attempt} failed (exit={proc.returncode}): {tail}")
    raise RuntimeError(f"AQUA pull failed for {lots[:3]}...")


def collapse_chunk(raw: Path) -> tuple[list[str], dict[tuple[str, str], dict[str, str]], int]:
    with raw.open(encoding="utf-8-sig", errors="surrogateescape", newline="") as fh:
        rd = csv.reader(fh)
        header = next(rd)
        vi, li = header.index("VISUAL_ID"), header.index("LOTFROMFS")
        cols = [(i, c) for i, c in enumerate(header) if COL_RX.match(c)]
        out: dict[tuple[str, str], dict[str, str]] = {}
        n = 0
        for row in rd:
            n += 1
            vals, flags = {}, []
            for i, c in cols:
                v, status = collapse_cell(row[i] if len(row) > i else "")
                vals[c] = v
                if status in ("mixed_segments", "partial_non_numeric", "non_numeric"):
                    flags.append(f"{c}:{status}")
            vals["Parse_Comment"] = "; ".join(flags)
            key = (row[vi].strip().upper(), row[li].strip().upper())
            prev = out.get(key)
            if prev is None or sum(bool(v) for v in vals.values()) >= sum(bool(v) for v in prev.values()):
                out[key] = vals
    return [c for _, c in cols], out, n


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--only-file")
    ap.add_argument("--whatif", action="store_true")
    ap.add_argument("--lots-per-chunk", type=int, default=20)
    ap.add_argument("--max-rows", type=int, default=150000)
    ap.add_argument("--timeout", type=int, default=2400)
    ap.add_argument("--program-pattern", default="NVLAX6*")
    ap.add_argument("--aqua-server", default="GER")
    ap.add_argument("--aqua-exe", default=str(Path(os.environ.get("LOCALAPPDATA", ".")) / "NVLAX" / "AquaCmdLine" / "AquaCmdLine.exe"))
    args = ap.parse_args()

    files = sorted(p for p in args.root.glob("NVLAX*.csv"))
    if args.only_file:
        files = [p for p in files if p.name.lower() == args.only_file.lower()]
    work = args.out / "_work"
    work.mkdir(parents=True, exist_ok=True)
    cfg = build_config(work / "cdyn_atref_config.txt")
    report = []
    for path in files:
        keys, lots = read_keys(path)
        tp = path.stem
        log(f"{tp}: {len(keys)} units, {len(lots)} lots")
        row = {"file": path.name, "units": len(keys), "lots": len(lots), "matched_units": 0, "status": ""}
        if args.whatif or not keys:
            row["status"] = "planned" if keys else "no keys"
            report.append(row)
            continue
        dest = args.out / f"{tp}_cdyn_atref.csv"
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
                    cols, part, nraw = collapse_chunk(raw)
                    raw.unlink(missing_ok=True)
                else:
                    cols, part, nraw = [], {}, 0
                with cache.open("w", encoding="utf-8", newline="") as fh:
                    wr = csv.writer(fh, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
                    wr.writerow(["VISUAL_ID", "LOTFROMFS", *cols, "Parse_Comment"])
                    for (vid, lot), v in part.items():
                        wr.writerow([vid, lot, *[v.get(c, "") for c in cols], v.get("Parse_Comment", "")])
                log(f"  chunk {n}/{len(chunks)}: raw rows={nraw}, units with data={len(part)}")
            with cache.open(encoding="utf-8", newline="") as fh:
                rd = csv.reader(fh)
                header = next(rd)
                for r in rd:
                    lookup[(r[0], r[1])] = dict(zip(header[2:], r[2:]))
                for c in header[2:-1]:
                    if c not in columns:
                        columns.append(c)
        columns.sort()
        matched = 0
        tmp = dest.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8-sig", newline="") as fh:
            wr = csv.writer(fh, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
            wr.writerow(["VISUAL_ID", "LOTFROMFS", "Lot_CLASSHOT", "Program Name_CLASSHOT", *columns, "Parse_Comment"])
            for (vid, lot), (clot, prog) in sorted(keys.items()):
                v = lookup.get((vid, lot))
                if v is None:
                    continue
                matched += 1
                wr.writerow([vid, lot, clot, prog, *[v.get(c, "") for c in columns], v.get("Parse_Comment", "")])
        os.replace(tmp, dest)
        row.update(matched_units=matched, status="written", columns=len(columns))
        log(f"{tp}: wrote {dest.name} matched {matched}/{len(keys)} units, {len(columns)} columns")
        report.append(row)
    with (args.out / "cdyn_atref_backfill_report.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        wr = csv.DictWriter(fh, fieldnames=["file", "units", "lots", "matched_units", "columns", "status"])
        wr.writeheader()
        for r in report:
            r.setdefault("columns", "")
            wr.writerow(r)
    log("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
