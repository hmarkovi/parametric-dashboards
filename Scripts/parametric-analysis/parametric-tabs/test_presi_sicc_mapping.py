"""Regression tests for source-validated Pre-Si supplement and per-core SICC screening."""
from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd
import openpyxl

import build_parametric_tabs as builder
import tracking_rollup_preview as rollup


class SupplementTests(unittest.TestCase):
    def write_csv(self, path: Path, condition: str, include_sram: str = "false") -> None:
        fields = ["parameter", "domain_source", "v1", "v2", "conditions", "source_file", "source_sheet",
                  "source_cells", "include_sram", "notes"]
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerow({"parameter": "SICC", "domain_source": "DE", "v1": "0.287", "conditions": condition,
                             "source_file": "moshe.xlsx", "source_sheet": "Moshe_Sicc_input", "source_cells": "E11",
                             "include_sram": include_sram})

    def test_only_exact_condition_non_sram_source_rows_are_eligible(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "supplement.csv"
            self.write_csv(path, "Vref=0.7, T=100C, TT")
            self.assertEqual(builder.read_presi_sicc_supplement(path), {("SICC", "DE", "v1"): 0.287})
            self.write_csv(path, "Vref=0.7, T=105C, TT")
            self.assertEqual(builder.read_presi_sicc_supplement(path), {})
            self.write_csv(path, "Vref=0.7, T=100C, TT", include_sram="true")
            self.assertEqual(builder.read_presi_sicc_supplement(path), {})

    def test_ring_reference_keeps_ring_and_ring_total_separate_with_notes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "supplement.csv"
            fields = ["parameter", "domain_source", "v1", "v2", "conditions", "source_file", "source_sheet",
                      "source_cells", "include_sram", "notes"]
            with path.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                for domain, v1, v2, note in (
                    ("Ring", "1.40", "1.82", "Ring: Uclk"),
                    ("Ring Total", "2.54", "3.33", "Uclk, sbclk_vccr, sbclk_vccvnnaon, cdie_sbclk"),
                ):
                    writer.writerow({"parameter": "SICC", "domain_source": domain, "v1": v1, "v2": v2,
                                     "conditions": "V1=0.7V/100C; V2=0.95V/100C", "source_file": "user-provided WW36",
                                     "source_sheet": "User message", "source_cells": f"{domain} V1/V2",
                                     "include_sram": "false", "notes": note})
            values = builder.read_presi_sicc_supplement(path)
            self.assertEqual(values[("SICC", "Ring", "v1")], 1.4)
            self.assertEqual(values[("SICC", "Ring", "v2")], 1.82)
            self.assertEqual(values[("SICC", "Ring Total", "v1")], 2.54)
            self.assertEqual(values[("SICC", "Ring Total", "v2")], 3.33)
            self.assertIn("Uclk, sbclk_vccr", builder.read_presi_sicc_supplement_notes(path)["Ring Total"])

    def test_cdyn_targets_are_read_from_the_selected_ww46_workbook(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture.xlsx"
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Parametric_Dashboard"
            for col, value in enumerate(("SOCKET", "PARAMETER", "Domain"), start=1):
                ws.cell(5, col, value)
            ws.cell(6, 6, "typical")
            expected = {"Core": 6.20648, "AtomQuad": 4.498425, "IceAtomQuad": 4.44744, "GT": 98.8426}
            for row, (domain, value) in enumerate(expected.items(), start=7):
                for col, item in enumerate(("Class Hot", "CDYN", domain, "V1", "(0.7V) [nF]", value), start=1):
                    ws.cell(row, col, item)
            wb.save(path)
            wb.close()
            with mock.patch.object(rollup, "PRESI_SUPPLEMENT_PATH", Path(path.parent / "no_supplement.csv")):
                rows = rollup.read_model(path)
            targets = {r["domain_source"]: r["candidate_value"] for r in rows if r["parameter"] == "CDYN"}
            self.assertEqual(targets, expected)

    def test_rollup_reader_fills_only_blank_v1_and_keeps_source_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workbook_path = root / "fixture.xlsx"
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Parametric_Dashboard"
            ws.cell(5, 1, "SOCKET")
            ws.cell(5, 2, "PARAMETER")
            ws.cell(5, 3, "Domain")
            ws.cell(6, 6, "typical")
            ws.cell(7, 1, "Class Hot")
            ws.cell(7, 2, "SICC")
            ws.cell(7, 3, "DE")
            ws.cell(7, 4, "V1")
            ws.cell(7, 5, "(0.7V/100C) [A]")
            wb.save(workbook_path)
            wb.close()
            supplement = root / "supplement.csv"
            self.write_csv(supplement, "Vref=0.7, T=100C, TT")
            with mock.patch.object(rollup, "PRESI_SUPPLEMENT_PATH", supplement):
                rows = rollup.read_model(workbook_path)
            de = next(r for r in rows if r["parameter"] == "SICC" and r["domain_source"] == "DE")
            self.assertEqual(de["candidate_value"], 0.287)
            self.assertEqual(de["target_status"], "supplemented_from_condition_validated_source")
            self.assertIn("Moshe_Sicc_input!E11", de["cell"])

    def test_populated_workbook_target_is_not_overridden(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workbook_path = root / "fixture.xlsx"
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Parametric_Dashboard"
            for col, value in enumerate(("SOCKET", "PARAMETER", "Domain"), start=1):
                ws.cell(5, col, value)
            ws.cell(6, 6, "typical")
            for col, value in enumerate(("Class Hot", "SICC", "DE", "V1", "(0.7V/100C) [A]", 0.3), start=1):
                ws.cell(7, col, value)
            wb.save(workbook_path)
            wb.close()
            supplement = root / "supplement.csv"
            self.write_csv(supplement, "Vref=0.7, T=100C, TT")
            with mock.patch.object(rollup, "PRESI_SUPPLEMENT_PATH", supplement):
                rows = rollup.read_model(workbook_path)
            de = next(r for r in rows if r["parameter"] == "SICC" and r["domain_source"] == "DE")
            self.assertEqual(de["candidate_value"], 0.3)
            self.assertEqual(de["target_status"], "unverified_model_approval_and_compatibility")


class CoreDiagnosticTests(unittest.TestCase):
    def test_high_core_is_flagged_and_sram_is_not_pooled(self):
        n = 40
        frame = pd.DataFrame({"VISUAL_ID": [f"U{i:03d}" for i in range(n)],
                              "sys_IAA00": np.full(n, 2.0), "sys_IAA01": np.full(n, 1.0),
                              "sys_IAA02": np.full(n, 1.0), "sys_IAA03": np.full(n, 1.0),
                              "sys_ATSRAMA00": np.full(n, 0.1)})
        records = [(f"sys_IAA{i:02d}", f"IAA{i:02d}", "system_at_ref") for i in range(4)]
        records.append(("sys_ATSRAMA00", "ATSRAMA00", "system_at_ref"))
        result = builder.core_sicc_diagnostics(frame, np.zeros(n, dtype=int), [{"name": "fixture"}],
                                               "VISUAL_ID", {"U1PU5": {"x": np.full(n, 0.95), "target": 0.95}}, records)
        high = [r for r in result if r["core"] == "IAA00"]
        self.assertEqual(len(high), 1)
        self.assertIn("higher SICC", high[0]["comment"])
        self.assertTrue(all("SRAM" not in r["core"] for r in result))


if __name__ == "__main__":
    unittest.main()
