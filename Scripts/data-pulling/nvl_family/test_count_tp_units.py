"""Tests for deterministic NVL family released-TP selection."""

import unittest

import pandas as pd

import count_tp_units as selector


class LatestReleasedTpTests(unittest.TestCase):
    def setUp(self):
        self.products = {"H": {"prefix": "NVLHM6", "tp": "NVLHM66B0H31H10S644", "devrevstep": "B0"}}

    def test_prefers_newest_released_tp_over_1000_units(self):
        counts = pd.DataFrame([
            {"prefix": "NVLHM6", "tp": "NVLHM66B0H31H10S644", "released": True,
             "units": 900, "last_end": pd.Timestamp("2026-12-15", tz="UTC")},
            {"prefix": "NVLHM6", "tp": "NVLHM66B0H31M00S647", "released": True,
             "units": 1300, "last_end": pd.Timestamp("2026-12-10", tz="UTC")},
        ])

        selected = selector.select_latest_products(self.products, counts, 30)["H"]

        self.assertEqual(selected["tp"], "NVLHM66B0H31M00S647")
        self.assertEqual(selected["devrevstep"], "B0")
        self.assertEqual(selected["rule"], ">1000 units")

    def test_falls_back_to_newest_released_tp_with_units(self):
        counts = pd.DataFrame([
            {"prefix": "NVLHM6", "tp": "NVLHM66B0H31H10S644", "released": True,
             "units": 900, "last_end": pd.Timestamp("2026-12-15", tz="UTC")},
            {"prefix": "NVLHM6", "tp": "NVLHM66B0H31M00S647", "released": True,
             "units": 800, "last_end": pd.Timestamp("2026-12-10", tz="UTC")},
        ])

        selected = selector.select_latest_products(self.products, counts, 30)["H"]

        self.assertEqual(selected["tp"], "NVLHM66B0H31H10S644")
        self.assertEqual(selected["rule"], "newest TP with units")


if __name__ == "__main__":
    unittest.main()
