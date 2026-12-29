"""Generate an Aqua -ReportConfig for the NVL-family UPS pull from ups_column_map.json.

Usage:
    python build_ups_reportconfig.py --out <config.txt> [--map ups_column_map.json] [--name NAME] [--format Csv|Parquet]

Format rules: .github/skills/aqua-cli/references/aqua-config.md (tabs, 20 '#' delimiters, ';' terminators).
The map is produced by import_aqua_config.py from an exported Aqua config.
"""
import argparse
import json
from pathlib import Path

HASH = "#" * 20
T = "\t"


def attrs_text(attrs: dict, ops: list[str] | None = None) -> str:
    parts = [f"{k} = {v};" for k, v in attrs.items()]
    if ops is not None:
        parts.append(f"Operations = {', '.join(ops)};")
    return " ".join(parts)


def build(cmap: dict, name: str, output_format: str) -> str:
    out: list[str] = [f"@ Report : {name}", "", HASH, f"@ FilterSet : {name}", HASH, ""]
    out += ["@ Domain : PostAssembly", "@ Apply all to Parameter : NO", "@ Attributes : ",
            f"{T}@@ Operation :"]
    for code, sub in cmap["filterset_operations"]:
        out.append(f"{T}{T} = {code}, = {sub}" if sub else f"{T}{T} = {code}")
    out += [f"{T};", "", HASH, f"@ Parameters : {name}", HASH, "", "@ Operations :", ""]

    for op in cmap["operations"]:
        out.append(f"{T}@@ {op['key']} : {attrs_text(op['attrs'])}")
        out.append("")
    out.append("@ Sorting Direction : NONE")
    out.append("")

    for g in cmap["groups"]:
        out.append(f"@ Parameters Group : {g['name']}")
        if g.get("settings"):
            out.append(g["settings"])
        for i, t in enumerate(g["tests"]):
            out.append(f'{T}@@ "{i}|{t["name"]}" : {attrs_text(t["attrs"], t["ops"])}')
        out.append("")

    out += [HASH, "@ Report Format", HASH, "",
            "@ Data Tracking Level : Units", "@ Format : Split",
            f"@ Report Output Format : {output_format}", "@ Naming Convention : Test Name, Operation", ""]
    if cmap.get("post_processing"):
        out += [HASH, "@ Post Processing Definition - Please IGNORE", HASH, "", cmap["post_processing"]]
    return "\n".join(out) + "\n"


def main() -> None:
    here = Path(__file__).parent
    ap = argparse.ArgumentParser()
    ap.add_argument("--map", default=str(here / "ups_column_map.json"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--name", default="NVL_FAMILY_UPS")
    ap.add_argument("--format", default="Csv", choices=["Csv", "Parquet"])
    a = ap.parse_args()
    cmap = json.loads(Path(a.map).read_text(encoding="utf-8"))
    text = build(cmap, a.name, a.format)
    Path(a.out).write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
