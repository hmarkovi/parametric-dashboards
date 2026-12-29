"""Release-based flow matrix: tested frequencies and downflow groups read from a released Class test program.

For a program name (e.g. NVLAX62A0H25H10S645) the release folder on the I: drive holds, under
``Shared\\BaseInputs\\Common\\Common_Class_<product>``:

* ``BinMatrix.flm.xml``         - ``<Attribute name="<DOM>_F<n>_FREQ">`` = the tested frequency of every corner
* ``BinMatrixSpecs.flm.usrv``   - ``UserVars Corners``: ``<DOM>_C<k> = ["F7","F6","F5"]`` lists the corners that are
  down-flows of one merged corner (first entry = top flow, the others = downflows). Only domains with a downflow are listed.

``load_release(program)`` returns a dict (or None when no release can be found); results are cached as JSON on R: so the
scheduled report still builds when I: is unavailable.
"""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

RELEASE_ROOTS = [
    Path(r"I:\engineering\dev\sctp\tptorrent\hdmxprogs\nvl"),
    Path(r"\\gar.corp.intel.com\ec\proj\mdl\pg\intel\hdmxprogs\NVL"),   # same releases, also holds HX / P / S
]
# extra place(s) holding TP folders of other products (HX / P / S); each entry is a root with <TP>\Shared\... below it
EXTRA_ROOTS: list[Path] = []
CACHE_DIR = Path(r"R:\Products\NVL\NVL-AX\Parametric tools automation\release_flow_cache")

FREQ_RX = re.compile(r"^(?P<dom>[A-Z0-9]+?)_F(?P<n>\d+)_FREQ$")
SPECIAL_RX = re.compile(r"^(?P<dom>[A-Z0-9]+)_(?P<n>FCT)_FREQ$")
FMIN_RX = re.compile(r"^(?P<dom>[A-Z0-9]+)_(?P<n>FMIN)$")
CORNER_RX = re.compile(r'^\s*Array<String>\s+(?P<dom>[A-Za-z0-9]+)_C(?P<k>\d+)\s*=\s*\[(?P<body>[^\]]*)\]\s*;')
CORNER_BLOCK_RX = re.compile(r"UserVars\s+Corners\s*\{(?P<body>.*?)\n\s*\}", re.S)


def _to_ghz(text: str, unit: str) -> float | None:
    try:
        v = float(text.strip())
    except (TypeError, ValueError):
        return None
    if (unit or "").strip().lower() == "mhz":
        v /= 1000.0
    return round(v, 4)


def _cache_path(program: str) -> Path:
    return CACHE_DIR / f"{program}.json"


def find_release_dir(program: str) -> Path | None:
    """Folder ``Common_Class_*`` that holds the flow-matrix files of a TP, or None."""
    for root in [*RELEASE_ROOTS, *EXTRA_ROOTS]:
        try:
            base = root / program / "Shared" / "BaseInputs" / "Common"
            if not base.is_dir():
                continue
            for d in sorted(base.iterdir()):
                if d.is_dir() and d.name.startswith("Common_Class") and (d / "BinMatrix.flm.xml").is_file():
                    return d
        except OSError:
            continue
    return None


def parse_xml(path: Path) -> dict:
    """{domain: {"F1": ghz, ..., "FMIN": ghz, "FCT": ghz}} united over every Flow element (a frequency set per domain)."""
    freqs: dict[str, dict[str, set]] = {}
    root = ET.parse(path).getroot()
    for att in root.iter("Attribute"):
        name = att.get("name") or ""
        m = FREQ_RX.match(name) or SPECIAL_RX.match(name) or FMIN_RX.match(name)
        if not m:
            continue
        v = _to_ghz(att.text or "", att.get("unit") or "")
        if v is None or v <= 0:
            continue  # string-valued entries (H2PC_*) and domains that are not populated (0.0)
        freqs.setdefault(m["dom"], {}).setdefault("F" + m["n"] if m["n"].isdigit() else m["n"], set()).add(v)
    return {dom: {k: sorted(vs) for k, vs in d.items()} for dom, d in freqs.items()}


def parse_corners(path: Path) -> dict:
    """{domain: [[F7, F6, F5]]} from UserVars Corners; every list is one merged corner (top flow first)."""
    text = path.read_text(encoding="utf-8", errors="replace")
    block = CORNER_BLOCK_RX.search(text)
    out: dict[str, list] = {}
    if not block:
        return out
    for line in block["body"].splitlines():
        line = line.split("//")[0].strip()
        if not line or line.startswith("#"):
            continue
        m = CORNER_RX.match(line)
        if not m:
            continue
        names = re.findall(r"F\d+", m["body"])
        if len(names) >= 2:
            out.setdefault(m["dom"].upper(), []).append(names)
    return out


def load_release(program: str, use_cache: bool = True) -> dict | None:
    """{"program", "dir", "freqs": {dom: {Fn: [ghz]}}, "groups": {dom: [[Fn,...]]}, "source": "release"|"cache"} or None."""
    rel = find_release_dir(program)
    if rel is not None:
        try:
            out = {"program": program, "dir": str(rel), "freqs": parse_xml(rel / "BinMatrix.flm.xml"),
                   "groups": parse_corners(rel / "BinMatrixSpecs.flm.usrv") if (rel / "BinMatrixSpecs.flm.usrv").is_file() else {},
                   "source": "release"}
            try:
                CACHE_DIR.mkdir(parents=True, exist_ok=True)
                _cache_path(program).write_text(json.dumps(out), encoding="utf-8")
            except OSError:
                pass
            return out
        except (ET.ParseError, OSError):
            pass
    if use_cache:
        try:
            out = json.loads(_cache_path(program).read_text(encoding="utf-8"))
            out["source"] = "cache"
            return out
        except (OSError, ValueError):
            pass
    return None


if __name__ == "__main__":
    import sys
    for prog in sys.argv[1:]:
        res = load_release(prog)
        print(prog, "->", None if res is None else res["dir"])
        if res:
            for dom in sorted(res["freqs"]):
                print(" ", dom, res["freqs"][dom], res["groups"].get(dom, ""))
