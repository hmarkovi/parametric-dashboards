"""Regression tests for the Parquet store's multi-source upsert."""

import unittest

import pandas as pd

import weekly_parquet_store as store


class UpsertTests(unittest.TestCase):
    def test_mixed_source_dtype_keeps_newest_nonempty_values(self):
        old = pd.DataFrame({
            "VISUAL_ID": ["A", "B"],
            "LOTFROMFS": ["LOT1", "LOT1"],
            "VALUE": [1.25, 2.5],
            "TOKEN": ["old", "keep"],
        })
        new = pd.DataFrame({
            "VISUAL_ID": ["A", "C"],
            "LOTFROMFS": ["LOT1", "LOT2"],
            "VALUE": ["3.75", "4.5"],
            "TOKEN": [None, "new"],
        })

        merged = store.upsert(old, new).set_index("VISUAL_ID")

        self.assertEqual(set(merged.index), {"A", "B", "C"})
        self.assertEqual(str(merged.loc["A", "VALUE"]), "3.75")
        self.assertEqual(merged.loc["A", "TOKEN"], "old")
        self.assertEqual(merged.loc["B", "TOKEN"], "keep")
        self.assertEqual(merged.loc["C", "TOKEN"], "new")

    def test_same_visual_id_in_different_lots_is_preserved(self):
        old = pd.DataFrame({"VISUAL_ID": ["A"], "LOTFROMFS": ["LOT1"], "X": [1.0]})
        new = pd.DataFrame({"VISUAL_ID": ["A"], "LOTFROMFS": ["LOT2"], "X": [2.0]})

        merged = store.upsert(old, new)

        self.assertEqual(len(merged), 2)
        self.assertEqual(set(store.make_key(merged)), {"A||LOT1", "A||LOT2"})


if __name__ == "__main__":
    unittest.main()
