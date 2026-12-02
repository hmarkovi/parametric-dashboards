#!/usr/bin/env python
"""Parallel batched TRACE pull of every VminTC instance (+ _DTS/_vminFwCfg/_lp companions) for one CLASS job.

Uses trace-cli (get_test_results). Output CSV columns: JobName,TestName,ResultType,VisualId,Value.
Example:
  python pull_trace_vmin_dts_raw.py --job P6471630_6248_CLASSHOT --instances <get_test_instance_data csv> --out raw.csv
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

CLI = r"C:\Users\hmarkovi\AppData\Roaming\Code\User\globalStorage\forge-store\mcp-servers\trace-mcp\trace-cli.exe"


def call(job: dict, names: list[str], endpoint: str, tag: str):
    args = Path(tempfile.gettempdir()) / f"trace_pull_{tag}.json"
    args.write_text(json.dumps({"jobs": [job], "testInstanceNames": names}))
    env = dict(os.environ, TRACE_MCP_ENDPOINT=endpoint)
    t0 = time.time()
    p = subprocess.run([CLI, "invoke", "--tool", "get_test_results", "--args", f"@{args}"],
                       capture_output=True, text=True, env=env)
    if p.returncode != 0:
        return tag, None, f"exit={p.returncode} {p.stdout[:200]} {p.stderr[:200]}", time.time() - t0
    j = json.loads(p.stdout)
    return tag, j.get("filePath"), j.get("warning") or j.get("errorMessage") or "", time.time() - t0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", required=True)
    ap.add_argument("--instances", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--site", default="PG")
    ap.add_argument("--datasource", default="CLASSHDMT")
    ap.add_argument("--endpoint", default="trace-mcp.hmarkovi.22576")
    ap.add_argument("--batch", type=int, default=20)
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()

    inst = pd.read_csv(a.instances, dtype=str, keep_default_na=False)
    inst = inst[(inst.RowType == "Instance") & (inst.TemplateName == "VminTC") & (inst.IsBypassed != "True")]
    names = sorted(set(inst.TestName))
    batches = [names[i:i + a.batch] for i in range(0, len(names), a.batch)]
    job = {"name": a.job, "source": "Class", "site": a.site, "dataSource": a.datasource}
    print(f"instances={len(names)} batches={len(batches)} workers={a.workers}", flush=True)

    parts, fails = [], []
    with ThreadPoolExecutor(a.workers) as ex:
        futs = [ex.submit(call, job, b, a.endpoint, f"b{i}") for i, b in enumerate(batches)]
        for n, f in enumerate(futs, 1):
            tag, path, msg, dt = f.result()
            if not path:
                fails.append((tag, msg))
                print(f"{n}/{len(batches)} {tag} FAILED {msg}", flush=True)
                continue
            df = pd.read_csv(path, dtype=str, keep_default_na=False)
            parts.append(df)
            Path(path).unlink(missing_ok=True)
            print(f"{n}/{len(batches)} {tag} rows={len(df)} {dt:.0f}s {msg}", flush=True)
    raw = pd.concat(parts, ignore_index=True).drop_duplicates()
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    raw.to_csv(a.out, index=False)
    print(f"done rows={len(raw)} units={raw.VisualId.nunique()} tests={raw.TestName.nunique()} failed_batches={len(fails)} -> {a.out}")


if __name__ == "__main__":
    main()
