"""Read-only source inventory for a future NVLAX tracking-table rollup.

This is deliberately not imported by the production report.  It never updates
input files, notes, published reports, or the AQUA configuration.  Candidate
workbook values are evidence, not approved targets or matched comparisons.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import math
import re
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

import openpyxl

csv.field_size_limit(2**31 - 1)
MODEL_SHEET = "Parametric_Dashboard"
MODEL_DEFAULT = Path(r"R:\Products\NVL\NVL-AX\PreSi models\Copy of NVL_AX_PARAMETRIC_DATA_26WW46.xlsx")
OUTPUT_DEFAULT = Path(r"R:\Products\NVL\NVL-AX\Parametric tools automation\Parametric dashboard")
PROGRAM_COL = "Program Name_CLASSHOT"
FV_RX = re.compile(r"FV_MODEL", re.I)
UPS_RX = re.compile(r"UPSVFPASSFLOW", re.I)
CDYN_RX = re.compile(r"CDYN", re.I)
SICC_RX = re.compile(r"SICC", re.I)
PRESI_SUPPLEMENT_PATH = Path(__file__).resolve().parents[3] / "local_review" / "presi_sicc_mapping" / "presi_sicc_supplement.csv"


def parse_fv_segments(value: str) -> list[dict[Decimal, Decimal]]:
    """Return positional FV segments without assigning them to cores or flows.

    Empty positions are retained. Malformed pairs and duplicate frequencies are
    rejected rather than silently discarded or matched to a raw UPS value.
    """
    if not isinstance(value, str):
        raise ValueError("FV_MODEL must be a string")
    result = []
    for segment in value.split("~"):
        points: dict[Decimal, Decimal] = {}
        if segment.strip():
            for pair in segment.split("%"):
                fields = pair.strip().split("^")
                if len(fields) != 2:
                    raise ValueError("malformed FV frequency/value pair")
                try:
                    freq, voltage = (Decimal(part.strip()) for part in fields)
                except InvalidOperation as exc:
                    raise ValueError("non-numeric FV frequency/value pair") from exc
                if voltage == Decimal(-9999) and freq.is_finite() and freq > 0:
                    continue  # AQUA's missing-result sentinel is not a measured voltage.
                if not freq.is_finite() or not voltage.is_finite() or freq <= 0 or voltage <= 0:
                    raise ValueError("invalid FV frequency or voltage")
                if freq in points:
                    raise ValueError("duplicate FV frequency in a segment")
                points[freq] = voltage
        result.append(points)
    return result


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def calculate_guardband_mv(fv_string: str, frequency_ghz: str, raw_vmin_v: str, segment_index: int) -> Decimal:
    """Compute final minus raw voltage for a caller-verified core/flow segment.

    The caller must independently verify that both measurements represent the
    same unit, domain, core, test and operating conditions. Segment indices are
    deliberately not inferred from their position in the AQUA string.
    """
    segments = parse_fv_segments(fv_string)
    if not isinstance(segment_index, int) or isinstance(segment_index, bool) or not 0 <= segment_index < len(segments):
        raise ValueError("An existing explicitly verified FV segment is required")
    try:
        freq, raw = Decimal(frequency_ghz), Decimal(raw_vmin_v)
    except InvalidOperation as exc:
        raise ValueError("Frequency and raw Vmin must be numeric") from exc
    if not freq.is_finite() or not raw.is_finite() or freq <= 0 or raw <= 0:
        raise ValueError("Frequency and raw Vmin must be finite and positive")
    if freq not in segments[segment_index]:
        raise ValueError("Frequency missing from selected FV segment; interpolation is not allowed")
    return (segments[segment_index][freq] - raw) * Decimal(1000)


def read_model(path: Path) -> list[dict]:
    book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = book[MODEL_SHEET]
        if tuple(sheet.cell(5, col).value for col in (1, 2, 3)) != ("SOCKET", "PARAMETER", "Domain"):
            raise ValueError("Unexpected PreSi workbook column headers")
        if str(sheet["F6"].value).strip().lower() != "typical":
            raise ValueError("PreSi F column is not marked typical")
        rows = []
        for values in sheet.iter_rows(min_row=7, values_only=False):
            socket, parameter, domain, variant, conditions, target = (cell.value for cell in values[:6])
            if str(parameter or "").strip().upper() not in {"SICC", "CDYN"}:
                continue
            numeric = isinstance(target, (int, float)) and not isinstance(target, bool) and math.isfinite(target)
            rows.append({"parameter": str(parameter).strip().upper(), "domain_source": str(domain or "").strip(),
                         "socket_source": str(socket or "").strip(), "variant": str(variant or "").strip(),
                         "conditions": str(conditions or "").strip(), "candidate_value": target if numeric else None,
                         "cell": f"{MODEL_SHEET}!F{values[0].row}",
                         "target_status": "unverified_model_approval_and_compatibility" if numeric else "missing_cached_target"})
        condition_rx = re.compile(
            r"(?:Vref\s*=\s*0?\.7\s*,\s*T\s*=\s*100\s*C(?:\s*,\s*TT)?|V1\s*=\s*0?\.7\s*V?\s*/\s*100\s*C)", re.IGNORECASE)
        if PRESI_SUPPLEMENT_PATH.is_file():
            with PRESI_SUPPLEMENT_PATH.open("r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle)
                required = {"parameter", "domain_source", "v1", "conditions", "source_file", "source_sheet", "source_cells"}
                if reader.fieldnames and required.issubset(reader.fieldnames):
                    for item in reader:
                        if str(item.get("include_sram", "")).strip().casefold() in {"1", "true", "yes", "y"}:
                            continue
                        if not condition_rx.search(str(item.get("conditions", ""))):
                            continue
                        if not all(str(item.get(k, "")).strip() for k in ("source_file", "source_sheet", "source_cells")):
                            continue
                        parameter = str(item.get("parameter", "")).strip().upper()
                        domain = str(item.get("domain_source", "")).strip().casefold()
                        if not parameter or not domain:
                            continue
                        for variant in ("v1", "v2"):
                            try:
                                value = float(str(item.get(variant, "")).strip())
                            except ValueError:
                                continue
                            if not math.isfinite(value) or value <= 0:
                                continue
                            target = next((r for r in rows if r["parameter"] == parameter and
                                           r["domain_source"].strip().casefold() == domain and
                                           r["variant"].strip().casefold() == variant), None)
                            if target is not None and target["candidate_value"] is None and parameter == "SICC":
                                target["candidate_value"] = value
                                target["cell"] = (f"supplement:{item['source_file']}!{item['source_sheet']}!"
                                                  f"{item['source_cells']}")
                                target["target_status"] = "supplemented_from_condition_validated_source"
        return rows
    finally:
        book.close()


def inventory_csv(path: Path, program: str) -> dict:
    """Count populated source columns only for an exact TP; never combine programs."""
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream)
        header = next(reader)
        if len(set(header)) != len(header):
            raise ValueError("Duplicate source column names; refusing ambiguous inventory")
        if PROGRAM_COL not in header:
            raise ValueError(f"Missing required exact program column: {PROGRAM_COL}")
        pidx = header.index(PROGRAM_COL)
        selected = [(i, name) for i, name in enumerate(header)
                    if any(rx.search(name) for rx in (FV_RX, UPS_RX, CDYN_RX, SICC_RX))]
        counts: Counter[str] = Counter()
        observed: Counter[str] = Counter()
        matched = 0
        for row in reader:
            if len(row) != len(header):
                raise ValueError("CSV row length differs from header; refusing ambiguous inventory")
            observed[row[pidx]] += 1
            if row[pidx] != program:
                continue
            matched += 1
            for index, name in selected:
                if row[index].strip():
                    counts[name] += 1
        if not matched:
            raise ValueError(f"No rows for exact test program {program!r}")
        return {"program": program, "matched_rows": matched,
                "observed_programs": dict(observed),
                "columns": [{"name": name, "nonempty_rows": counts[name]} for _, name in selected]}


def build_preview(model: Path, source: Path, program: str) -> dict:
    return {"created_utc": datetime.now(timezone.utc).isoformat(), "mode": "read-only-source-inventory",
            "program": program, "source_csv": str(source), "source_sha256": file_hash(source),
            "model": str(model), "model_sha256": file_hash(model), "model_sheet": MODEL_SHEET,
            "model_approval_status": "unverified", "tp_release_status": "unverified",
            "blockers": ["Model release/approval and operating-condition compatibility have not been verified.",
                         "TP release status, release timestamp, and latest-selection order have not been verified.",
                         "Source-to-model domain, socket, voltage, normalization and aggregation compatibility has not been verified.",
                         "FV segment-to-core/flow mapping has not been verified; no guardbands are calculated.",
                         "LFM/HFM/TFM classification has not been verified."],
            "candidate_model_rows": read_model(model), "source_inventory": inventory_csv(source, program)}


def render_html(data: dict) -> str:
    e = lambda value: html.escape(str(value), quote=True)
    rows = []
    for row in data["candidate_model_rows"]:
        candidate = "N/A" if row["candidate_value"] is None else str(row["candidate_value"])
        rows.append("<tr>" + "".join(f"<td>{e(x)}</td>" for x in (
            row["parameter"], row["domain_source"], row["variant"] + " " + row["conditions"],
            row["socket_source"], "N/A", "N/A", "N/A", "N/A", "", "", candidate, row["cell"], row["target_status"])) + "</tr>")
    cols = data["source_inventory"]["columns"]
    counts = {label: sum(1 for c in cols if regex.search(c["name"]) and c["nonempty_rows"])
              for label, regex in (("Vmin/UPS", UPS_RX), ("SICC", SICC_RX), ("CDYN", CDYN_RX), ("FV_MODEL", FV_RX))}
    return """<!doctype html><html lang="en"><meta charset="utf-8"><title>Tracking table source preview</title>
<style>body{font:14px Segoe UI,sans-serif;color:#152840;margin:28px}h1{font-size:24px}.notice{background:#fff3cd;padding:14px;border-left:5px solid #ca8b04}table{border-collapse:collapse;min-width:1200px}th,td{border:1px solid #ced8e2;padding:8px;vertical-align:top}th{background:#153758;color:white;position:sticky;top:0}tr:nth-child(even){background:#f3f7fa}.scroll{overflow:auto;max-height:70vh}.muted{color:#506278}</style>
<h1>NVLAX tracking table — source preview</h1><div class="notice"><strong>Not a production rollup.</strong> Approved targets, measured actuals, limiting modules and guardbands remain N/A until their source contracts are verified. No notes are written.</div>
<p>Exact TP: <strong>""" + e(data["program"]) + "</strong> · source rows: " + str(data["source_inventory"]["matched_rows"]) + " · model: " + e(Path(data["model"]).name) + "</p><p>Nonempty source columns: " + e(counts) + "</p><ul>" + "".join("<li>" + e(b) + "</li>" for b in data["blockers"]) + "</ul><p class='muted'>Candidate values are extracted directly from the workbook and are shown for source review only; they are not approved or matched targets. Vmin rows await verified flow classification.</p><div class='scroll'><table><thead><tr>" + "".join("<th>" + e(h) + "</th>" for h in ("Parameter", "Domain (source)", "Description", "Socket (source)", "Pre-Si target", "Post-Si actual", "Limiting module", "Total guardband [mV]", "Next steps", "Help needed", "Candidate model value", "Model cell", "Status")) + "</tr></thead><tbody>" + "".join(rows) + "</tbody></table></div></html>"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=MODEL_DEFAULT)
    parser.add_argument("--input-csv", type=Path, required=True)
    parser.add_argument("--program", required=True, help="Exact Program Name_CLASSHOT, not a prefix")
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DEFAULT)
    args = parser.parse_args()
    result = build_preview(args.model, args.input_csv, args.program)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    stem = "tracking_source_preview_" + re.sub(r"[^A-Za-z0-9_-]", "_", args.program)
    json_path, html_path = (args.output_dir / (stem + ext) for ext in (".json", ".html"))
    for output in (json_path, html_path):
        if output.resolve() in (args.model.resolve(), args.input_csv.resolve()):
            raise ValueError("Output must not replace an input")
        if output.exists():
            raise FileExistsError(f"Refusing to overwrite existing preview: {output}")
    json_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    html_path.write_text(render_html(result), encoding="utf-8")
    print(f"JSON: {json_path}\nHTML: {html_path}")


if __name__ == "__main__":
    main()