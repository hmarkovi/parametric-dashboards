import csv
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

import tracking_visual_review as visual


class VisualReviewTests(unittest.TestCase):
    def test_exact_csv_has_priority_over_workbook_and_interpolation(self):
        targets = {("AT", Decimal("2.8")): {Decimal("0.66")}}
        workbook = {"AT": {Decimal("2.8"): {Decimal("0.67")}}}
        self.assertEqual(visual.resolve_target("Atom", Decimal("2.8"), targets, workbook, "0.68"), ("0.66", "csv_exact"))

    def test_conflicting_csv_does_not_fall_back(self):
        targets = {("AT", Decimal("2.8")): {Decimal("0.66"), Decimal("0.67")}}
        self.assertEqual(visual.resolve_target("Atom", Decimal("2.8"), targets, {}, "0.68"), ("N/A", "conflicting_csv_values"))

    def test_workbook_float_serialization_does_not_trigger_interpolation(self):
        workbook = {"GT": {Decimal("2.2000000000000002"): {Decimal("0.72")}}}
        self.assertEqual(visual.resolve_target("GT", Decimal("2.2"), {}, workbook, "0.73"), ("0.72", "workbook_exact"))

    def test_only_fallback_after_exact_missing(self):
        self.assertEqual(visual.resolve_target("Atom", Decimal("2.8"), {}, {}, "0.6723"), ("0.6723", "report_interpolated_within_curve"))
        self.assertEqual(visual.resolve_target("Atom", Decimal("2.8"), {}, {}, "N/A"), ("N/A", "target_unavailable"))

    def test_reject_older_model_csv_and_unknown_schema(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "targets.csv"
            with path.open("w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(["Domain", "Frequency_GHz", "PreSi_Vmin_V", "Model_ID"])
                w.writerow(["AT", "2.8", "0.65", "WW39"])
            with self.assertRaises(ValueError):
                visual.exact_csv_targets(path, "WW46")
            path.write_text("Domain,Value\nAT,0.65\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                visual.exact_csv_targets(path, "WW46")

    def test_gap_thresholds_are_symmetric_and_missing_not_zero(self):
        self.assertEqual(visual.gap_status("1", "1.1")[0], "within")
        self.assertEqual(visual.gap_status("1", "1.1001")[0], "above")
        self.assertEqual(visual.gap_status("1", "0.8999")[0], "below")
        self.assertEqual(visual.gap_status("0", "1")[0], "unavailable")
        self.assertEqual(visual.gap_status("N/A", "1")[0], "unavailable")

    def test_corner_and_frequency_are_separate_and_manual_fields_stay_unchanged(self):
        original = {"Parameter": "Vmin", "Domain": "Atom", "Description": "2.800 GHz HFM [F2] [V]", "Socket": "Class",
                    "Pre-Si target": "0.67", "Post-Si actual": "0.7", "Limiting module": "FUN", "Total guardband [mV]": "70",
                    "Next steps": "keep  exact\ntext", "Help needed": "manual"}
        rows, prov = visual.convert_rows([original], {}, {})
        self.assertEqual(tuple(rows[0]), visual.HEADERS)
        self.assertEqual(rows[0]["Corner"], "HFM")
        self.assertEqual(rows[0]["Frequency [GHz]"], "2.800")
        self.assertEqual(rows[0]["Next steps"], original["Next steps"])
        self.assertEqual(rows[0]["Help needed"], original["Help needed"])
        self.assertEqual(prov[0]["metric_description"], "F2 · Vmin [V]")

    def test_provisional_status_is_visible_without_relying_on_color(self):
        row = dict(zip(visual.HEADERS, ("Vmin", "Atom", "HFM", "2.8", "Class", "1", "1.2", "FUN", "70", "", "")))
        page = visual.render_html([row], [{"metric_description": "F2", "target_source": "csv_exact"}], {})
        self.assertIn("Above +10%", page)
        self.assertIn("Color shows relative difference to Pre-Si, not pass/fail", page)
        self.assertIn("aria-controls=\"panel-power\"", page)


if __name__ == "__main__":
    unittest.main()
