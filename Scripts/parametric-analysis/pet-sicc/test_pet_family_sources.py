"""PET SICC must not silently omit a selected family program."""

import json
import tempfile
import unittest
from pathlib import Path

import build_pet_sicc_html as pet


class FamilySourcesTests(unittest.TestCase):
    def test_selects_completed_top_level_snapshot(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "HX_NVLHX66C0H13J30S648_UPS_ILAS_20261215.parquet"
            path.write_bytes(b"data")
            path.with_suffix(".manifest.json").write_text(json.dumps({
                "product": "HX", "tp": "NVLHX66C0H13J30S648", "ilas_status": "OK_MEMORY_SAFE"
            }), encoding="utf-8")
            result = pet.family_sources(str(root), {"HX": {"tp": "NVLHX66C0H13J30S648"}})
            self.assertEqual(result[0][1], str(path))

    def test_missing_or_failed_manifest_blocks_report(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "HX_NVLHX66C0H13J30S648_UPS_ILAS_20261215.parquet"
            path.write_bytes(b"data")
            path.with_suffix(".manifest.json").write_text(json.dumps({
                "product": "HX", "tp": "NVLHX66C0H13J30S648", "ilas_status": "ILAS_FAILED"
            }), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "HX: NVLHX66C0H13J30S648"):
                pet.family_sources(str(root), {"HX": {"tp": "NVLHX66C0H13J30S648"}})


if __name__ == "__main__":
    unittest.main()
