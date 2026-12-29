"""Ensure PET SICC retains all available daily NVLAX inputs."""

import datetime as dt
import tempfile
import unittest
from pathlib import Path

import pandas as pd

import build_pet_sicc_html as pet


class DailyHistoryTests(unittest.TestCase):
    def test_reads_more_than_ten_daily_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            today = dt.date(2026, 12, 15)
            for i in range(15):
                path = root / f"Vmin_{today - dt.timedelta(days=i):%Y%m%d}.csv"
                path.write_text(f"VISUAL_ID,Program Name_CLASSHOT\nUNIT{i},NVLAXTEST\n", encoding="utf-8")
            (root / "Vmin_health.csv").write_text("invalid", encoding="utf-8")
            result = pet.load_daily_ax(str(root))
        self.assertEqual(len(result["NVLAXTEST"]), 15)
        self.assertIn("UNIT14", set(result["NVLAXTEST"]["VISUAL_ID"]))

    def test_daily_only_token_is_not_dropped_from_older_tp_schema(self):
        token = "VA-NA-IAA0-SICC_SYSTEM_AT_REF_CLASSHOT"
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "old.csv"
            path.write_text("VISUAL_ID\nA\n", encoding="utf-8")
            recent = pd.DataFrame({"VISUAL_ID": ["B"], token: [1.25]})
            merged = pet.read_ax_sources(str(path), ["VISUAL_ID"], ["VISUAL_ID", token], recent)
        self.assertEqual(set(merged["VISUAL_ID"]), {"A", "B"})
        self.assertEqual(merged.loc[merged["VISUAL_ID"] == "B", token].iloc[0], 1.25)


if __name__ == "__main__":
    unittest.main()
