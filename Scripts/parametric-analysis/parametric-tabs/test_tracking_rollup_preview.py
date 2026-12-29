import csv
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

import openpyxl

import fv_atom_core_probe as atom_probe
import tracking_25m_dry_run as rollup
import tracking_manager_review as manager
import tracking_rollup_preview as preview


class TrackingPreviewTests(unittest.TestCase):
    def test_fv_segments_preserve_empty_positions_and_frequency(self):
        value = "1.2^0.54%2.8^0.73~1.2^0.55~~1.2^0.56"
        segments = preview.parse_fv_segments(value)
        self.assertEqual(len(segments), 4)
        self.assertEqual(segments[0][Decimal("1.2")], Decimal("0.54"))
        self.assertEqual(segments[2], {})
        self.assertEqual(segments[3][Decimal("1.2")], Decimal("0.56"))

    def test_missing_fv_sentinel_does_not_hide_valid_points(self):
        segments = preview.parse_fv_segments("1.2^0.65%2.8^-9999~1.2^0.65")
        self.assertEqual(segments[0][Decimal("1.2")], Decimal("0.65"))
        self.assertNotIn(Decimal("2.8"), segments[0])
        with self.assertRaises(ValueError):
            preview.calculate_guardband_mv("1.2^0.65%2.8^-9999", "2.8", "0.5", 0)

    def test_fv_rejects_bad_and_ambiguous_pairs(self):
        for value in ("1.2^0.54%1.20^0.55", "1.2^NaN", "1.2^0.5%bad", "-1^0.5"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                preview.parse_fv_segments(value)

    def test_guardband_requires_explicit_segment_and_exact_frequency(self):
        fv = "1.2^0.54%2.8^0.73~~1.2^0.55"
        self.assertEqual(preview.calculate_guardband_mv(fv, "1.200", "0.47", 0), Decimal("70"))
        self.assertEqual(preview.calculate_guardband_mv(fv, "1.2", "0.47", 2), Decimal("80"))
        for freq, raw, index in (("1.3", "0.47", 0), ("1.2", "0.47", 1),
                                 ("1.2", "0.47", -1), ("1.2", "NaN", 0)):
            with self.subTest(freq=freq, raw=raw, index=index), self.assertRaises(ValueError):
                preview.calculate_guardband_mv(fv, freq, raw, index)

    def test_atom_core_hypothesis_preserves_conflicts(self):
        row = {"Program Name_CLASSHOT": "TP", atom_probe.RAW_COLUMN: "AT:1.2^0.46V0.48V0.48V0.47%2.8^0.65V0.65V0.65V0.66"}
        for core, voltage in enumerate(("0.54", "0.55", "0.55", "0.53")):
            row[atom_probe.FV_COLUMN.format(core=core)] = f"1.2^{voltage}%2.8^0.73~1.2^{voltage}%2.8^0.74"
        result = atom_probe.evidence(row, "TP", [3, 2, 1, 0])
        self.assertEqual(result[0]["guardband_mv"], "70.00")
        self.assertEqual(result[0]["status"], "candidate_mapping_unverified")
        self.assertEqual(result[1]["status"], "conflicting_fv_segments")
        self.assertEqual(result[1]["guardband_mv"], "")
        with self.assertRaises(ValueError):
            atom_probe.evidence(row, "TP", [0, 0, 1, 2])

    def test_atom_missing_ups_does_not_discard_other_cores(self):
        row = {"Program Name_CLASSHOT": "TP", atom_probe.RAW_COLUMN: "AT:1.2^0.46V-9.999V0.48V0.47"}
        for core in range(4):
            row[atom_probe.FV_COLUMN.format(core=core)] = "1.2^0.54"
        result = atom_probe.evidence(row, "TP", [3, 2, 1, 0])
        self.assertEqual(result[2]["status"], "raw_vmin_missing")
        self.assertEqual(result[2]["guardband_mv"], "")
        self.assertEqual(result[0]["guardband_mv"], "70.00")

    def test_all_domain_exact_frequency_and_missing_values(self):
        parsed = rollup.parse_ups("AT:1.200^0.46V-9.999V0.48V0.47_CCF:3.100^0.68")
        self.assertIsNone(parsed["AT"][Decimal("1.2")][1])
        self.assertEqual(parsed["CCF"][Decimal("3.1")][0], Decimal("0.68"))
        self.assertEqual(rollup.fv_consensus("1.2^0.54~~1.200^0.54", Decimal("1.200")), (Decimal("0.54"), "candidate"))
        self.assertEqual(rollup.fv_consensus("1.2^0.54~1.2^0.55", Decimal("1.2")), (None, "fv_segments_conflict"))
        self.assertEqual(rollup.fv_consensus("1.2^0.54", Decimal("1.3")), (None, "fv_frequency_missing"))

    def test_presi_block_values_are_not_rounded(self):
        rows = [{"A": "Clkd Name atomclk"}, {"A": "Vsense"}, {"A": "0.543217", "B": "1.20001"}]
        self.assertEqual(rollup.parse_vf_blocks(rows)["AT"], [(Decimal("1.20001"), Decimal("0.543217"))])

    def test_incomplete_ups_vector_is_not_mapped_to_cores(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "fv.csv"
            fields = ["VISUAL_ID", "Lot_CLASSHOT", "Program Name_CLASSHOT", *rollup.UPS_COLS]
            with path.open("w", encoding="utf-8", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=fields)
                writer.writeheader()
                writer.writerow({"VISUAL_ID": "u", "Lot_CLASSHOT": "l", "Program Name_CLASSHOT": rollup.PROGRAM,
                                 rollup.UPS_COLS[2]: "AT:1.2^0.5V0.6V0.7"})
            rows, _ = rollup.collect_fv(path, {("u", "l", rollup.PROGRAM)})
            self.assertEqual(len(rows), 4)
            self.assertTrue(all(r["gb_count"] == 0 and r["status_counts"]["unexpected_ups_core_count"] == 1 for r in rows))

    def test_carry_forward_corrects_atom_f2_guardband(self):
        points = {Decimal("1.2"): [Decimal("0.76"), None, Decimal("0.73"), Decimal("0.74")],
              Decimal("2.8"): [Decimal("0.65"), None, Decimal("0.64"), Decimal("0.65")],
              Decimal("3.8"): [Decimal("0.82"), None, Decimal("0.81"), Decimal("0.81")]}
        carried = manager.carry_forward(points, 4)
        self.assertEqual(carried[(0, Decimal("2.8"))], Decimal("0.74"))
        self.assertEqual(carried[(1, Decimal("2.8"))], Decimal("0.73"))
        self.assertEqual(carried[(3, Decimal("2.8"))], Decimal("0.76"))
        self.assertNotIn((2, Decimal("2.8")), carried)

    def test_hfm_uses_raw_nearest_065_not_carried_median(self):
        release = {"freqs": {"AT": {"F1": [1.2], "F2": [2.8], "F3": [3.8]}}}
        carried = {Decimal("1.2"): [Decimal("0.74")], Decimal("2.8"): [Decimal("0.74")], Decimal("3.8"): [Decimal("0.81")]}
        raw = {Decimal("1.2"): [Decimal("0.74")], Decimal("2.8"): [Decimal("0.65")], Decimal("3.8"): [Decimal("0.81")]}
        corners = manager.choose_corners("AT", carried, release, raw)
        self.assertEqual(corners["LFM"]["frequency_ghz"], "1.2")
        self.assertEqual(corners["HFM"]["frequency_ghz"], "2.8")
        self.assertEqual(corners["TFM"]["frequency_ghz"], "3.8")
        locked = {"frequency_ghz": "2.8"}
        changed_raw = {Decimal("1.2"): [Decimal("0.65")], Decimal("2.8"): [Decimal("0.80")], Decimal("3.8"): [Decimal("0.81")]}
        held = manager.choose_corners("AT", carried, release, changed_raw, locked)
        self.assertEqual(held["HFM"]["frequency_ghz"], "2.8")
        with self.assertRaises(ValueError):
            manager.choose_corners("AT", {Decimal("1.2"): [Decimal("0.7")]}, release,
                                   {Decimal("1.2"): [Decimal("0.7")]}, locked)

    def test_validated_atom_example_records_70mv_after_f1_carry(self):
        key = ("D6W278F400508", "P6492260", manager.PROGRAM)
        source = {key: {"INTERFACE_BIN_CLASSHOT": "1"}}
        aqua = {key: {"VA-IN-NA-GSDS_D_S::UPSVFPASSFLOW_U1PU5_CLASSHOT":
                     "AT:1.200^0.760V-9.999V0.730V0.740%2.800^0.650V-9.999V0.640V0.650",
                     "VA-NA-ATA00-FV_MODEL_FINAL[SSE]_CLASSHOT": "1.2^0.54%2.8^0.81"}}
        item = manager.validated_atom_example(source, aqua)
        self.assertEqual(item["f1_raw_vmin_v"], "0.740")
        self.assertEqual(item["f2_raw_vmin_v"], "0.650")
        self.assertEqual(item["f2_carried_vmin_v"], "0.740")
        self.assertEqual(item["f2_fv_model_v"], "0.81")
        self.assertEqual(item["f2_guardband_mv"], "70.000")

    def test_hfm_equal_distance_prefers_higher_frequency(self):
        release = {"freqs": {"SAC": {"F1": [1.4], "F2": [2.45]}}}
        points = {Decimal("1.4"): [Decimal("0.53")], Decimal("2.45"): [Decimal("0.77")]}
        corners = manager.choose_corners("SAC", points, release)
        self.assertEqual(corners["HFM"]["frequency_ghz"], "2.45")

    def test_exact_program_filter_and_duplicate_header(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "source.csv"
            with source.open("w", encoding="utf-8", newline="") as f:
                writer = csv.writer(f)
                writer.writerow([preview.PROGRAM_COL, "UPSVFPASSFLOW_AT", "CDYN_AT_REF"])
                writer.writerows([["TP_M1", "0.5", ""], ["TP_M10", "", "3"], ["TP_M1", "", "2"]])
            inventory = preview.inventory_csv(source, "TP_M1")
            self.assertEqual(inventory["matched_rows"], 2)
            self.assertEqual([x["nonempty_rows"] for x in inventory["columns"]], [1, 1])
            with self.assertRaises(ValueError):
                preview.inventory_csv(source, "TP_M")
            source.write_text("Program Name_CLASSHOT,CDYN,CDYN\nTP_M1,1,2\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                preview.inventory_csv(source, "TP_M1")

    def test_workbook_candidates_are_not_approved_targets(self):
        with tempfile.TemporaryDirectory() as temp:
            model = Path(temp) / "model.xlsx"
            book = openpyxl.Workbook()
            sheet = book.active
            sheet.title = preview.MODEL_SHEET
            for col, value in enumerate(("SOCKET", "PARAMETER", "Domain"), 1):
                sheet.cell(5, col, value)
            sheet["F6"] = "typical"
            for col, value in enumerate(("Class Hot", "CDYN", "Core", "V1", "(0.7V) [nF]", 6.20648), 1):
                sheet.cell(7, col, value)
            book.save(model)
            rows = preview.read_model(model)
            self.assertEqual(rows[0]["candidate_value"], 6.20648)
            self.assertEqual(rows[0]["cell"], "Parametric_Dashboard!F7")
            self.assertEqual(rows[0]["target_status"], "unverified_model_approval_and_compatibility")
            html = preview.render_html({"program": "TP", "model": str(model), "blockers": [],
                                        "source_inventory": {"matched_rows": 1, "columns": []},
                                        "candidate_model_rows": rows})
            self.assertIn("6.20648", html)
            self.assertIn("<td>N/A</td>", html)


if __name__ == "__main__":
    unittest.main()