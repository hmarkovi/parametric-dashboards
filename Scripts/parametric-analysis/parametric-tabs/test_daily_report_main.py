"""Exercise the daily report orchestration without real data or publication."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

import build_daily_report as report


class DailyReportMainTests(unittest.TestCase):
    def test_build_uses_template_without_refresh_tp(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            out = root / "out"
            source = root / "source.csv"
            source.touch()
            template = root / "template.html"
            template.touch()
            calls = []

            def build(cmd):
                calls.append(cmd)
                csv = Path(cmd[cmd.index("--input-csv") + 1])
                html = out / (csv.stem + "_parametric_tabs") / (csv.stem + "_parametric_tabs.html")
                html.parent.mkdir(parents=True, exist_ok=True)
                html.write_text("test", encoding="utf-8")
                return 0

            args = ["daily", "--root", str(root), "--out-dir", str(out), "--no-publish", "--from-csv"]
            with mock.patch.object(sys, "argv", args), \
                    mock.patch.object(report, "collect_sources", return_value=[source]), \
                    mock.patch.object(report, "merge_sources", return_value=(pd.DataFrame({"VISUAL_ID": ["A"]}), [])), \
                    mock.patch.object(report, "resolve_report_template", return_value=template), \
                    mock.patch.object(report.subprocess, "call", side_effect=build), \
                    mock.patch.object(report.store, "refresh_tp_characterization") as refresh:
                self.assertEqual(report.main(), 0)

            refresh.assert_not_called()
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][calls[0].index("--template") + 1], str(template))

    def test_default_flow_ingests_into_the_full_store_and_builds_from_it(self):
        import unit_store
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            out = root / "out"
            template = root / "template.html"
            template.touch()
            calls = []

            def build(cmd):
                calls.append(cmd)
                label = cmd[cmd.index("--label") + 1]
                html = out / (label + "_parametric_tabs") / (label + "_parametric_tabs.html")
                html.parent.mkdir(parents=True, exist_ok=True)
                html.write_text("test", encoding="utf-8")
                return 0

            args = ["daily", "--root", str(root), "--out-dir", str(out), "--no-publish"]
            with mock.patch.object(sys, "argv", args), \
                    mock.patch.object(unit_store, "ingest_all", return_value=0) as ingest, \
                    mock.patch.object(unit_store, "cmd_verify", return_value=0), \
                    mock.patch.object(report, "resolve_report_template", return_value=template), \
                    mock.patch.object(report.subprocess, "call", side_effect=build):
                self.assertEqual(report.main(), 0)

            self.assertEqual(ingest.call_args[0][1], root / "Parquet_store_full")
            self.assertEqual(calls[0][calls[0].index("--input-parquet") + 1], str(root / "Parquet_store_full"))
            self.assertNotIn("--input-csv", calls[0])

    def test_read_source_returns_skip_reason_for_malformed_csv(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "Vmin_20261226.csv"
            source.write_text('VISUAL_ID,LOTFROMFS\n"unterminated,lot', encoding="utf-8")
            df, reason = report.read_source(source)
            self.assertIsNone(df)
            self.assertTrue(reason)


if __name__ == "__main__":
    unittest.main()
