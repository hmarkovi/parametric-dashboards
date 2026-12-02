"""Build the standalone Pass-1 correlation HTML report."""
from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

import correlation_engine as engine

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "correlation_template.html"
PUBLISH_DIR = Path(r"R:\Products\NVL\NVL-AX\Parametric tools automation\Published\correlation-pass1")
FALLBACK_DIR = HERE / "output"


def output_directory(requested: str | None = None) -> Path:
    if requested:
        Path(requested).mkdir(parents=True, exist_ok=True)
        return Path(requested)
    for directory in (PUBLISH_DIR, FALLBACK_DIR):
        try:
            directory.mkdir(parents=True, exist_ok=True)
            probe = directory / ".write_probe"
            probe.write_text("x", encoding="utf-8")
            probe.unlink()
            return directory
        except OSError:
            continue
    raise OSError("No writable report output folder")


def build_report(csv_path: str | Path, request: engine.MatchRequest, output_dir: str | None = None) -> tuple[Path, dict]:
    data = engine.run(csv_path, request)
    if data["match"]["matchedPairs"] == 0:
        raise ValueError("No matched pairs: " + (" | ".join(data["match"]["warnings"] or ["no shared Visual IDs"])))

    blob = json.dumps(data, allow_nan=False, separators=(",", ":")).replace("</", "<\\/")
    html = TEMPLATE.read_text(encoding="utf-8").replace("/*__DATA__*/null", blob, 1)

    parts = request.baseline_lots[:2] + request.correlation_lots[:2]
    tag = "_".join(parts) if parts else "correlation-pass1"
    tag = re.sub(r"[^A-Za-z0-9_.-]+", "-", tag)[:100]
    output = output_directory(output_dir) / f"NVLAX_Correlation_Pass1_{tag}_{time.strftime('%Y%m%d_%H%M%S')}.html"
    output.write_text(html, encoding="utf-8")
    return output, data


def file_url(path: Path) -> str:
    return "file:///" + str(path).replace("\\", "/").replace(" ", "%20")


def main():
    parser = argparse.ArgumentParser(description="Build a Pass-1 Yield/Vmin/SICC correlation HTML report")
    parser.add_argument("--input-csv", required=True)
    parser.add_argument("--baseline-lots", nargs="*", default=[])
    parser.add_argument("--correlation-lots", nargs="*", default=[])
    parser.add_argument("--baseline-tp", default="")
    parser.add_argument("--correlation-tp", default="")
    parser.add_argument("--baseline-operation", nargs="*", default=[])
    parser.add_argument("--correlation-operation", nargs="*", default=[])
    parser.add_argument("--baseline-vids", nargs="*", default=[])
    parser.add_argument("--correlation-vids", nargs="*", default=[])
    parser.add_argument("--output-dir")
    args = parser.parse_args()

    request = engine.MatchRequest(
        baseline_lots=args.baseline_lots,
        correlation_lots=args.correlation_lots,
        baseline_tp=args.baseline_tp,
        correlation_tp=args.correlation_tp,
        baseline_operations=args.baseline_operation,
        correlation_operations=args.correlation_operation,
        baseline_vids=args.baseline_vids,
        correlation_vids=args.correlation_vids,
    )
    output, data = build_report(args.input_csv, request, args.output_dir)
    print(f"pairs={data['match']['matchedPairs']} matched_units={data['match']['matchedUnits']} source={data['source']}")
    for warning in data["match"]["warnings"]:
        print("WARNING:", warning)
    print(output)
    print(file_url(output))


if __name__ == "__main__":
    main()
