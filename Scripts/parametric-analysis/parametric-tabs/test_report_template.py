"""Regression tests for the dashboard's report-template safety gate."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import build_parametric_tabs as builder
import build_daily_report as daily


class TemplateSafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stable = (Path(__file__).resolve().parents[2] / ".." / "NVLAX_Parametric" /
                      "04_report_build_and_publish" / "report_template.html").resolve()

    def test_packaged_template_is_valid(self):
        self.assertIn("function renderDts(", builder.load_report_template(self.stable))

    def test_missing_powerpoint_marker_is_rejected(self):
        text = self.stable.read_text(encoding="utf-8").replace("/*__PPT_BEGIN__*/", "", 1)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "incomplete.html"
            path.write_text(text, encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "incomplete report template"):
                builder.load_report_template(path)

    def test_missing_dashboard_renderer_is_rejected(self):
        text = self.stable.read_text(encoding="utf-8").replace("function renderDts(", "function removedDts(")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "incomplete.html"
            path.write_text(text, encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "function renderDts"):
                builder.load_report_template(path)

    def test_daily_builder_falls_back_from_incomplete_active_template(self):
        with tempfile.TemporaryDirectory() as temp:
            broken = Path(temp) / "broken.html"
            broken.write_text("<html>incomplete</html>", encoding="utf-8")
            with mock.patch.object(daily.builder, "TEMPLATE_PATH", broken):
                selected = daily.resolve_report_template()
            self.assertEqual(selected, self.stable)


if __name__ == "__main__":
    unittest.main()