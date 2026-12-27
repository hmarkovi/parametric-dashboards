#!/usr/bin/env python
"""Pull per-unit hardware attributes for NVLAX units from AQUA UNITS_LIST.

This version keeps session-level Classhot rows instead of collapsing a unit to one
row. It can be restricted to exact Program Name_CLASSHOT values and writes a
machine-readable coverage manifest beside the final CSV.

AQUA UNITS_LIST fields exposed here:
  Testing_Entity             -> Machine / Testing Entity
  Testing_Entity_Type        -> Tester type (normally HDMX for HDMT)
  Unit_Tester_ID             -> HDMT Tester ID
  Thermal_Head_ID            -> Thermal Head ID
  Cell_ID                    -> Cell ID (may be blank)
  Tester_Interface_Unit_ID   -> Interface unit / TIU load-board identity
  TIU_Personality_Card_ID    -> TIU personality card
  Socket_ID                  -> Socket

Actuation Pan is not accepted by AQUA as a Session Data field and is not returned
by AQUA UNITS_LIST. It is intentionally marked unavailable rather than inferred.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import subprocess
import sys
from datetime import datetime

import pandas as pd

DEFAULT_DATA_DIR = r"R:\Products\NVL\NVL-AX\Weekly data pull\By-Class-TP-final"
DEFAULT_OUT_DIR = r"R:\Products\NVL\NVL-AX\Weekly data pull\SAAT_shift_analysis"
DEFAULT_EXE = os.path.join(os.environ.get("LOCALAPPDATA", ""), "NVLAX", "AquaCmdLine", "AquaCmdLine.exe")

AVAILABLE_HW_COLUMNS = [
    "Visual_ID", "Lot", "Substructure_ID", "Start_Date_Time", "End_Date_Time",
    "Lots_Seq_Key", "Unit_Testing_Seq_Key", "Program_Name", "Testing_Entity",
    "Testing_Entity_Type", "Unit_Tester_ID", "Thermal_Head_ID", "Cell_ID",
    "Tester_Interface_Unit_ID", "TIU_Personality_Card_ID", "Socket_ID",
]


def collect_visual_ids(data_dir: str, exact_programs: list[str]) -> list[str]:
    expected = {p.strip().upper() for p in exact_programs if p.strip()}
    vids: set[str] = set()
    for path in sorted(glob.glob(os.path.join(data_dir, "NVLAX*.csv"))):
        frame = pd.read_csv(path, low_memory=False, dtype=str, usecols=lambda c: c.upper() in {
            "VISUAL_ID", "VISUALID", "VISUAL_ID", "PROGRAM NAME_CLASSHOT", "PROGRAM_NAME_CLASSHOT"
        })
        program_cols = [c for c in frame.columns if c.upper().replace(" ", "_") in {
            "PROGRAM_NAME_CLASSHOT", "PROGRAMNAME_CLASSHOT"
        }]
        vid_col = next((c for c in frame.columns if c.upper() == "VISUAL_ID"), None)
        if vid_col is None:
            continue
        if expected:
            if not program_cols:
                continue
            program_col = program_cols[0]
            frame = frame[frame[program_col].fillna("").str.strip().str.upper().isin(expected)]
        vids.update(frame[vid_col].dropna().astype(str).str.strip())
    return sorted(v for v in vids if v)


def run_batch(exe: str, server: str, vids: list[str], raw_path: str, timeout_s: int) -> None:
    command = [
        exe, "-aquaserver", server, "-outputfilename", raw_path,
        "-analysisType", "UNITS_LIST", "-visualIds", ",".join(vids), "-operations", "6248",
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout_s, check=False)
    if result.returncode != 0 or not os.path.isfile(raw_path):
        raise RuntimeError(f"AQUA batch failed (rc={result.returncode}): {result.stdout[-400:]} {result.stderr[-400:]}")


def first_present(row: pd.Series, names: list[str]) -> str:
    for name in names:
        if name in row.index:
            value = row[name]
            if pd.notna(value) and str(value).strip():
                return str(value).strip()
    return ""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default=DEFAULT_DATA_DIR)
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    parser.add_argument("--aqua-exe", default=DEFAULT_EXE)
    parser.add_argument("--aqua-server", default="GER")
    parser.add_argument("--batch-size", type=int, default=400)
    parser.add_argument("--timeout-s", type=int, default=1800)
    parser.add_argument("--exact-program", action="append", default=[],
                        help="Exact Program Name_CLASSHOT value; repeat for multiple programs")
    args = parser.parse_args()

    if not os.path.isfile(args.aqua_exe):
        print(f"AquaCmdLine not found: {args.aqua_exe}", file=sys.stderr)
        return 2

    raw_dir = os.path.join(args.out_dir, "_hw_raw")
    os.makedirs(raw_dir, exist_ok=True)

    vids = collect_visual_ids(args.data_dir, args.exact_program)
    batches = [vids[i:i + args.batch_size] for i in range(0, len(vids), args.batch_size)]
    print(f"{len(vids)} Visual IDs, {len(batches)} batches")

    frames = []
    for index, batch in enumerate(batches, start=1):
        raw_path = os.path.join(raw_dir, f"units_list_batch_{index:03d}.csv")
        if not (os.path.isfile(raw_path) and os.path.getsize(raw_path) > 0):
            print(f"[{index}/{len(batches)}] pulling {len(batch)} units", flush=True)
            run_batch(args.aqua_exe, args.aqua_server, batch, raw_path, args.timeout_s)
        else:
            print(f"[{index}/{len(batches)}] reuse {raw_path}", flush=True)
        frames.append(pd.read_csv(raw_path, low_memory=False, dtype=str))

    if not frames:
        print("No Visual IDs selected", file=sys.stderr)
        return 3

    raw = pd.concat(frames, ignore_index=True)
    mask = (raw["SubFlowStep"].fillna("").str.upper() == "CLASSHOT") & (raw["Operation"].fillna("").astype(str) == "6248")
    hw = raw.loc[mask].copy()

    expected = {p.strip().upper() for p in args.exact_program if p.strip()}
    if expected and "Program_Name" in hw.columns:
        hw = hw[hw["Program_Name"].fillna("").str.strip().str.upper().isin(expected)].copy()
    elif expected:
        program_col = next((c for c in hw.columns if c.lower().replace(" ", "_") == "program_name"), None)
        if program_col:
            hw = hw[hw[program_col].fillna("").str.strip().str.upper().isin(expected)].copy()

    projected = pd.DataFrame()
    mapping = {
        "Visual_ID": ["Visual_ID", "VISUAL_ID"],
        "Lot": ["Lot", "LOT", "LotFromFs", "LOTFROMFS"],
        "Substructure_ID": ["Substructure_ID", "Substructure Id", "SUBSTRUCTURE_ID"],
        "Start_Date_Time": ["Start_Date_Time", "LOTS Start Date Time", "LOTS_Start_Date_Time"],
        "End_Date_Time": ["End_Date_Time", "LOTS End Date Time", "LOTS_End_Date_Time"],
        "Lots_Seq_Key": ["LOTS_Seq_Key", "LOTS Seq Key", "LOTS Seq_Key"],
        "Unit_Testing_Seq_Key": ["Unit_Testing_Seq_Key", "Unit Testing Seq Key", "Unit_Testing_Seq_Key"],
        "Program_Name": ["Program_Name", "Program Name", "Program Name_CLASSHOT", "PROGRAM NAME_CLASSHOT"],
        "Testing_Entity": ["Testing_Entity", "Testing Entity"],
        "Testing_Entity_Type": ["Testing_Entity_Type", "Testing Entity Type"],
        "Unit_Tester_ID": ["Unit_Tester_ID", "Unit Tester ID"],
        "Thermal_Head_ID": ["Thermal_Head_ID", "Thermal_Head_Id", "Thermal Head Id", "Thermal Head ID"],
        "Cell_ID": ["Cell_ID", "Cell Id", "Cell ID"],
        "Tester_Interface_Unit_ID": ["Tester_Interface_Unit_ID", "Tester Interface Unit ID", "Tester_Interface_Unit_ID"],
        "TIU_Personality_Card_ID": ["TIU_Personality_Card_ID", "TIU Personality Card ID", "TIU_Personality_Card_Id"],
        "Socket_ID": ["Socket_ID", "Socket Id", "Socket ID"],
    }
    for target, candidates in mapping.items():
        projected[target] = [first_present(row, candidates) for _, row in hw.iterrows()]

    key_cols = [c for c in ["Visual_ID", "Lot", "Lots_Seq_Key", "Unit_Testing_Seq_Key", "Substructure_ID", "End_Date_Time"] if c in projected]
    projected = projected.sort_values([c for c in key_cols if c]).drop_duplicates(subset=key_cols, keep="last")

    suffix = "exact_" + "_".join(p.replace("*", "ALL") for p in args.exact_program) if args.exact_program else datetime.now().strftime("%Y%m%d")
    out_csv = os.path.join(args.out_dir, f"HW_attributes_{suffix}_{datetime.now():%Y%m%d}.csv")
    coverage_json = os.path.join(args.out_dir, f"HW_attributes_{suffix}_{datetime.now():%Y%m%d}_coverage.json")
    projected.to_csv(out_csv, index=False)

    coverage = {}
    for field in AVAILABLE_HW_COLUMNS:
        if field in projected:
            coverage[field] = {
                "populated_rows": int(projected[field].fillna("").astype(str).str.strip().ne("").sum()),
                "total_rows": int(len(projected)),
            }
    report = {
        "created": datetime.now().isoformat(),
        "exact_programs": args.exact_program,
        "selected_visual_ids": len(vids),
        "returned_classhot_rows": int(len(projected)),
        "returned_distinct_visual_ids": int(projected["Visual_ID"].nunique()) if "Visual_ID" in projected else 0,
        "coverage": coverage,
        "unavailable_fields": ["Actuation Pan", "HDMT Actuation Pan / Pan ID"],
        "output_csv": out_csv,
    }
    with open(coverage_json, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)

    print(f"Wrote {len(projected)} rows to {out_csv}")
    print(f"Coverage report: {coverage_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
