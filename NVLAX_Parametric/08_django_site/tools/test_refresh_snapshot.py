"""Integration tests for the stable-input snapshot poller."""

import argparse
import json
import os
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from tools import refresh_snapshot as refresh


class RefreshSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.site = self.root / "site-data"
        self.published = self.root / "Published"
        self.store = self.root / "Parquet_store"
        self.report = self.published / "NVLAX_Parametric_Tracking_LATEST.html"
        self.ppt = self.published / "PPT-enabled" / "NVLAX_Parametric_Tracking_LATEST_PPT.html"
        self.report.parent.mkdir(parents=True)
        self.ppt.parent.mkdir(parents=True)
        self.report.write_text("<html>report version one</html>", encoding="utf-8")
        (self.published / "PET_SICC_LATEST.html").write_text("<html>pet version one</html>", encoding="utf-8")
        self.ppt.write_text("<html>ppt version one</html>", encoding="utf-8")
        part = self.store / "parquet" / "TP=TESTTP"
        part.mkdir(parents=True)
        pq.write_table(pa.table({"VISUAL_ID": ["U1"], "VMIN": [0.5]}), part / "data.parquet")
        self.publisher = refresh.load_publisher()
        self.args = argparse.Namespace(
            site_data=self.site, published=self.published, store=self.store,
            max_age_hours=36, keep_releases=10, dry_run=False,
            stability_seconds=1, poll_seconds=1, timeout_minutes=1,
            wait_for_change=False,
        )
        with redirect_stdout(StringIO()):
            self.assertEqual(self.publisher.main(self.publisher_args()), 0)
        self.initial_pointer = self.publisher.read_json(self.site / "CURRENT.json")

    def publisher_args(self, dry_run=False):
        args = ["--site-data", str(self.site), "--published", str(self.published),
                "--store", str(self.store), "--keep", "10", "--max-age-hours", "36"]
        return args + (["--dry-run"] if dry_run else [])

    def current_id(self):
        return self.publisher.read_json(self.site / "CURRENT.json")["release"]

    def test_unchanged_sources_do_not_create_release(self):
        with redirect_stdout(StringIO()):
            status, release_id = refresh.publish_if_ready(
                self.args, self.publisher, sleep=time.sleep,
            )
        self.assertEqual(status, "unchanged")
        self.assertEqual(release_id, self.initial_pointer["release"])

    def test_changed_stable_report_publishes_complete_release(self):
        self.report.write_text("<html>report version two with additional data</html>", encoding="utf-8")
        with redirect_stdout(StringIO()):
            status, release_id = refresh.publish_if_ready(
                self.args, self.publisher, sleep=time.sleep,
            )
        self.assertEqual(status, "published")
        self.assertNotEqual(release_id, self.initial_pointer["release"])
        rel = self.site / "releases" / release_id
        manifest = json.loads((rel / "manifest.json").read_text(encoding="utf-8"))
        self.assertIn("report/NVLAX_Parametric_Tracking_LATEST.html", manifest["files"])
        self.assertIn("report/PET_SICC_LATEST.html", manifest["files"])
        self.assertIn("report/NVLAX_Parametric_Tracking_LATEST_PPT.html", manifest["files"])
        self.assertIn("source_modified_utc", manifest["files"]["report/NVLAX_Parametric_Tracking_LATEST.html"])
        self.assertIn("source_modified_utc", manifest["files"]["parquet/TP=TESTTP/data.parquet"])
        self.assertTrue((rel / "parquet" / "TP=TESTTP" / "data.parquet").is_file())

    def test_dry_run_never_advances_pointer(self):
        self.report.write_text("<html>report version two; dry-run</html>", encoding="utf-8")
        self.args.dry_run = True
        with redirect_stdout(StringIO()):
            status, release_id = refresh.publish_if_ready(
                self.args, self.publisher, sleep=time.sleep,
            )
        self.assertEqual(status, "dry-run-ready")
        self.assertEqual(release_id, self.initial_pointer["release"])
        self.assertEqual(self.current_id(), self.initial_pointer["release"])

    def test_files_changing_during_stability_window_are_refused(self):
        def mutate_after_wait(seconds):
            time.sleep(seconds)
            self.report.write_text("<html>partially written report update</html>", encoding="utf-8")

        with self.assertRaises(refresh.InputsChanging):
            refresh.publish_if_ready(self.args, self.publisher, sleep=mutate_after_wait)
        self.assertEqual(self.current_id(), self.initial_pointer["release"])

    def test_stale_report_is_refused_without_pointer_change(self):
        old = time.time() - 48 * 3600
        os.utime(self.report, (old, old))
        with self.assertRaises(refresh.RefreshError) as caught:
            refresh.publish_if_ready(self.args, self.publisher, sleep=time.sleep)
        self.assertIn("report_stale", caught.exception.safe_reason)
        self.assertEqual(self.current_id(), self.initial_pointer["release"])

    def test_wait_for_change_returns_only_after_report_timestamp_advances(self):
        baseline = self.report.stat().st_mtime_ns

        def advance_report(_seconds):
            stat = self.report.stat()
            os.utime(self.report, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))

        refresh.wait_for_change(self.args, self.publisher, sleep=advance_report)
        self.assertGreater(self.report.stat().st_mtime_ns, baseline)


if __name__ == "__main__":
    unittest.main()
