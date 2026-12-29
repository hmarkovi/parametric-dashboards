"""Tests for the non-mutating SQLite schema preflight."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from tools.check_database_readonly import REQUIRED_COLUMNS, REQUIRED_MIGRATIONS, inspect_database


class DatabasePreflightTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "test.sqlite3"

    def test_missing_database_is_not_created(self):
        self.assertEqual(inspect_database(self.db)["status"], "FAIL")
        self.assertFalse(self.db.exists())

    def test_empty_database_is_not_modified(self):
        self.db.touch()
        self.assertEqual(inspect_database(self.db)["reason"], "database file is empty")
        self.assertEqual(self.db.stat().st_size, 0)
        self.assertEqual(list(self.db.parent.iterdir()), [self.db])

    def test_missing_schema_is_reported(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("CREATE TABLE unrelated (id INTEGER)")
        result = inspect_database(self.db)
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("portal_accessrequest", result["missing_tables"])

    def test_expected_schema_and_migrations_pass(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            for table, columns in REQUIRED_COLUMNS.items():
                definitions = ", ".join(f'"{column}" TEXT' for column in sorted(columns))
                db.execute(f'CREATE TABLE "{table}" ({definitions})')
            db.executemany("INSERT INTO django_migrations (app, name) VALUES (?, ?)",
                           [("portal", name) for name in REQUIRED_MIGRATIONS])
        self.assertEqual(inspect_database(self.db)["status"], "PASS")

    def test_wal_sidecar_blocks_immutable_inspection(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("CREATE TABLE example (id INTEGER)")
        Path(str(self.db) + "-wal").touch()
        self.assertEqual(inspect_database(self.db)["status"], "BLOCKED")


if __name__ == "__main__":
    unittest.main()