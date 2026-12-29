"""Tests for read-only previously-published TP history comparisons."""

import tempfile
import unittest
from pathlib import Path

import pandas as pd

from tools import audit_published_history as audit


class PublishedHistoryAuditTests(unittest.TestCase):
    def test_detects_value_loss_separately_from_updates(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            old = root / "old.parquet"
            new = root / "new.parquet"
            pd.DataFrame({"VISUAL_ID": ["A", "B"], "LOTFROMFS": ["L1", "L2"],
                          "VMIN": [0.5, 0.6]}).to_parquet(old, index=False)
            pd.DataFrame({"VISUAL_ID": ["A", "B", "C"], "LOTFROMFS": ["L1", "L2", "L3"],
                          "VMIN": [0.51, None, 0.7]}).to_parquet(new, index=False)
            result = audit.audit_partition(old, new)
        self.assertEqual(result["missing_keys"], 0)
        self.assertEqual(result["lost_nonnull"], 1)
        self.assertEqual(result["changed_nonnull"], 1)

    def test_detects_missing_key_and_column(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            old = root / "old.parquet"
            new = root / "new.parquet"
            pd.DataFrame({"VISUAL_ID": ["A", "B"], "LOTFROMFS": ["L1", "L2"],
                          "VMIN": [0.5, 0.6]}).to_parquet(old, index=False)
            pd.DataFrame({"VISUAL_ID": ["A"], "LOTFROMFS": ["L1"]}).to_parquet(new, index=False)
            result = audit.audit_partition(old, new)
        self.assertEqual(result["missing_keys"], 1)
        self.assertEqual(result["missing_columns"], 1)


if __name__ == "__main__":
    unittest.main()
