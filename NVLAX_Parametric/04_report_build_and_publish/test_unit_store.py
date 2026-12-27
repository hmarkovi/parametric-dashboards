"""Tests for the per-unit store: one partition per key, cell-level upsert, ledger-safe retention."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pandas as pd

import unit_store as us
import weekly_parquet_store as ws


def frame(rows):
    return pd.DataFrame(rows, columns=["VISUAL_ID", "LOTFROMFS", "PROG", "V"])


class IngestTests(unittest.TestCase):
    def ingest(self, store, df, name="src.csv"):
        d = SimpleNamespace(prog_col="PROG", unmapped=[{"family": "F", "token": "T", "count": 1}])
        manifest = ws.load_manifest(store)
        index = us.load_index(store)
        with mock.patch.object(ws, "read_source_frame", return_value=(df, d, "")):
            src = store / "src.csv"
            src.write_text("x", encoding="utf-8")
            res = us.ingest_source(src, store, index, manifest)
        ws.save_manifest(store, manifest)
        return res, index

    def test_key_stays_in_first_partition_and_cells_merge(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp)
            self.ingest(store, frame([["A", "L1", "P1", 1.0], ["B", "L1", "P2", 2.0]]))
            res, index = self.ingest(store, frame([["A", "L1", "P2", None], ["C", "L1", "P2", 3.0]]))
            self.assertEqual(res["new_keys"], 1)
            self.assertEqual(index["A||L1"], "P1")  # the key is not duplicated into the new program's partition
            self.assertEqual(index["C||L1"], "P2")
            p1 = pd.read_parquet(ws.part_path(store, "P1")).set_index("VISUAL_ID")
            self.assertEqual(p1.loc["A", "PROG"], "P2")  # newest non-empty cell wins
            self.assertEqual(p1.loc["A", "V"], 1.0)  # empty new cell keeps the old value
            keys = [k for tp in ("P1", "P2") for k in ws.make_key(pd.read_parquet(ws.part_path(store, tp)))]
            self.assertEqual(len(keys), len(set(keys)))

    def test_reingest_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp)
            df = frame([["A", "L1", "P1", 1.0], ["A", "L1", "P1", 1.0]])
            self.ingest(store, df)
            first = pd.read_parquet(ws.part_path(store, "P1"))
            res, _ = self.ingest(store, df)
            self.assertEqual(res["new_keys"], 0)
            pd.testing.assert_frame_equal(first, pd.read_parquet(ws.part_path(store, "P1")))

    def test_blank_program_goes_to_placeholder_partition(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp)
            _, index = self.ingest(store, frame([["A", "L1", None, 1.0]]))
            self.assertEqual(index["A||L1"], us.NO_PROGRAM)


class UpsertAndExportTests(unittest.TestCase):
    def test_upsert_with_few_duplicates_matches_the_full_groupby(self):
        old = pd.DataFrame({"VISUAL_ID": ["A", "B", "C", "D"], "LOTFROMFS": "L", "X": [1.0, 2.0, 3.0, 4.0], "Y": [None, 5.0, None, 7.0]})
        new = pd.DataFrame({"VISUAL_ID": ["B", "E"], "LOTFROMFS": "L", "X": [None, 9.0], "Y": [6.0, None], "Z": ["z", "w"]})
        got = ws.upsert(old.copy(), new.copy())
        both = pd.concat([old, new], ignore_index=True)
        both["_key"] = ws.make_key(both)
        want = both.groupby("_key", sort=False).last().reset_index(drop=True)
        pd.testing.assert_frame_equal(got[list(want.columns)], want)  # same rows, same order, newest non-empty cell wins

    def test_export_filters_program_lot_and_columns(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "store"
            for tp, vid in (("P1", "A"), ("P2", "B")):
                ws.part_path(store, tp).parent.mkdir(parents=True)
                pd.DataFrame({"VISUAL_ID": [vid], "LOTFROMFS": ["L1"], "ILAS_1": [1.0], "Socket Id": ["S"]}).to_parquet(ws.part_path(store, tp))
            out = Path(tmp) / "slice.csv"
            args = SimpleNamespace(store=str(store), tp=["P1"], lot=["l1"], visual_id=[], columns=["ILAS*"], out=str(out))
            self.assertEqual(us.cmd_export(args), 0)
            got = pd.read_csv(out)
            self.assertEqual(list(got.columns), ["TP", "VISUAL_ID", "LOTFROMFS", "ILAS_1"])
            self.assertEqual(got["VISUAL_ID"].tolist(), ["A"])


class RetentionTests(unittest.TestCase):
    def test_only_verified_unchanged_and_old_sources_are_eligible(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "store"
            raw = Path(tmp) / "Vmin_20200101.csv"
            raw.write_text("VISUAL_ID,LOTFROMFS\nA,L1\n", encoding="utf-8")
            stat = raw.stat()
            ledger = {"sources": {str(raw): {"verified": True, "size": stat.st_size, "mtime": stat.st_mtime}}}
            us.save_ledger(store, ledger)
            with mock.patch.object(us, "load_index", return_value={"A||L1": "P"}):
                rows = us.retention(store, 3, False, None)
                self.assertTrue(rows[0]["action"].startswith("eligible"))
            with mock.patch.object(us, "load_index", return_value={}):
                self.assertTrue(us.retention(store, 3, False, None)[0]["action"].startswith("keep (keys missing"))
            self.assertTrue(raw.exists())  # report only never deletes


if __name__ == "__main__":
    unittest.main()
