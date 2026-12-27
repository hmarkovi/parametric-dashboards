"""Guard published program and analysis-series coverage before replacing reports."""

import json
import tempfile
import unittest
from pathlib import Path

import build_daily_report as report


def html(programs, domains=("Core",), series=("IA",)):
    data = {"programs": [{"name": p} for p in programs], "vmin": {d: {} for d in domains},
            "dts": {d: {} for d in domains}, "sicc": {"series": {s: {} for s in series}}}
    return "<script>const D0 = " + json.dumps(data) + ";</script>"


class PublishedCoverageTests(unittest.TestCase):
    def test_existing_programs_and_series_must_remain(self):
        with tempfile.TemporaryDirectory() as temp:
            previous = Path(temp) / "previous.html"
            previous.write_text(html(["old"]), encoding="utf-8")
            report.validate_published_coverage(previous, html(["old", "new"]))
            with self.assertRaisesRegex(SystemExit, "previously published report coverage is missing"):
                report.validate_published_coverage(previous, html(["new"]))
            with self.assertRaisesRegex(SystemExit, "SICC series"):
                report.validate_published_coverage(previous, html(["old"], series=()))

    def test_missing_preexisting_data_cannot_pass_silently(self):
        with tempfile.TemporaryDirectory() as temp:
            previous = Path(temp) / "previous.html"
            previous.write_text("invalid", encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "could not validate previous report coverage"):
                report.validate_published_coverage(previous, html(["old"]))


if __name__ == "__main__":
    unittest.main()
