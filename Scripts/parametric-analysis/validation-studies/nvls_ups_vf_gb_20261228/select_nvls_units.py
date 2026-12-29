from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path


DEFAULT_SOURCE = Path(
    r"R:\Products\NVL\NVL-AX\Weekly data pull\2026_41_NVLS_NVLHX_data_comper.csv"
)
DEFAULT_OUTPUT = Path(
    r"R:\Products\NVL\NVL-AX\Analysis\NVLS763C0H03U30S645_UPSVF_GB_500_20261228"
)
DEFAULT_SEED = "20261228-NVLS7-500"
PRODUCT_COLUMN = "prod"
PRODUCT_VALUE = "NVLS7"
VISUAL_ID_COLUMN = "VISUAL_ID"


def ranked_id(seed: str, visual_id: str) -> bytes:
    """Version-independent deterministic pseudorandom rank for one unit ID."""
    return hashlib.sha256(f"{seed}\0{visual_id}".encode("utf-8")).digest()


def select_units(source: Path, output_dir: Path, sample_size: int, seed: str) -> dict:
    if not source.is_file():
        raise FileNotFoundError(f"Source CSV not found: {source}")

    records: dict[str, dict[str, set[str]]] = defaultdict(
        lambda: {"programs": set(), "lots": set(), "operations": set(), "end_times": set()}
    )
    product_rows = 0

    with source.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader, None)
        if not header:
            raise ValueError("The source CSV is empty.")
        index = {name: position for position, name in enumerate(header)}
        required = [PRODUCT_COLUMN, VISUAL_ID_COLUMN]
        missing = [name for name in required if name not in index]
        if missing:
            raise ValueError(f"Source is missing required columns: {', '.join(missing)}")
        optional = {
            name: index.get(name)
            for name in (
                "Program_Name_CLASSHOT",
                "Lot_CLASSHOT",
                "Operation_CLASSHOT",
                "LOTS_End_Date_Time_CLASSHOT",
            )
        }

        for row in reader:
            if len(row) <= max(index[PRODUCT_COLUMN], index[VISUAL_ID_COLUMN]):
                continue
            if row[index[PRODUCT_COLUMN]].strip().upper() != PRODUCT_VALUE:
                continue
            product_rows += 1
            visual_id = row[index[VISUAL_ID_COLUMN]].strip()
            if not visual_id:
                continue
            entry = records[visual_id]
            for key, column_index in optional.items():
                if column_index is not None and column_index < len(row):
                    value = row[column_index].strip()
                    if value:
                        if key == "Program_Name_CLASSHOT":
                            entry["programs"].add(value)
                        elif key == "Lot_CLASSHOT":
                            entry["lots"].add(value)
                        elif key == "Operation_CLASSHOT":
                            entry["operations"].add(value)
                        elif key == "LOTS_End_Date_Time_CLASSHOT":
                            entry["end_times"].add(value)

    candidate_ids = sorted(records)
    if len(candidate_ids) < sample_size:
        raise ValueError(
            f"Requested {sample_size} unique Visual IDs, but only {len(candidate_ids)} "
            f"are eligible for prod={PRODUCT_VALUE}."
        )

    selected_ids = sorted(candidate_ids, key=lambda vid: (ranked_id(seed, vid), vid))[:sample_size]
    selected_ids.sort()
    output_dir.mkdir(parents=True, exist_ok=True)

    sample_csv = output_dir / "selected_visual_ids.csv"
    with sample_csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "VISUAL_ID",
                "Source_Program_Name_CLASSHOT",
                "Source_Lot_CLASSHOT",
                "Source_Operation_CLASSHOT",
                "Source_LOTS_End_Date_Time_CLASSHOT",
            ]
        )
        for visual_id in selected_ids:
            entry = records[visual_id]
            writer.writerow(
                [
                    visual_id,
                    ";".join(sorted(entry["programs"])),
                    ";".join(sorted(entry["lots"])),
                    ";".join(sorted(entry["operations"])),
                    ";".join(sorted(entry["end_times"])),
                ]
            )

    ids_txt = output_dir / "selected_visual_ids.txt"
    ids_txt.write_text("\n".join(selected_ids) + "\n", encoding="utf-8")
    arg_txt = output_dir / "visual_ids_argument.txt"
    arg_txt.write_text(",".join(selected_ids), encoding="utf-8")

    stat = source.stat()
    manifest = {
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "source_csv": str(source),
        "source_size_bytes": stat.st_size,
        "source_modified_local": datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(),
        "filter": {"column": PRODUCT_COLUMN, "value": PRODUCT_VALUE},
        "source_rows_matching_product": product_rows,
        "unique_visual_ids_matching_product": len(candidate_ids),
        "sample_size": sample_size,
        "seed": seed,
        "ranking": "SHA-256(seed + NUL + VisualID), ascending; stable across Python versions",
        "sample_csv": str(sample_csv),
        "visual_ids_txt": str(ids_txt),
        "visual_ids_argument_txt": str(arg_txt),
        "notes": [
            "Sample is across all program names represented for prod=NVLS7 in the source; no program, lot, or operation stratification was applied.",
            "Selected IDs are distinct and sorted lexicographically in output files after deterministic random ranking.",
            "The source does not contain the requested program NVLS763C0H03U30S645; AQUA pull should use the explicitly requested program filter and report IDs with no matching data.",
        ],
    }
    manifest_path = output_dir / "sample_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Select a reproducible random NVLS Visual ID sample.")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--sample-size", type=int, default=500)
    parser.add_argument("--seed", default=DEFAULT_SEED)
    args = parser.parse_args()

    if args.sample_size < 1:
        parser.error("--sample-size must be at least 1")
    manifest = select_units(args.source, args.output_dir, args.sample_size, args.seed)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
