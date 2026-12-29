from __future__ import annotations

import argparse
import csv
import re
import glob
from pathlib import Path

from openpyxl import Workbook


PAT_LINE_RE = re.compile(r"\bPat\s+(g\d+H\d+I_[^;\s]+)\s*;", re.IGNORECASE)
G_TOKEN_RE = re.compile(r"^g(\d+)H(\d+)I_", re.IGNORECASE)
FULL_PATTERN_RE = re.compile(r"g\d+H\d+I_[^:\s,]+", re.IGNORECASE)


def normalize_pattern_id(value: str) -> str:
    value = value.strip()
    return str(int(value)) if value.isdigit() else value


def find_patterns(root: Path) -> tuple[dict[str, set[str]], dict[str, set[tuple[str, str]]]]:
    by_g: dict[str, set[str]] = {}
    by_h: dict[str, set[str]] = {}
    source_by_name: dict[str, set[tuple[str, str]]] = {}

    if not root.exists():
        return by_g, by_h

    for plist in root.rglob("*.plist"):
        try:
            text = plist.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        rel = str(plist)
        for name in PAT_LINE_RE.findall(text):
            mt = G_TOKEN_RE.match(name)
            if not mt:
                continue
            g, h = mt.group(1), mt.group(2)
            by_g.setdefault(g, set()).add(name)
            by_h.setdefault(h, set()).add(name)
            source_by_name.setdefault(name, set()).add((str(plist), "g" + g + "H" + h + "I"))

    return by_g, by_h


def find_trace_patterns(trace_glob: str) -> tuple[dict[str, set[str]], dict[str, set[str]], dict[str, str]]:
    by_g: dict[str, set[str]] = {}
    by_h: dict[str, set[str]] = {}
    source_by_name: dict[str, str] = {}

    for csv_path in glob.glob(trace_glob):
        path = Path(csv_path)
        try:
            if path.stat().st_size > 100 * 1024 * 1024:
                continue
            with path.open("r", encoding="utf-8-sig", errors="ignore", newline="") as f:
                reader = csv.DictReader(f)
                if not reader.fieldnames:
                    continue
                for row in reader:
                    result_type = row.get("ResultType", "")
                    value = row.get("Value", "")
                    if result_type != "Pattern" and not ("g" in value.lower() and "h" in value.lower() and "i_" in value.lower()):
                        continue
                    for name in FULL_PATTERN_RE.findall(value):
                        mt = G_TOKEN_RE.match(name)
                        if not mt:
                            continue
                        g = normalize_pattern_id(mt.group(1))
                        h = normalize_pattern_id(mt.group(2))
                        by_g.setdefault(g, set()).add(name)
                        by_h.setdefault(h, set()).add(name)
                        source_by_name[name] = str(path)
        except (OSError, csv.Error):
            continue

    return by_g, by_h, source_by_name


def resolve(pattern_id: str, limiting_instance: str, by_g: dict[str, set[str]], by_h: dict[str, set[str]]) -> tuple[list[str], str]:
    pid = normalize_pattern_id(pattern_id)
    if not pid or pid == "." or not pid.isdigit():
        return [], "NO_ID"

    candidates = set(by_g.get(pid, set())) | set(by_h.get(pid, set()))
    if not candidates:
        return [], "NOT_FOUND"

    inst = limiting_instance.upper()
    ranked: list[tuple[int, str]] = []
    for name in candidates:
        n = name.upper()
        score = 0
        if "ARR_ATOM" in inst:
            if "ATOM" in n:
                score += 3
            if "HUBARW" in n or "ARW" in n:
                score += 1
        elif "FUN_HUB" in inst:
            if "HUB" in n:
                score += 3
            if "ARW" in n:
                score += 1
        elif "ATSPEED" in inst or "LPATOM" in inst:
            if "HUBARW" in n:
                score += 3
            if "ATSPEED" in n:
                score += 1
        ranked.append((score, name))

    ranked.sort(key=lambda item: (-item[0], item[1]))
    best_score = ranked[0][0]
    best = sorted({name for score, name in ranked if score == best_score})
    if len(best) == 1:
        return best, "FOUND"

    # Exact ID matches with no family preference are ambiguous.
    top_exact = sorted(candidates)
    if len(top_exact) == 1:
        return top_exact, "FOUND"
    if best_score == 0:
        return top_exact, "AMBIGUOUS"
    return best, "AMBIGUOUS" if len(best) > 1 else "FOUND"


def main() -> int:
    parser = argparse.ArgumentParser(description="Fill NVLHX VMIN limiter full pattern names from Trace and HX plists")
    parser.add_argument("--input", default=r"R:\Products\NVL\NVL-AX\Analysis\2026_48_NVLHX_SA-Atom_limiters.csv")
    parser.add_argument("--output", default=r"R:\Products\NVL\NVL-AX\Analysis\2026_48_NVLHX_SA-Atom_limiters_filled.xlsx")
    parser.add_argument("--plist-root", default="")
    parser.add_argument("--trace-glob", default=r"C:\Users\hmarkovi\AppData\Local\Temp\trace-test-results-P645*-*.csv")
    args = parser.parse_args()

    input_path = Path(args.input)
    output_path = Path(args.output)

    by_g: dict[str, set[str]] = {}
    by_h: dict[str, set[str]] = {}
    source_by_name: dict[str, str] = {}

    by_tg, by_th, trace_sources = find_trace_patterns(args.trace_glob)
    for g, names in by_tg.items():
        by_g.setdefault(g, set()).update(names)
    for h, names in by_th.items():
        by_h.setdefault(h, set()).update(names)
    source_by_name.update(trace_sources)

    if args.plist_root:
        by_pg, by_ph = find_patterns(Path(args.plist_root))
        for g, names in by_pg.items():
            g_norm = normalize_pattern_id(g)
            by_g.setdefault(g_norm, set()).update(names)
        for h, names in by_ph.items():
            h_norm = normalize_pattern_id(h)
            by_h.setdefault(h_norm, set()).update(names)

    with input_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames or []
        rows = list(reader)

    if "LimitingPattern_2" not in fieldnames:
        raise SystemExit("Missing required column LimitingPattern_2")

    wb = Workbook()
    ws = wb.active
    ws.title = "Limiters"

    extra = ["Pattern_Status", "Pattern_Source", "Match_Type"]
    ws.append(fieldnames + extra)

    counts = {"FOUND": 0, "FILLED": 0, "ALREADY_FULL": 0, "NOT_FOUND": 0, "AMBIGUOUS": 0, "NO_ID": 0}

    for row in rows:
        pid = row.get("LimitingPattern_2", "").strip()
        existing = row.get("Pattern", "").strip()

        if existing:
            status = "ALREADY_FULL"
            pattern = existing
            source = "Existing CSV"
            match_type = "Preserved"
            counts[status] += 1
        else:
            matches, status = resolve(pid, row.get("Limiting Instance", ""), by_g, by_h)
            pattern = matches[0] if len(matches) == 1 else ""
            if len(matches) == 1:
                matched_name = matches[0]
                if matched_name in source_by_name:
                    source = "Trace: " + source_by_name[matched_name]
                else:
                    source = "Plist index"
                normalized_pid = normalize_pattern_id(pid)
                match_type = "g" if normalized_pid in by_g else "h"
                if normalized_pid in by_g and normalized_pid in by_h:
                    match_type = "g/h"
                counts["FILLED"] += 1
            elif status == "AMBIGUOUS":
                source = "".join("")
                match_type = " | ".join(matches[:20])
            else:
                source = ""
                match_type = ""
            counts[status] += 1

        row["Pattern"] = pattern
        ws.append([row.get(name, "") for name in fieldnames] + [status, source, match_type])

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    ws.sheet_view.showGridLines = False

    for col in ws.columns:
        letter = col[0].column_letter
        max_len = min(max((len(str(c.value)) if c.value is not None else 0) for c in col), 120)
        ws.column_dimensions[letter].width = max(10, max_len + 2)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output_path)

    print(f"Input rows: {len(rows)}")
    print(f"Existing full names preserved: {counts['ALREADY_FULL']}")
    print(f"Missing names filled: {counts['FILLED']}")
    print(f"Not found: {counts['NOT_FOUND']}")
    print(f"Ambiguous: {counts['AMBIGUOUS']}")
    print(f"No pattern ID: {counts['NO_ID']}")
    print(f"Output: {output_path}")
    print(f"Plist matches indexed: g={sum(len(v) for v in by_g.values())} h={sum(len(v) for v in by_h.values())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
