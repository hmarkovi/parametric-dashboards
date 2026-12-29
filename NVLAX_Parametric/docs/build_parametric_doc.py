"""Builds the NVLAX Parametric documentation HTML.

    python build_parametric_doc.py [--publish] [--out-dir <dir>] [--publish-dir <dir>]

Inputs (next to this script / in the package folder):
    doc_template.html            the page; placeholders {{VERSION}} {{RELEASED}} {{GENERATED}} {{PACKAGED_COUNT}} {{MANIFEST_TABLES}} {{CHANGELOG}}
    doc_meta.json                version, release date and the changelog (newest entry first)
    ..\\MANIFEST.csv              package file inventory (stage, source, package path, status, role)

Output: NVLAX_Parametric_Documentation_v<version>.html and NVLAX_Parametric_Documentation_LATEST.html in docs\\output\\ and, with --publish,
in the Documentation folder of 'Parametric tools automation' on R:.  A file listed as Packaged but missing from the package is reported
(run Update-NVLAXParametricPackage.ps1 first).
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import html
import json
import os
import re
import sys
from collections import OrderedDict
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
PUBLISH_DEFAULT = Path(r"R:\Products\NVL\NVL-AX\Parametric tools automation\Documentation")
E = html.escape


def manifest_tables(rows: list[dict]) -> tuple[str, int, list[str]]:
    groups: OrderedDict[str, list[dict]] = OrderedDict()
    for r in rows:
        if r["Status"] == "Packaged":
            groups.setdefault(r["Stage"], []).append(r)
    missing = [r["Package"] for rs in groups.values() for r in rs if not (PKG / r["Package"]).is_file()]
    out = []
    for stage, rs in groups.items():
        out.append(f"<h3>{E(stage)}</h3>\n<table><tr><th style=\"width:34%\">File (in the package)</th><th>Role</th><th style=\"width:5%\">Kind</th></tr>")
        for r in rs:
            name = r["Package"].replace("\\", "/")
            kind = "skill" if name.startswith("07_skills") else Path(name).suffix.lstrip(".")
            warn = ' <span class="tag r">missing</span>' if r["Package"] in missing else ""
            out.append(f"<tr><td class=\"mono\">{E(name)}{warn}</td><td>{E(r['Role'])}</td><td>{E(kind)}</td></tr>")
        out.append("</table>")
    ex = [r for r in rows if r["Status"] == "Excluded"]
    if ex:
        out.append("<h3>Not packaged (and why)</h3>\n<table><tr><th style=\"width:34%\">Item</th><th>Reason</th></tr>")
        out += [f"<tr><td class=\"mono\">{E(r['Source'].replace(chr(92), '/'))}</td><td>{E(r['Role'])}</td></tr>" for r in ex]
        out.append("</table>")
    count = sum(len(v) for v in groups.values())
    return "\n".join(out), count, missing


def changelog_html(entries: list[dict]) -> str:
    out = []
    for e in entries:
        items = "".join(f"<li>{E(c)}</li>" for c in e.get("changes", []))
        out.append(f"<p><b>v{E(e['version'])}</b> - {E(e['date'])}</p><ul>{items}</ul>")
    return "\n".join(out)


def build(args: argparse.Namespace) -> int:
    meta = json.loads((HERE / "doc_meta.json").read_text(encoding="utf-8"))
    if not meta.get("changelog") or meta["changelog"][0]["version"] != meta["version"]:
        print("ERROR: the first changelog entry must be the current version.", file=sys.stderr)
        return 2
    rows = list(csv.DictReader((PKG / "MANIFEST.csv").open(encoding="utf-8-sig", newline="")))
    tables, count, missing = manifest_tables(rows)
    for m in missing:
        print(f"WARNING: packaged file missing: {m}", file=sys.stderr)
    text = (HERE / "doc_template.html").read_text(encoding="utf-8")
    subs = {"VERSION": meta["version"], "RELEASED": meta["released"], "GENERATED": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "PACKAGED_COUNT": str(count), "MANIFEST_TABLES": tables, "CHANGELOG": changelog_html(meta["changelog"])}
    for k, v in subs.items():
        text = text.replace("{{" + k + "}}", v if k in ("MANIFEST_TABLES", "CHANGELOG") else E(v))
    left = re.findall(r"\{\{[A-Z_]+\}\}", text)
    if left:
        print(f"ERROR: unreplaced placeholders: {left}", file=sys.stderr)
        return 2
    targets = [Path(args.out_dir)] + ([Path(args.publish_dir)] if args.publish else [])
    for d in targets:
        d.mkdir(parents=True, exist_ok=True)
        for name in (f"NVLAX_Parametric_Documentation_v{meta['version']}.html", "NVLAX_Parametric_Documentation_LATEST.html"):
            tmp = d / (name + ".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, d / name)
        print(f"written: {d / 'NVLAX_Parametric_Documentation_LATEST.html'} (v{meta['version']}, {count} packaged files)")
    return 1 if missing else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out-dir", default=str(HERE / "output"))
    ap.add_argument("--publish", action="store_true", help="Also write to the Documentation folder on R:.")
    ap.add_argument("--publish-dir", default=str(PUBLISH_DEFAULT))
    return build(ap.parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
