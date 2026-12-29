"""Compare a caller-supplied Atom core-order hypothesis against AQUA FV data.

Output is review evidence, not an approved core mapping or production update.
Only exact matching frequencies are compared; conflicting FV segments are
reported instead of silently choosing one. Input and output must be distinct.
"""
from __future__ import annotations

import argparse
import csv
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

from tracking_rollup_preview import parse_fv_segments

csv.field_size_limit(2**31 - 1)
RAW_COLUMN = "VA-IN-NA-GSDS_D_S::UPSVFPASSFLOW_U1PU5_CLASSHOT"
FV_COLUMN = "VA-NA-ATA{core:02d}-FV_MODEL_FINAL[SSE]_CLASSHOT"
FIELDS = ("program", "lot", "visual_id", "domain", "fv_core", "raw_position_zero_based",
          "frequency_ghz", "raw_vmin_v", "fv_final_v", "guardband_mv", "status")


def parse_atom_ups(raw: str) -> dict[Decimal, list[Decimal | None]]:
    groups = [part for part in raw.split("_") if part.startswith("AT:")]
    if len(groups) != 1:
        raise ValueError("Exactly one AT domain is required in the UPS string")
    out = {}
    for pair in groups[0][3:].split("%"):
        pieces = pair.split("^")
        if len(pieces) != 2:
            raise ValueError("Malformed UPS frequency pair")
        try:
            freq = Decimal(pieces[0])
            values = [Decimal(x) for x in pieces[1].split("V")]
        except InvalidOperation as exc:
            raise ValueError("Non-numeric UPS value") from exc
        if not freq.is_finite() or freq <= 0 or any(not v.is_finite() for v in values):
            raise ValueError("Invalid UPS frequency or voltage")
        if freq in out:
            raise ValueError("Duplicate UPS frequency")
        out[freq] = [v if v > 0 else None for v in values]
    return out


def evidence(row: dict, program: str, positions: list[int]) -> list[dict]:
    if row.get("Program Name_CLASSHOT") != program:
        raise ValueError("Program differs from the requested exact TP")
    if len(positions) != 4 or sorted(positions) != [0, 1, 2, 3]:
        raise ValueError("Four distinct raw positions 0 through 3 are required")
    ups = parse_atom_ups(row[RAW_COLUMN])
    output = []
    for core, raw_position in enumerate(positions):
        segments = parse_fv_segments(row[FV_COLUMN.format(core=core)])
        for freq, raw_values in sorted(ups.items()):
            if len(raw_values) != 4:
                raise ValueError("UPS Atom values do not contain exactly four positions")
            fv_values = {part[freq] for part in segments if freq in part}
            status = "candidate_mapping_unverified"
            fv = next(iter(fv_values)) if len(fv_values) == 1 else None
            if not fv_values:
                status = "fv_frequency_missing"
            elif len(fv_values) > 1:
                status = "conflicting_fv_segments"
            raw_value = raw_values[raw_position]
            if raw_value is None:
                status = "raw_vmin_missing"
            output.append({"program": program, "lot": row.get("Lot_CLASSHOT", ""),
                           "visual_id": row.get("VISUAL_ID", ""), "domain": "AT",
                           "fv_core": f"ATA{core:02d}", "raw_position_zero_based": raw_position,
                           "frequency_ghz": str(freq), "raw_vmin_v": "" if raw_value is None else str(raw_value),
                           "fv_final_v": "" if fv is None else str(fv),
                           "guardband_mv": "" if fv is None or raw_value is None else str((fv - raw_value) * 1000),
                           "status": status})
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--program", required=True)
    parser.add_argument("--raw-positions", required=True,
                        help="Hypothesis: zero-based raw UPS positions for ATA00, ATA01, ATA02, ATA03")
    parser.add_argument("--allow-multiple", action="store_true", help="Generate evidence for every matching input unit")
    args = parser.parse_args()
    positions = [int(x) for x in args.raw_positions.split(",")]
    if args.input.resolve() == args.output.resolve() or args.output.exists():
        raise ValueError("Refusing to overwrite an input or existing output")
    with args.input.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if reader.fieldnames is None or len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise ValueError("Missing or duplicate CSV headers")
        rows = list(reader)
    if not args.allow_multiple and len(rows) != 1:
        raise ValueError("This investigation requires exactly one input unit")
    counts: Counter[str] = Counter()
    errors: Counter[str] = Counter()
    result = []
    for row in rows:
        if row.get("Program Name_CLASSHOT") != args.program:
            raise ValueError("Input contains a different TP; refusing to mix programs")
        if not row.get(RAW_COLUMN):
            counts["units_missing_atom_ups"] += 1
            continue
        try:
            entries = evidence(row, args.program, positions)
        except (ValueError, KeyError) as exc:
            errors[f"{type(exc).__name__}: {exc}"] += 1
            continue
        counts["units_processed"] += 1
        counts.update("row_" + item["status"] for item in entries)
        result.extend(entries)
    if not result:
        raise ValueError(f"No usable evidence generated: {dict(errors)}")
    with args.output.open("x", encoding="utf-8", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(result)
    print(f"Input rows: {len(rows)}; candidate rows: {len(result)}; counts: {dict(counts)}; errors: {dict(errors)}; output: {args.output}")


if __name__ == "__main__":
    main()