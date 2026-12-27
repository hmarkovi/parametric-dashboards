"""Tests for the family snapshot completeness gates."""

import json
import tempfile
import unittest
from pathlib import Path

import refresh_family_products as refresh


class FamilyRefreshTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.info = {"tp": "NVLHM66B0H31N20S650"}
        self.base = "H_NVLHM66B0H31N20S650_UPS_ILAS_20261215"
        for suffix in (".csv", ".parquet"):
            (self.work / (self.base + suffix)).write_bytes(b"data")
        self.manifest = self.work / (self.base + ".manifest.json")
        self.data = {"product": "H", "tp": self.info["tp"], "units": 2, "ilas_status": "OK",
                     "ilas_columns": 2, "ilas_units_with_data": 1, "cleaning": {"raw_rows": 2}}

    def write_manifest(self):
        self.manifest.write_text(json.dumps(self.data), encoding="utf-8")

    def test_complete_snapshot_is_accepted(self):
        self.write_manifest()
        self.assertEqual(len(refresh.validate_snapshot(self.work, "H", self.info, "20261215", 100)), 3)

    def test_ilas_failure_cannot_be_promoted(self):
        self.data["ilas_status"] = "ILAS_FAILED"
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, "ILAS data unavailable"):
            refresh.validate_snapshot(self.work, "H", self.info, "20261215", 100)

    def test_sampling_cap_cannot_be_promoted(self):
        self.data["cleaning"]["raw_rows"] = 100
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, "sampling cap"):
            refresh.validate_snapshot(self.work, "H", self.info, "20261215", 100)


if __name__ == "__main__":
    unittest.main()
