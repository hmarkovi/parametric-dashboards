"""Build a review-only NVLAX manager table for one exact test program.

Uses the confirmed carry-forward Vmin rule, fixed 10-column PPT-style schema,
F1 / near-0.65V HFM / highest-measured TFM selection, and a release-fingerprint
sidecar for future corner-map review. This tool never writes source data or
publishes a dashboard.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import math
import re
import statistics
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

import build_parametric_tabs as dashboard
import tracking_25m_dry_run as prior
from tracking_rollup_preview import file_hash, parse_fv_segments

csv.field_size_limit(2**31 - 1)
PROGRAM = prior.PROGRAM
SOURCE = prior.SOURCE
FV_INPUT = prior.FV_INPUT
MODEL = prior.MODEL
RELEASE = prior.RELEASE
OUTPUT_ROOT = prior.ROOT / "25m10_review_v4"
UPS_COLS = prior.UPS_COLS
HEADERS = ("Parameter", "Domain", "Description", "Socket", "Pre-Si target", "Post-Si actual",
           "Limiting module", "Total guardband [mV]", "Next steps", "Help needed")
DOMAIN_LABEL = {"AT": "Atom", "CR": "CR", "CCF": "Ring", "SAAT": "SA-Atom"}
# FV_MODEL token and model variant per raw UPS domain. Four-vector ordering was
# reviewed for Atom only; the same positional mapping is retained as a candidate
# for other 4-core domains and is explicitly flagged in provenance.
CORE_FV_MAP = {
    "AT": ("ATA{core:02d}", "SSE", 4), "CR": ("IAA{core:02d}", "SSE", 4),
    "CCF": ("CCFA", "SSE", 1), "GT": ("GT", "GTVPG", 1),
    "SAAT": ("LPATOMB", "SSE", 1), "SAC": ("CCLK", "SSE", 1),
    "SACD": ("DE", "SSE", 1), "SAIOC": ("IOCCLK", "SSE", 1),
    "SAME": ("MEDIA", "SSE", 1), "SAN": ("NCLK", "SSE", 1),
    "SAPS": ("IPU", "SSE", 1), "SAQ": ("QCLK", "SSE", 1),
    "SADPU": ("NPU", "SSE", 1), "SAVPU": (None, None, 1),
}
# Post-Si direct CDYN-at-reference tokens -> workbook CDYN V1 target rows.
CDYN_MODEL_ROWS = {
    "Core": ("Core", ("IAA00", "IAA01", "IAA02", "IAA03")),
    "Atom": ("AtomQuad", ("ATA00", "ATA01", "ATA02", "ATA03")),
    "SA-Atom": ("IceAtomQuad", ("LPATOMB",)),
    "GT": ("GT", ("GT",)),
}
CDYN_COL_RX = re.compile(r"^VA-NA-(?P<token>[A-Za-z0-9]+)-CDYN_TESTER_AT_REF_CLASSHOT$", re.I)
BIN_COLS = ("INTERFACE_BIN_CLASSHOT", "INTERFACE_BIN")
FUNC_BIN_COLS = ("FUNCTIONAL_BIN_CLASSHOT", "FUNCTIONAL_BIN")
BIN14_COLS = ("IS_BIN14",)


def _decimal_median(values: list[Decimal]) -> Decimal | None:
    return statistics.median(values) if values else None


def _fmt(value) -> str:
    if value is None or value == "":
        return "N/A"
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def is_bin14(row: dict) -> bool:
    for col in BIN14_COLS:
        if str(row.get(col, "")).strip().lower() in {"1", "true", "yes", "y"}:
            return True
    for col in FUNC_BIN_COLS:
        if re.fullmatch(r"14\d*(?:\.0)?", str(row.get(col, "")).strip()):
            return True
    for col in BIN_COLS:
        try:
            if Decimal(str(row.get(col, ""))) == Decimal(14):
                return True
        except InvalidOperation:
            pass
    return False


def is_bin14_source(row: dict) -> bool:
    return is_bin14(row)


def load_source_rows(path: Path) -> tuple[dict, list[str], dict]:
    """Stream only the current TP's necessary metrics and preserve all unit keys."""
    rows = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        header = reader.fieldnames or []
        if not header or len(header) != len(set(header)):
            raise ValueError("Source header is missing or duplicated")
        keys = ("VISUAL_ID", "Lot_CLASSHOT", "Program Name_CLASSHOT")
        if any(col not in header for col in keys):
            raise ValueError("Source file lacks required stable identity columns")
        cdyn_cols = [c for c in header if CDYN_COL_RX.fullmatch(c)]
        keep = set(keys) | set(UPS_COLS) | set(cdyn_cols) | set(BIN_COLS) | set(FUNC_BIN_COLS) | set(BIN14_COLS)
        keep |= {"Operation_CLASSHOT"}
        atref_cols = [c for c in header if re.fullmatch(r"VA-NA-[A-Za-z0-9]+-SICC_SYSTEM_AT_REF_CLASSHOT", c, re.I)]
        keep.update(atref_cols)
        for row in reader:
            if row.get("Program Name_CLASSHOT") != PROGRAM:
                continue
            k = tuple((row.get(c) or "").strip() for c in keys)
            if not all(k) or k in rows:
                raise ValueError("Source identity key is missing or duplicated")
            rows[k] = {c: row.get(c, "") for c in keep}
    if not rows:
        raise ValueError(f"No exact rows found for {PROGRAM}")
    return rows, cdyn_cols, {"source_rows": len(rows), "bin14_rows": sum(is_bin14(r) for r in rows.values()),
                             "analysis_rows": sum(not is_bin14(r) for r in rows.values()), "cdyn_columns": len(cdyn_cols)}


def load_fv_rows(path: Path, expected_keys: set) -> tuple[dict, int]:
    data = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        header = reader.fieldnames or []
        if not header or len(header) != len(set(header)):
            raise ValueError("AQUA FV header is missing or duplicated")
        fv_cols = [c for c in header if "FV_MODEL_FINAL[" in c and "_MAX_" not in c]
        fv_cols.extend(c for c in UPS_COLS if c in header and c not in fv_cols)
        for row in reader:
            k = prior.key(row)
            if not all(k) or k in data:
                raise ValueError("AQUA FV identity key is missing or duplicated")
            if k in expected_keys:
                data[k] = {c: row.get(c, "") for c in fv_cols}
    missing = expected_keys - data.keys()
    if missing:
        raise ValueError(f"AQUA FV pull lacks {len(missing)} source keys")
    return data, len(data)


def carry_forward(points: dict[Decimal, list[Decimal | None]], core_count: int,
                  core_order: dict[int, int] | None = None) -> dict[tuple[int, Decimal], Decimal]:
    """Cumulative maximum Vmin by increasing frequency, independently per core."""
    order = core_order or {i: core_count - 1 - i for i in range(core_count)}
    out = {}
    for core in range(core_count):
        previous: Decimal | None = None
        for freq in sorted(points):
            vector = points[freq]
            if len(vector) != core_count:
                continue
            raw = vector[order[core]]
            if raw is None or not Decimal("0.2") < raw < Decimal("1.8"):
                continue
            previous = raw if previous is None else max(previous, raw)
            out[(core, freq)] = previous
    return out


def read_vf_model(path: Path) -> dict[str, dict[Decimal, set[Decimal]]]:
    """Read exact workbook VF values; no rounding or interpolation."""
    values = {}
    token = None
    collecting = False
    for cells in dashboard.read_xlsx_rows(path, dashboard.PRESI_WB_VF_SHEET):
        label, vtext = cells.get("A", "").strip(), cells.get("B", "").strip()
        match = re.match(r"Clkd Name\s+(\S+)", label, re.I)
        if match:
            token = dashboard.PRESI_CLK_TO_TOKEN.get(match[1].lower())
            collecting = False
            continue
        if label.lower() == "vsense":
            collecting = token is not None and token not in values
            if collecting:
                values[token] = {}
            continue
        if not collecting or not label or not vtext:
            continue
        try:
            freq, voltage = Decimal(vtext), Decimal(label)
        except InvalidOperation:
            collecting = False
            continue
        values[token].setdefault(freq, set()).add(voltage)
    return values


def corner_label(domain: str, frequency: Decimal, release: dict, all_freqs: list[Decimal]) -> tuple[str, bool]:
    lookup_domain = "GT" if domain == "GT" else domain
    flow = release.get("freqs", {}).get(lookup_domain, {})
    labels = [name for name, freqs in flow.items() if name != "FMIN" and any(Decimal(str(f)) == frequency for f in freqs)]
    if labels:
        return min(labels, key=lambda x: int(x[1:]) if x.startswith("F") and x[1:].isdigit() else 999), True
    index = sorted(all_freqs).index(frequency) + 1
    return f"F{index}", False


def choose_corners(domain: str, point_values: dict[Decimal, list[Decimal]], release: dict,
                   raw_point_values: dict[Decimal, list[Decimal]] | None = None,
                   locked_hfm: dict | None = None) -> dict:
    available = sorted(freq for freq, vals in point_values.items() if vals)
    if not available:
        return {}
    labels = {f: corner_label(domain, f, release, available) for f in available}
    first = available[0]
    raw_for_selection = raw_point_values or point_values
    if locked_hfm:
        hfm_record = locked_hfm.get("HFM", locked_hfm)
        hfm = Decimal(hfm_record["frequency_ghz"])
        if hfm not in available:
            raise ValueError(f"Locked HFM {hfm} GHz for {domain} is no longer measured; review flow mapping")
    else:
        hfm = min(available, key=lambda f: (abs(_decimal_median(raw_for_selection.get(f, point_values[f])) - Decimal("0.65")), -f))
    last = available[-1]
    return {"LFM": {"frequency_ghz": str(first), "corner": labels[first][0], "release_verified": labels[first][1]},
        "HFM": {"frequency_ghz": str(hfm), "corner": labels[hfm][0],
            "median_measured_raw_vmin_v": str(_decimal_median(raw_for_selection.get(hfm, point_values[hfm]))),
            "median_carried_vmin_v": str(_decimal_median(point_values[hfm])),
            "distance_from_0_65_v": str(abs(_decimal_median(raw_for_selection.get(hfm, point_values[hfm])) - Decimal("0.65"))),
            "release_verified": labels[hfm][1]},
            "TFM": {"frequency_ghz": str(last), "corner": labels[last][0], "release_verified": labels[last][1]},
            "measured_frequency_raw_medians_v": {str(f): str(_decimal_median(raw_for_selection.get(f, vals)))
                              for f, vals in sorted(point_values.items()) if vals}}


def top_limiter(payload: dict, program_index: int, display_domain: str, frequency: Decimal) -> str:
    ilas = payload.get("ilas", {})
    counts = Counter()
    for row in ilas.get("rows", []):
        if len(row) < 6 or row[4] != program_index:
            continue
        cell = row[0]
        if not isinstance(cell, int) or cell < 0 or cell >= len(ilas.get("cells", [])):
            continue
        detail = ilas["cells"][cell]
        if len(detail) < 3 or ilas["doms"][detail[0]] != display_domain or Decimal(str(detail[2])) != frequency:
            continue
        module_idx = row[1]
        if isinstance(module_idx, int) and 0 <= module_idx < len(ilas.get("mods", [])):
            counts[ilas["mods"][module_idx]] += row[5]
    return counts.most_common(1)[0][0] if counts else "N/A"


def build_vmin(source_rows: dict, fv_rows: dict, release: dict, vf_model: dict, payload: dict,
               program_index: int, locked_corners: dict | None = None) -> tuple[list[dict], dict, dict]:
    actual = defaultdict(list)
    raw_actual = defaultdict(list)
    guardband = defaultdict(list)
    source_domain_status = Counter()
    for k, row in source_rows.items():
        if is_bin14_source(row):
            continue
        aqua = fv_rows[k]
        for ups_col in UPS_COLS:
            packed = aqua.get(ups_col, "")
            if not packed:
                continue
            try:
                domain_points = prior.parse_ups(packed)
            except ValueError:
                source_domain_status["invalid_ups"] += 1
                continue
            # GT and GTVPG are duplicate encodings for the same live flow in this TP;
            # use the GT domain once, with its GTVPG FV_MODEL variant.
            domain_points.pop("GTVPG", None)
            for domain, points in domain_points.items():
                token, variant, fixed_core_count = CORE_FV_MAP.get(domain, (None, None, None))
                core_count = fixed_core_count or max((len(v) for v in points.values()), default=1)
                if any(len(v) != core_count for v in points.values()):
                    source_domain_status[f"{domain}_core_count_mismatch"] += 1
                    continue
                for freq, vector in points.items():
                    for core in range(core_count):
                        position = core_count - 1 - core
                        raw = vector[position]
                        if raw is not None and Decimal("0.2") < raw < Decimal("1.8"):
                            raw_actual[(domain, freq)].append(raw)
                carried = carry_forward(points, core_count)
                for (core, freq), effective_vmin in carried.items():
                    actual[(domain, freq)].append(effective_vmin)
                    if token is None:
                        continue
                    fv_token = token.format(core=core) if "{core" in token else token
                    fv_col = f"VA-NA-{fv_token}-FV_MODEL_FINAL[{variant}]_CLASSHOT"
                    fv_value, _ = prior.fv_consensus(aqua.get(fv_col, ""), freq)
                    if fv_value is not None:
                        guardband[(domain, freq)].append((fv_value - effective_vmin) * 1000)
    observed = defaultdict(dict)
    for (domain, frequency), vals in actual.items():
        observed[domain][frequency] = vals
    raw_observed = defaultdict(dict)
    for (domain, frequency), vals in raw_actual.items():
        raw_observed[domain][frequency] = vals
    hfm_map = {d: choose_corners(d, points, release, raw_observed.get(d), (locked_corners or {}).get(d))
               for d, points in observed.items()}
    vf = vf_model
    vstats_by_key = {(r.get("d"), Decimal(str(r.get("f")))): r
                     for r in payload.get("issues", {}).get("vs", []) if r.get("p") == program_index}
    rows = []
    for domain, corners in sorted(hfm_map.items()):
        token, _, _ = CORE_FV_MAP.get(domain, (None, None, None))
        pre_token = dashboard.POSTSI_TO_PRESI.get(domain)
        display_domain = DOMAIN_LABEL.get(domain, domain)
        for corner_name in ("LFM", "HFM", "TFM"):
            selection = corners[corner_name]
            freq = Decimal(selection["frequency_ghz"])
            vals = actual[(domain, freq)]
            pre_values = vf.get(pre_token, {}).get(freq, set()) if pre_token else set()
            pre = next(iter(pre_values)) if len(pre_values) == 1 else None
            # Reuse the report's established in-range linear VF interpolation;
            # the report omits `pr` outside the PreSi curve and never extrapolates.
            report_stat = vstats_by_key.get((display_domain, freq), {})
            if pre is None and report_stat.get("pr") is not None:
                pre = Decimal(str(report_stat["pr"]))
            gb = guardband[(domain, freq)]
            suffix = f"{freq} GHz {corner_name} [{selection['corner']}] [V]"
            rows.append({"Parameter": "Vmin", "Domain": display_domain, "Description": suffix, "Socket": "Class",
                         "Pre-Si target": _fmt(pre), "Post-Si actual": _fmt(_decimal_median(vals)),
                         "Limiting module": top_limiter(payload, program_index, display_domain, freq),
                         "Total guardband [mV]": _fmt(_decimal_median(gb)), "Next steps": "", "Help needed": ""})
    return rows, hfm_map, {"vmin_status": dict(source_domain_status), "vmin_domain_frequency_points": len(actual),
                           "vmin_candidate_guardband_points": sum(len(v) for v in guardband.values()),
                           "core_order_validation": "Atom vector order reviewed on one unit; other multi-core domains are candidate mappings"}


def build_sicc_rows(payload: dict, program_index: int) -> list[dict]:
    out = []
    for item in payload.get("issues", {}).get("ss", []):
        if item.get("p") != program_index or item.get("ms") != "system_at_ref":
            continue
        domain = item.get("d", "")
        if not domain:
            continue
        out.append({"Parameter": "SICC", "Domain": domain,
                    "Description": "Leakage, system @ref, V1 [A]", "Socket": "Class",
                    "Pre-Si target": _fmt(item.get("pr")), "Post-Si actual": _fmt(item.get("v")),
                    "Limiting module": "", "Total guardband [mV]": "", "Next steps": "", "Help needed": ""})
    return out


def build_cdyn_rows(source_rows: dict, model_rows: list[dict]) -> tuple[list[dict], dict]:
    by_model = {r["domain_source"].strip().casefold(): r for r in model_rows
                if r["parameter"] == "CDYN" and r["variant"].strip().upper() == "V1"}
    out = []
    source_map = {}
    for display_domain, (model_domain, tokens) in CDYN_MODEL_ROWS.items():
        values = []
        seen_tokens = []
        rx_by_token = {token: re.compile(rf"^VA-NA-{re.escape(token)}-CDYN_TESTER_AT_REF_CLASSHOT$", re.I) for token in tokens}
        for row in source_rows.values():
            if is_bin14_source(row):
                continue
            for col, value in row.items():
                if not any(rx.fullmatch(col) for rx in rx_by_token.values()) or not value:
                    continue
                try:
                    num = Decimal(value)
                except InvalidOperation:
                    continue
                if num.is_finite() and num > 0:
                    values.append(num)
                    if col not in seen_tokens:
                        seen_tokens.append(col)
        if not values:
            continue
        target = by_model.get(model_domain.casefold())
        candidate = target.get("candidate_value") if target else None
        out.append({"Parameter": "CDYN", "Domain": display_domain,
                    "Description": "Capacitance, tester @ref [nF]", "Socket": "Class",
                    "Pre-Si target": _fmt(candidate), "Post-Si actual": _fmt(_decimal_median(values)),
                    "Limiting module": "", "Total guardband [mV]": "", "Next steps": "", "Help needed": ""})
        source_map[display_domain] = {"model_row": model_domain, "model_cell": target.get("cell") if target else None,
                                      "model_target_conditions": target.get("conditions") if target else None,
                                      "postsi_source_columns": seen_tokens, "postsi_samples": len(values),
                                      "comparison_status": "review V1/at-reference condition compatibility"}
    return out, source_map


def validated_atom_example(source_rows: dict, fv_rows: dict) -> dict:
    k = next((key for key in source_rows if key[0] == "D6W278F400508" and key[1] == "P6492260"), None)
    if k is None:
        raise ValueError("User-validated Atom F2 unit is absent from the source cohort")
    aqua = fv_rows[k]
    ups_col = "VA-IN-NA-GSDS_D_S::UPSVFPASSFLOW_U1PU5_CLASSHOT"
    points = prior.parse_ups(aqua[ups_col])["AT"]
    carried = carry_forward(points, 4)
    pos = 3  # validated candidate ordering: FV core ATA00 maps to the last UPS vector position
    freq_f1, freq_f2 = Decimal("1.2"), Decimal("2.8")
    raw_f1, raw_f2 = points[freq_f1][pos], points[freq_f2][pos]
    effective_f2 = carried[(0, freq_f2)]
    fv_col = "VA-NA-ATA00-FV_MODEL_FINAL[SSE]_CLASSHOT"
    fv_value, status = prior.fv_consensus(aqua[fv_col], freq_f2)
    if status != "candidate" or fv_value is None:
        raise ValueError("Validated example's FV_MODEL does not contain one exact F2 value")
    return {"visual_id": k[0], "lot": k[1], "program": k[2], "fv_core": "ATA00",
            "ups_vector_position_zero_based": pos, "f1_frequency_ghz": str(freq_f1),
            "f1_raw_vmin_v": _fmt(raw_f1), "f2_frequency_ghz": str(freq_f2),
            "f2_raw_vmin_v": _fmt(raw_f2), "f2_carried_vmin_v": _fmt(effective_f2),
            "f2_fv_model_v": _fmt(fv_value), "f2_guardband_mv": _fmt((fv_value - effective_f2) * 1000),
            "fv_source_column": fv_col, "ups_source_column": ups_col}


def load_builder_payload(path: Path) -> tuple[dict, int, dict]:
    text = path.read_text(encoding="utf-8")
    marker = "const D0 = "
    if text.count(marker) != 1:
        raise ValueError("Source-cohort builder report lacks one data payload")
    payload, _ = json.JSONDecoder().raw_decode(text[text.index(marker) + len(marker):])
    matches = [(i, p) for i, p in enumerate(payload["programs"]) if p.get("name") == PROGRAM]
    if len(matches) != 1:
        raise ValueError("Source-cohort builder report does not contain exactly the requested TP")
    return payload, matches[0][0], matches[0][1]


def render_html(rows: list[dict], metadata: dict) -> str:
    esc = lambda value: html.escape(str(value), quote=True)
    table_rows = "".join("<tr>" + "".join(f"<td>{esc(row[h])}</td>" for h in HEADERS) + "</tr>" for row in rows)
    table_head = "".join(f"<th>{esc(h)}</th>" for h in HEADERS)
    warnings = "".join(f"<li>{esc(note)}</li>" for note in metadata["review_notes"])
    return ("<!doctype html><html lang='en'><meta charset='utf-8'><title>NVLAX 25M10 manager table review</title>"
            "<style>body{font:14px Segoe UI,sans-serif;color:#142c46;margin:28px}h1{font-size:25px}"
            ".notice{background:#fff3cd;border-left:5px solid #cb9000;padding:14px;margin:12px 0}"
            ".scroll{overflow:auto;max-height:78vh}table{border-collapse:collapse;min-width:1350px;width:100%}"
            "th,td{border:1px solid #cbd6e2;padding:8px;vertical-align:top}th{background:#143553;color:white;position:sticky;top:0}"
            "tr:nth-child(even){background:#f2f7fa}.small{color:#53677a}</style>"
            "<h1>NVLAX 25M10 manager review — dry run</h1><div class='notice'><b>Preview only; not published.</b>"
            f" Exact TP: {esc(PROGRAM)}. The table uses the PPT slide 6 column set; Next steps and Help needed are blank."
            "</div><p>Vmin is summarized from the exact source/AQUA key intersection after per-unit/core carry-forward."
            " HFM is fixed for this initial mapping to the measured frequency whose cohort median carried Vmin is nearest 0.65 V."
            " F1 is the lowest measured point; TFM is the highest measured point for the domain."
            "</p><ul>" + warnings + "</ul><p class='small'>Corner selections and source lineage are recorded in the accompanying JSON; they are not extra table columns.</p>"
            f"<div class='scroll'><table><thead><tr>{table_head}</tr></thead><tbody>{table_rows}</tbody></table></div></html>")


def run(output_dir: Path, builder_report: Path, corner_map_path: Path | None = None) -> dict:
    source_rows, cdyn_columns, source_counts = load_source_rows(SOURCE)
    expected = set(source_rows)
    fv_rows, fv_row_count = load_fv_rows(FV_INPUT, expected)
    release = json.loads(RELEASE.read_text(encoding="utf-8"))
    if release.get("program") != PROGRAM:
        raise ValueError("Release-flow cache program mismatch")
    flow_hash = hashlib.sha256(json.dumps({"freqs": release.get("freqs", {}), "groups": release.get("groups", {})},
                                          sort_keys=True).encode()).hexdigest()
    locked_corners = None
    if corner_map_path:
        locked = json.loads(corner_map_path.read_text(encoding="utf-8"))
        if locked.get("program") != PROGRAM or locked.get("release_frequency_map_sha256") != flow_hash:
            raise ValueError("Saved corner map belongs to a different TP or release-flow matrix; review HFM mapping")
        locked_corners = locked.get("domains", {})
    payload, program_index, program_info = load_builder_payload(builder_report)
    model_rows = prior.read_model(MODEL)
    vf = read_vf_model(MODEL)
    vmin_rows, hfm_map, vmin_meta = build_vmin(source_rows, fv_rows, release, vf, payload, program_index, locked_corners)
    sicc_rows = build_sicc_rows(payload, program_index)
    cdyn_rows, cdyn_map = build_cdyn_rows(source_rows, model_rows)
    rows = vmin_rows + sicc_rows + cdyn_rows
    if any(tuple(row.keys()) != HEADERS for row in rows):
        raise ValueError("Manager table output columns differ from the approved slide-6 schema")
    if not rows:
        raise ValueError("No rows generated")
    freq_hash = flow_hash
    analysis_rows = source_counts["analysis_rows"]
    validated_example = validated_atom_example(source_rows, fv_rows)
    metadata = {
        "program": PROGRAM, "socket_label": "Class (source Operation_CLASSHOT)",
        "source_rows": source_counts, "aqua_fv_rows": fv_row_count, "exact_matched_keys": len(expected),
        "postsi_source_program": program_info, "source_cohort_stats_report": str(builder_report),
        "hfm_definition": "Per domain, choose the measured release frequency whose median raw (pre carry-forward) Vmin is nearest 0.65 V; equal-distance tie chooses the higher frequency.",
            "hfm_mapping_source": str(corner_map_path) if corner_map_path else "initial candidate derived for this 25M10 dry run",
        "corner_map": hfm_map, "release_flow_source": release.get("source"),
        "release_flow_dir": release.get("dir"), "release_frequency_map_sha256": freq_hash,
        "core_order_validation": vmin_meta["core_order_validation"],
        "user_validated_atom_f2_example": validated_example,
        "vmin_processing": "For each unit/domain/core, walk measured frequencies low-to-high; each valid point becomes max(current raw Vmin, previous carried Vmin). Guardband = matched FV_MODEL_FINAL minus carried Vmin at the exact same frequency. HFM selection uses the raw, pre-carry-forward Vmin median nearest 0.65 V.",
        "analysis_exclusions": "Bin14 excluded using the current builder's IS_BIN14 / functional-bin 14* / interface-bin 14 rule; raw Vmin valid range is (0.2, 1.8) V.",
        "review_notes": [
            "No raw source, POR AQUA report, published dashboard, or history was modified.",
            "Vmin rows use 25M10 exact-key intersection; source-only rows absent from the FV pull are blocked by coverage validation.",
            "Atom four-core reverse ordering is supported by the user-validated unit; other four-core domains remain candidate ordering pending review.",
            f"Validated Atom F2 example {validated_example['visual_id']}: raw F1 {validated_example['f1_raw_vmin_v']} V; raw F2 {validated_example['f2_raw_vmin_v']} V; carried F2 {validated_example['f2_carried_vmin_v']} V; FV_MODEL {validated_example['f2_fv_model_v']} V; guardband {validated_example['f2_guardband_mv']} mV.",
            "CDYN uses available CDYN_TESTER_AT_REF tokens; confirm their reference condition against the workbook V1 (0.7V) target before treating the comparison as final.",
            "PreSi Vmin target reuses the existing builder's linear interpolation only within the WW46 model curve; it does not extrapolate. FV_MODEL guardband uses exact frequency matches only; missing/invalid FV data produces N/A guardband.",
            "HFM map is an initial 25M10 configuration; store and compare release_frequency_map_sha256 before reuse, and revisit when the flow matrix changes.",
            "SICC Post-Si values use the existing builder's UPM-fit/median convention on the 25M10 source cohort; Vmin uses median of carry-forward points for each selected corner.",
        ],
        "counts": {"table_rows": len(rows), "vmin_rows": len(vmin_rows), "sicc_rows": len(sicc_rows), "cdyn_rows": len(cdyn_rows),
                   **vmin_meta, "cdyn_source_columns_available": len(cdyn_columns)},
        "source_sha256": {str(p): file_hash(p) for p in (SOURCE, FV_INPUT, MODEL, builder_report, RELEASE)},
        "columns": list(HEADERS),
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    out_csv = output_dir / "tracking_table_25M10_manager_preview.csv"
    out_html = output_dir / "tracking_table_25M10_manager_preview.html"
    out_meta = output_dir / "tracking_table_25M10_review_metadata.json"
    out_corners = output_dir / "tracking_corner_map_25M10.json"
    if any(p.exists() for p in (out_csv, out_html, out_meta, out_corners)):
        raise FileExistsError("Review output exists; refusing overwrite")
    with out_csv.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=HEADERS)
        writer.writeheader()
        writer.writerows(rows)
    out_meta.write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")
    out_corners.write_text(json.dumps({"program": PROGRAM, "release_frequency_map_sha256": freq_hash,
                                       "definitions": {"LFM": "lowest measured frequency (F1)",
                                                       "HFM": "measured frequency closest to 0.65 V median raw Vmin per domain; equal-distance tie chooses the higher frequency; the selected frequency is intended to remain fixed unless release flow mapping changes",
                                                       "TFM": "highest measured frequency per domain"},
                                       "domains": hfm_map}, indent=2), encoding="utf-8")
    out_html.write_text(render_html(rows, metadata), encoding="utf-8")
    return {"html": str(out_html), "csv": str(out_csv), "metadata": str(out_meta), "corner_map": str(out_corners),
            "counts": metadata["counts"], "coverage": {"source_keys": len(expected), "FV_matched_keys": len(fv_rows),
                                                          "source_units_in_builder": program_info.get("units")}}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--builder-report", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_ROOT)
    parser.add_argument("--corner-map", type=Path, default=None,
                        help="Reuse a previously reviewed HFM map; rejected if the TP or release flow matrix changed")
    args = parser.parse_args()
    print(json.dumps(run(args.output_dir, args.builder_report, args.corner_map), indent=2))


if __name__ == "__main__":
    main()
