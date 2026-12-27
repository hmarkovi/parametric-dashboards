"""Check a specified SQLite database without creating it or reading user records.

Run against the effective database path confirmed by the IIS owner. This checks
schema only; it does not prove which database the FastCGI process actually uses.
For nonempty databases, use an approved, consistent snapshot: immutable SQLite
reads do not lock the database and are not safe against concurrent writes.
"""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path


REQUIRED_COLUMNS = {
    "django_migrations": {"app", "name"},
    "portal_accessrequest": {"id", "idsid", "email", "message", "status", "created", "updated", "decided_by"},
    "portal_alloweduser": {"id", "email", "idsid", "role", "kind", "added_by", "created"},
    "portal_comment": {"id", "tp", "ww", "metric", "lot", "visual_id", "text", "author", "created"},
}
REQUIRED_MIGRATIONS = ("0001_initial", "0002_alloweduser_kind")


def inspect_database(path):
    path = Path(path).absolute()
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return {"status": "FAIL", "reason": "database file does not exist"}
    except OSError as exc:
        return {"status": "BLOCKED", "reason": f"cannot stat database: {type(exc).__name__}"}
    if size == 0:
        return {"status": "FAIL", "reason": "database file is empty", "size_bytes": 0}

    # immutable=1 prevents SQLite from writing locks/sidecars. It ignores WAL
    # contents, so refuse to report a potentially stale result if a WAL exists.
    try:
        if Path(str(path) + "-wal").exists():
            return {"status": "BLOCKED", "reason": "WAL present; obtain an approved consistent snapshot"}
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            missing_tables = sorted(REQUIRED_COLUMNS.keys() - tables)
            missing_columns = {}
            for table, expected in REQUIRED_COLUMNS.items():
                if table in tables:
                    columns = {row[1] for row in db.execute(f'PRAGMA table_info("{table}")')}
                    missing = sorted(expected - columns)
                    if missing:
                        missing_columns[table] = missing
            applied = set()
            if "django_migrations" in tables and "django_migrations" not in missing_columns:
                applied = {row[0] for row in db.execute(
                    "SELECT name FROM django_migrations WHERE app = ?", ("portal",)
                )}
            missing_migrations = sorted(set(REQUIRED_MIGRATIONS) - applied)
    except (OSError, sqlite3.Error) as exc:
        return {"status": "BLOCKED", "reason": f"cannot safely inspect database: {type(exc).__name__}"}

    return {
        "status": "FAIL" if missing_tables or missing_columns or missing_migrations else "PASS",
        "note": "Results require a stable snapshot; immutable reads do not lock the database.",
        "size_bytes": size,
        "missing_tables": missing_tables,
        "missing_columns": missing_columns,
        "missing_portal_migrations": missing_migrations,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", help="Effective SQLite database path, confirmed by IIS owner")
    result = inspect_database(parser.parse_args().database)
    print(json.dumps(result, indent=2))
    return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())