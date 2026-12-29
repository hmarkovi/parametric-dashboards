"""Refresh selected NVL-family UPS+ILAS snapshots without publishing partial results.

Each product gets a dedicated run directory, so cached raw and ILAS batches from a
previous program or date cannot be reused. Complete outputs are promoted only after
all subprocesses have finished successfully and every manifest has passed the gates.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PULL = HERE / "run_nvl_family_pull.py"
PRODUCTS = HERE / "products.json"
DEFAULT_OUTPUT = Path(r"R:\Products\NVL\NVL-AX\Cross product comper")


def validate_snapshot(work: Path, product: str, info: dict, stamp: str, max_rows: int) -> list[Path]:
    base = f"{product}_{info['tp']}_UPS_ILAS_{stamp}"
    csv, parquet, manifest = (work / f"{base}{suffix}" for suffix in (".csv", ".parquet", ".manifest.json"))
    for path in (csv, parquet, manifest):
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f"{product}: missing or empty {path.name}")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if data.get("product") != product or data.get("tp") != info["tp"]:
        raise ValueError(f"{product}: manifest product/TP mismatch")
    if data.get("ilas_status") != "OK" or data.get("ilas_columns", 0) <= 0 or data.get("ilas_units_with_data", 0) <= 0:
        raise ValueError(f"{product}: ILAS data unavailable or failed: {data.get('ilas_status')}")
    if data.get("units", 0) <= 0:
        raise ValueError(f"{product}: no units")
    if data.get("cleaning", {}).get("raw_rows", 0) >= max_rows:
        raise ValueError(f"{product}: Aqua sampling cap reached; completeness is unverified")
    return [csv, parquet, manifest]


def run_product(product: str, info: dict, run_dir: Path, days: int, max_rows: int) -> int:
    work = run_dir / product
    work.mkdir(parents=True, exist_ok=False)
    command = [sys.executable, "-u", str(PULL), "--product", product, "--tp", info["tp"],
               "--days", str(days), "--max-rows", str(max_rows), "--no-publish", "--work-dir", str(work)]
    print(f"Starting {product}: {info['tp']}", flush=True)
    with (work / "run.log").open("w", encoding="utf-8") as log:
        result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=False)
    print(f"Finished {product}: exit {result.returncode} (log {work / 'run.log'})", flush=True)
    return result.returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--max-rows", type=int, default=150000)
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    if args.days <= 0 or args.max_rows <= 0 or not 1 <= args.workers <= 3:
        parser.error("days and max-rows must be positive; workers must be between 1 and 3")
    registry = json.loads(PRODUCTS.read_text(encoding="utf-8"))
    products = registry["products"]
    now = dt.datetime.now()
    stamp = now.strftime("%Y%m%d")
    run_dir = args.output / "_work" / f"family_refresh_{now:%Y%m%d_%H%M%S}"
    run_dir.mkdir(parents=True, exist_ok=False)
    (run_dir / "selected_products.json").write_text(json.dumps(registry, indent=2), encoding="utf-8")
    print(f"Run directory: {run_dir}", flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {executor.submit(run_product, product, info, run_dir, args.days, args.max_rows): product
                   for product, info in products.items()}
        failures = []
        for future in concurrent.futures.as_completed(futures):
            product = futures[future]
            try:
                if future.result() != 0:
                    failures.append(product)
            except Exception as exc:
                print(f"{product}: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
                failures.append(product)
    if failures:
        print(f"Family refresh failed for {', '.join(failures)}; no snapshots promoted.", file=sys.stderr)
        return 1
    try:
        snapshots = [validate_snapshot(run_dir / product, product, info, stamp, args.max_rows)
                     for product, info in products.items()]
        # Never overwrite an existing same-day generation. Manifest files are written last;
        # consumers use their presence as the completion marker.
        for files in snapshots:
            for source in files:
                if (args.output / source.name).exists():
                    raise FileExistsError(f"refusing to overwrite existing snapshot: {source.name}")
        for files in snapshots:
            for source in files:
                dest = args.output / source.name
                temp = dest.with_name(dest.name + ".tmp")
                shutil.copyfile(source, temp)
                os.replace(temp, dest)
                print(f"Promoted {dest.name}", flush=True)
    except (OSError, ValueError, KeyError) as exc:
        print(f"Family snapshot verification/promotion failed: {exc}", file=sys.stderr)
        return 2
    print(f"All {len(products)} family snapshots promoted successfully.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
