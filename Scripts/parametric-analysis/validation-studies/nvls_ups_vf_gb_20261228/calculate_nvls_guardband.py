from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd


DEFAULT_RAW = Path(
    r"R:\Products\NVL\NVL-AX\Analysis\NVLS763C0H03U30S645_UPSVF_GB_500_20261228\ups_vf_model_final_source_lots_raw.csv"
)
DEFAULT_SAMPLE_IDS = Path(
    r"R:\Products\NVL\NVL-AX\Analysis\NVLS763C0H03U30S645_UPSVF_GB_500_20261228\selected_visual_ids.txt"
)
DEFAULT_OUTPUT_DIR = Path(
    r"R:\Products\NVL\NVL-AX\Analysis\NVLS763C0H03U30S645_UPSVF_GB_500_20261228"
)
DEFAULT_TRACKING_MODULE = Path(
    r"C:\Users\hmarkovi\Downloads\parametric-dashboards\Scripts\parametric-analysis\parametric-tabs\tracking_table.py"
)
DEFAULT_DTS_HELPER = Path(
    r"C:\Users\hmarkovi\Downloads\parametric-dashboards\Scripts\parametric-analysis\ilas\build-nvlax-dts-matplotlib.py"
)
VMIN_RX = re.compile(
    r"UPSVFPASSFLOW_(?P<pu>U1PU\d+)_CLASSHOT_(?P<dom>[A-Za-z0-9]+)_"
    r"(?P<freq>\d+(?:\.\d+)?)_(?P<core>\d+)$",
    re.IGNORECASE,
)

EXCLUDED_DOMAINS: set[str] = set()  # Matches the current NVLAX build_parametric_tabs.py default.

def import_module_from_path(module_name: str, module_path: Path):
    if not module_path.is_file():
        raise FileNotFoundError(f"Required NVLAX method module not found: {module_path}")
    module_directory = str(module_path.parent)
    if module_directory not in sys.path:
        sys.path.insert(0, module_directory)
    spec = importlib.util.spec_from_file_location(module_name, module_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load module from {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def first_column(frame: pd.DataFrame, candidates: tuple[str, ...]) -> str | None:
    by_upper = {str(column).strip().upper(): column for column in frame.columns}
    for candidate in candidates:
        found = by_upper.get(candidate.upper())
        if found is not None:
            return found
    return None


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Calculate NVLS UPS/VF model guardband using the established NVLAX tracking method."
    )
    parser.add_argument("--raw-csv", type=Path, default=DEFAULT_RAW)
    parser.add_argument(
        "--sample-ids",
        type=Path,
        default=DEFAULT_SAMPLE_IDS,
        help="Selected Visual ID file used to restrict lot-pulled rows to the 500-unit cohort.",
    )
    parser.add_argument(
        "--all-rows",
        action="store_true",
        help="Use every row in the input CSV instead of applying the selected Visual ID filter.",
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--tracking-module", type=Path, default=DEFAULT_TRACKING_MODULE)
    parser.add_argument("--dts-helper", type=Path, default=DEFAULT_DTS_HELPER)
    parser.add_argument(
        "--program-name",
        default=None,
        help="Optional exact CLASSHOT program filter; omit to preserve separate program groups in the selected-ID sample.",
    )
    args = parser.parse_args()

    if not args.raw_csv.is_file():
        raise FileNotFoundError(f"AQUA raw CSV not found: {args.raw_csv}")
    tracking_table = import_module_from_path("nvlax_tracking_table", args.tracking_module)
    dts_helpers = import_module_from_path("nvlax_dts_helpers", args.dts_helper)

    if not args.all_rows and not args.sample_ids.is_file():
        raise FileNotFoundError(f"Selected Visual ID file not found: {args.sample_ids}")
    sample_ids = None if args.all_rows else {
        value.strip().upper()
        for value in args.sample_ids.read_text(encoding="utf-8-sig").splitlines()
        if value.strip()
    }
    frame = pd.read_csv(args.raw_csv, dtype=str, encoding="utf-8-sig", low_memory=False)
    vid_col = first_column(frame, ("VISUAL_ID", "Visual ID", "VisualId", "VISUALID"))
    program_col = first_column(
        frame,
        ("Program Name_CLASSHOT", "Program_Name_CLASSHOT", "Program Name", "PROGRAM_NAME"),
    )
    if vid_col is None:
        raise ValueError("AQUA CSV does not contain a recognizable Visual ID column.")
    if program_col is None:
        raise ValueError("AQUA CSV does not contain a recognizable CLASSHOT program-name column.")

    frame["_VID_NORMALIZED"] = frame[vid_col].fillna("").astype(str).str.strip().str.upper()
    frame["_PROGRAM_NORMALIZED"] = frame[program_col].fillna("").astype(str).str.strip().str.upper()
    sampled = (
        frame[frame["_VID_NORMALIZED"].isin(sample_ids)].copy()
        if sample_ids is not None
        else frame.copy()
    )
    requested_program = args.program_name.strip().upper() if args.program_name else None
    exact = (
        sampled[sampled["_PROGRAM_NORMALIZED"] == requested_program].copy()
        if requested_program
        else sampled.copy()
    )

    vmin_cols = []
    for column in exact.columns:
        match = VMIN_RX.search(str(column))
        if match and match["dom"].upper() not in EXCLUDED_DOMAINS:
            vmin_cols.append(
                (
                    column,
                    match["pu"].upper(),
                    match["dom"].upper(),
                    float(match["freq"]),
                    int(match["core"]),
                )
            )

    fv_columns_by_domain: dict[str, list[str]] = {}
    if vmin_cols and not exact.empty:
        for domain_token in sorted({item[2] for item in vmin_cols}):
            spec = tracking_table.CORE_FV_MAP.get(domain_token)
            if not spec:
                continue
            token_fmt, variant, ncore = spec
            fv_columns = []
            for vector_core in sorted({item[4] - 1 for item in vmin_cols if item[2] == domain_token}):
                if vector_core >= ncore:
                    continue
                fv_core = ncore - 1 - vector_core
                name = token_fmt.format(core=fv_core) if "{core" in token_fmt else token_fmt
                column = f"VA-NA-{name}-FV_MODEL_FINAL[{variant}]_CLASSHOT"
                if column in exact.columns:
                    fv_columns.append(column)
            if fv_columns:
                fv_columns_by_domain[domain_token] = sorted(set(fv_columns))

    summary_rows = []
    if not exact.empty and vmin_cols:
        program_codes, program_values = pd.factorize(exact["_PROGRAM_NORMALIZED"], sort=True)
        gb, _with_fv = tracking_table.guardband(
            exact,
            program_codes,
            vmin_cols,
            dts_helpers.resolve_domain_name,
        )
        for (program_index_value, domain, frequency), (median_gb_mv, count) in sorted(
            gb.items(), key=lambda item: (item[0][1], item[0][2])
        ):
            summary_rows.append(
                {
                    "Program_Name_CLASSHOT": str(program_values[program_index_value]),
                    "Domain": domain,
                    "Frequency_GHz": frequency,
                    "Median_GB_mV": median_gb_mv,
                    "Contributing_Unit_Count": count,
                }
            )

    args.output_dir.mkdir(parents=True, exist_ok=True)
    summary_path = args.output_dir / "guardband_by_domain_frequency.csv"
    pd.DataFrame(
        summary_rows,
        columns=[
            "Program_Name_CLASSHOT",
            "Domain",
            "Frequency_GHz",
            "Median_GB_mV",
            "Contributing_Unit_Count",
        ],
    ).to_csv(summary_path, index=False, encoding="utf-8-sig")

    manifest = {
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "status": "complete" if summary_rows else "no_guardband_rows",
        "program_filter": requested_program,
        "raw_csv": str(args.raw_csv),
        "sample_ids_file": str(args.sample_ids) if not args.all_rows else None,
        "requested_sample_id_count": (
            len(sample_ids) if sample_ids is not None else int(sampled["_VID_NORMALIZED"].nunique())
        ),
        "selection_source": (
            "explicit Visual ID file" if sample_ids is not None else "all rows in input CSV"
        ),
        "raw_csv_row_count": int(len(frame)),
        "rows_for_sampled_ids": int(len(sampled)),
        "rows_in_calculation_scope": int(len(exact)),
        "distinct_visual_ids_in_calculation_scope": int(exact["_VID_NORMALIZED"].nunique()) if not exact.empty else 0,
        "vmin_column_count": len(vmin_cols),
        "vmin_domains": sorted({item[2] for item in vmin_cols}),
        "fv_model_final_columns_by_vmin_domain": fv_columns_by_domain,
        "domain_resolver": str(args.dts_helper),
        "guardband_implementation": str(args.tracking_module),
        "method": {
            "per_unit_formula": "(FV_MODEL_FINAL voltage - carry-forward maximum prior valid UPS Vmin) * 1000 mV",
            "aggregation": "median by program, resolved domain, and frequency; count is contributing rows/units per the NVLAX tracker",
            "valid_vmin_range_exclusive_volts": [0.2, 1.8],
            "fv_parser": "NVLAX tracking_table.parse_fv: freq^V pairs, ignores -9999, retains a frequency only when all segments agree",
            "carry_forward": "maximum accumulated valid UPS Vmin as frequency increases, independently for vector core",
        },
        "summary_rows": len(summary_rows),
        "summary_csv": str(summary_path),
        "warnings": [],
    }
    if not sampled.empty:
        actual_programs = sorted(
            value for value in sampled["_PROGRAM_NORMALIZED"].dropna().unique().tolist() if value
        )
        manifest["program_names_found_for_sampled_ids"] = actual_programs
    if exact.empty:
        manifest["warnings"].append("No rows matched the selected calculation scope; no GB values were calculated.")
    if not vmin_cols and not exact.empty:
        manifest["warnings"].append(
            "Exact-program rows exist, but no UPS columns matched the NVLAX Vmin column pattern."
        )
    if vmin_cols and not fv_columns_by_domain:
        manifest["warnings"].append(
            "UPS Vmin columns were found, but no matching FV_MODEL_FINAL columns were present for mapped domains."
        )

    manifest_path = args.output_dir / "guardband_run_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
