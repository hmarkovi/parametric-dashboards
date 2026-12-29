"""Exercise complete-site store staging using disposable Parquet fixtures."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

from tools import stage_complete_store as stage


class StageStoreTests(unittest.TestCase):
    def test_selects_longest_existing_partition(self):
        self.assertEqual(stage.partition_name("NVLAX25H00S644", ["NVLAX25H0", "NVLAX25H00"]), "NVLAX25H00")
        self.assertEqual(stage.partition_name("NVLHX123", ["NVLAX25H0"]), "NVLHX123")

    def test_copies_historical_and_adds_aggregate_without_changing_original(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            original = root / "old"
            part = original / "parquet" / "TP=NVLAX25H00" / "data.parquet"
            part.parent.mkdir(parents=True)
            pd.DataFrame({"VISUAL_ID": ["A"], "LOTFROMFS": ["L1"], "Program Name_CLASSHOT": ["NVLAX25H00S644"],
                          "VALUE": [1.0]}).to_parquet(part, index=False)
            data = pd.DataFrame({"VISUAL_ID": ["B", "C"], "LOTFROMFS": ["L2", "L3"],
                                 "Program Name_CLASSHOT": ["NVLAX25H00S644", "NVLHX123"], "VALUE": [2.0, 3.0]})
            target = root / "new"
            with mock.patch.object(stage.daily, "read_source", return_value=(data, "")):
                self.assertEqual(stage.main(["--aggregate", str(root / "aggregate.csv"), "--source-store", str(original),
                                             "--staged-store", str(target)]), 0)
            self.assertEqual(len(pd.read_parquet(part)), 1)
            self.assertEqual(len(pd.read_parquet(target / "parquet" / "TP=NVLAX25H00" / "data.parquet")), 2)
            self.assertEqual(len(pd.read_parquet(target / "parquet" / "TP=NVLHX123" / "data.parquet")), 1)
            self.assertTrue((target / "aggregate_manifest.json").exists())


if __name__ == "__main__":
    unittest.main()
