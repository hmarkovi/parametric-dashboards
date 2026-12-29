"""Tests for full historical daily-source and cross-product selection."""

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

import build_daily_report as report


class DailySourceSelectionTests(unittest.TestCase):
    def test_includes_all_daily_files_not_just_latest_ten(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            per_tp = root / "per-tp"
            per_tp.mkdir()
            (per_tp / "TP.csv").touch()
            today = dt.date(2026, 12, 15)
            for offset in range(15):
                (root / f"Vmin_{today - dt.timedelta(days=offset):%Y%m%d}.csv").touch()
            (root / "Vmin_health.csv").touch()
            files = report.collect_sources(root, per_tp)

        self.assertEqual(len(files), 16)
        self.assertEqual(files[0].name, "TP.csv")
        self.assertEqual(files[1].name, "Vmin_20261201.csv")
        self.assertEqual(files[-1].name, "Vmin_20261215.csv")


class CrossProductSourceSelectionTests(unittest.TestCase):
    def test_selects_latest_complete_snapshot_for_every_product_family(self):
        tps = {
            "H": "NVLHM66B0H31M00S647", "HX": "NVLHX66C0H13K00S647",
            "P": "NVLPM69B0H37C00S646", "S8C": "NVLS336A0H55G00S646",
            "S16C": "NVLS567B0H16N00S648", "S28C": "NVLS763C0H03U30S645",
            "S28C_bLLC": "NVLSB63A0H54V30S645", "S52C_bLLC": "NVLSB76B0H06K1DS646",
            "U": "NVLUM68A0H20T00S648",
        }
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for product, tp in tps.items():
                for date in ("20261107", "20261201"):
                    path = root / f"{product}_{tp}_UPS_ILAS_{date}.parquet"
                    path.write_bytes(b"data")
                    path.with_suffix(".manifest.json").write_text(json.dumps({
                        "product": product, "tp": tp,
                        "ilas_status": "OK_MEMORY_SAFE" if product == "S28C_bLLC" else "OK"
                    }), encoding="utf-8")
            old_tp = "NVLHX66C0H13J10S645"
            old_path = root / f"HX_{old_tp}_UPS_ILAS_20261107.parquet"
            old_path.write_bytes(b"data")
            old_path.with_suffix(".manifest.json").write_text(json.dumps({
                "product": "HX", "tp": old_tp, "ilas_status": "OK"
            }), encoding="utf-8")
            selected = report.collect_cross_sources(root)

        self.assertEqual(len(selected), 10)
        self.assertEqual({report.CROSS_RX.match(path.name)["prod"] for path in selected}, set(tps))
        self.assertIn(old_path, selected)
        self.assertTrue(all(path == old_path or path.name.endswith("20261201.parquet") for path in selected))

    def test_missing_selected_family_blocks_the_report(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(SystemExit, "No validated snapshot"):
                report.collect_cross_sources(Path(temp))


if __name__ == "__main__":
    unittest.main()
