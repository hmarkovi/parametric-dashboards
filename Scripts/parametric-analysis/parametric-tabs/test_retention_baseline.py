"""Protect established pre/post-PRQ retention policy with isolated fixtures."""

import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import weekly_parquet_store as store


class RetentionBaselineTests(unittest.TestCase):
    def test_pre_prq_and_unknown_are_kept_post_prq_is_report_only(self):
        cutoff = dt.date.fromisoformat(store.KEEP_RELEASED_BEFORE_DEFAULT)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            names = ("PRE", "UNKNOWN", "POST")
            entries = {}
            for name in names:
                path = root / f"{name}.csv"
                path.write_text("VISUAL_ID,LOTFROMFS\nA,L\n", encoding="utf-8")
                part = store.part_path(root, name)
                part.parent.mkdir(parents=True)
                part.touch()
                entries[name] = {"source": str(path), "last_update": "2020-01-01T00:00:00", "verified": True}
            release_dates = {"PRE": cutoff - dt.timedelta(days=1), "POST": cutoff + dt.timedelta(days=1)}
            with mock.patch.object(store, "load_manifest", return_value={"tps": entries}), \
                    mock.patch.object(store, "csv_keys", return_value={"A||L"}), \
                    mock.patch.object(store, "part_keys", return_value={"A||L"}):
                rows = store.retention_report(root, root, store.DEFAULT_RETENTION_WEEKS, [], False, cutoff, release_dates)
            actions = {row["tp"]: row["action"] for row in rows}
            self.assertIn("before PRQ+2WW", actions["PRE"])
            self.assertEqual(actions["UNKNOWN"], "keep (release date unknown)")
            self.assertEqual(actions["POST"], "eligible for deletion (report only)")
            self.assertTrue(all((root / f"{name}.csv").exists() for name in names))


if __name__ == "__main__":
    unittest.main()
