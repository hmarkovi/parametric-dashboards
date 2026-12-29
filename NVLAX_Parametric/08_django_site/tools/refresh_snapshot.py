"""Safely poll published NVLAX inputs and publish complete immutable site snapshots.

Run from the canonical parametric-dashboards checkout. Uses publish_to_site.py as
its only release writer; no source report or Parquet data is modified.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import hashlib
import importlib.util
import io
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Callable, Iterable

SITE_DATA = Path(r"\\HAGWWW1306.ger.corp.intel.com\binsplit-parametric$\data-selfservice-20261215")
PUBLISHED = Path(r"\\ger\ec\proj\ha\mmgbd\MMGBD_PSA\Products\NVL\NVL-AX\Parametric tools automation\Published")
STORE = Path(r"\\ger\ec\proj\ha\mmgbd\MMGBD_PSA\Products\NVL\NVL-AX\Weekly data pull\Parquet_store_full")
RELEASE_ID_RE = re.compile(r"^\d{8}_\d{6}$")


class RefreshError(Exception):
    """A safe refresh could not be completed."""

    def __init__(self, message: str, safe_reason: str = "refresh_blocked"):
        super().__init__(message)
        self.safe_reason = safe_reason


class InputsChanging(RefreshError):
    """At least one input changed during the stability window."""


def load_publisher():
    path = Path(__file__).with_name("publish_to_site.py")
    spec = importlib.util.spec_from_file_location("nvlax_site_publisher", path)
    if spec is None or spec.loader is None:
        raise RefreshError("publisher module unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def input_signature(files: Iterable[tuple[str, Path]]) -> tuple[tuple[str, str, int, int], ...]:
    result = []
    for relative, path in files:
        stat = path.stat()
        result.append((relative, str(path.resolve()), stat.st_size, stat.st_mtime_ns))
    return tuple(sorted(result))


def input_hashes(files: Iterable[tuple[str, Path]]) -> dict[str, str]:
    return {relative: sha256(path) for relative, path in files}


def wait_for_stable_inputs(
    gather: Callable[[], list[tuple[str, Path]]],
    stability_seconds: int,
    poll_seconds: int,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[list[tuple[str, Path]], dict[str, str]]:
    """Require the entire report/PPT/Parquet input set to remain stable, then hash it."""
    first_files = gather()
    first_signature = input_signature(first_files)
    deadline = time.monotonic() + stability_seconds
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        sleep(min(poll_seconds, remaining))
    second_files = gather()
    if input_signature(second_files) != first_signature:
        raise InputsChanging("source files changed during the stability window")

    hashes = input_hashes(second_files)
    # Detect a write that starts while hashing, even if a copy would otherwise
    # capture a mixture of two source versions.
    if input_signature(gather()) != first_signature:
        raise InputsChanging("source files changed while their checksums were calculated")
    return second_files, hashes


def active_manifest_hashes(publisher, site_data: Path) -> tuple[str | None, dict[str, str]]:
    pointer = publisher.read_json(site_data / "CURRENT.json") or {}
    release_id = pointer.get("release")
    if not isinstance(release_id, str) or not RELEASE_ID_RE.fullmatch(release_id):
        return None, {}
    manifest = publisher.read_json(site_data / "releases" / release_id / "manifest.json") or {}
    entries = manifest.get("files", {})
    hashes = {
        relative: entry["sha256"]
        for relative, entry in entries.items()
        if isinstance(entry, dict) and isinstance(entry.get("sha256"), str)
    }
    return release_id, hashes


def active_manifest_details(publisher, site_data: Path) -> dict:
    pointer = publisher.read_json(site_data / "CURRENT.json") or {}
    release_id = pointer.get("release")
    if not isinstance(release_id, str) or not RELEASE_ID_RE.fullmatch(release_id):
        return {"report_built_utc": None, "latest_parquet_source_utc": None, "parquet_partitions": 0}
    manifest = publisher.read_json(site_data / "releases" / release_id / "manifest.json") or {}
    files = manifest.get("files", {})
    parquet_times = [
        entry.get("source_modified_utc")
        for relative, entry in files.items()
        if relative.startswith("parquet/TP=") and isinstance(entry, dict)
        and isinstance(entry.get("source_modified_utc"), str)
    ]
    return {
        "report_built_utc": (manifest.get("pointer") or {}).get("built"),
        "latest_parquet_source_utc": max(parquet_times) if parquet_times else None,
        "parquet_partitions": sum(relative.startswith("parquet/TP=") for relative in files),
    }


def audit_path() -> Path:
    root = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    return root / "NVLAX" / "SiteSnapshotRefresh" / "refresh-audit.jsonl"


def append_audit(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, sort_keys=True) + "\n")


@contextlib.contextmanager
def exclusive_lock(path: Path):
    """Cross-process lock for Windows scheduled runs and manual invocations."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt

            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise RefreshError("another snapshot refresh is already running") from exc
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise RefreshError("another snapshot refresh is already running") from exc
            try:
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site-data", type=Path, default=SITE_DATA)
    parser.add_argument("--published", type=Path, default=PUBLISHED)
    parser.add_argument("--store", type=Path, default=STORE)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--poll-once", action="store_true", help="check once; publish only a stable changed release")
    modes.add_argument("--wait-for-change", action="store_true", help="wait for a new report, then publish when stable")
    parser.add_argument("--timeout-minutes", type=int, default=120)
    parser.add_argument("--poll-seconds", type=int, default=120)
    parser.add_argument("--stability-seconds", type=int, default=120)
    parser.add_argument("--max-age-hours", type=float, default=36)
    parser.add_argument("--keep-releases", type=int, default=10)
    parser.add_argument("--dry-run", action="store_true", help="run stability and publisher gates without publishing")
    return parser


def validate_args(args) -> None:
    if args.timeout_minutes < 1:
        raise RefreshError("timeout must be at least one minute")
    if args.poll_seconds < 1 or args.stability_seconds < 1:
        raise RefreshError("poll and stability intervals must be positive")
    if args.max_age_hours <= 0 or args.keep_releases < 2:
        raise RefreshError("max age must be positive and at least two releases must be retained")


def _files(publisher, args):
    try:
        return publisher.gather(args.published, args.store, args.max_age_hours)
    except publisher.Gate as exc:
        message = str(exc)
        if "report is" in message and "limit" in message:
            match = re.search(r"report is ([\d.]+) h old \(limit ([\d.]+) h\)", message)
            reason = f"report_stale_{match.group(1)}h_limit_{match.group(2)}h" if match else "report_stale"
        elif "report not found" in message:
            reason = "report_missing"
        elif "no Parquet partitions" in message:
            reason = "parquet_partitions_missing"
        else:
            reason = "publisher_input_gate_refused"
        raise RefreshError("source input gate refused this snapshot", reason) from None


def publish_if_ready(args, publisher=None, sleep=time.sleep) -> tuple[str, str | None]:
    publisher = publisher or load_publisher()
    gather = lambda: _files(publisher, args)
    stable_files, hashes = wait_for_stable_inputs(
        gather, args.stability_seconds, args.poll_seconds, sleep=sleep
    )
    release_id, current_hashes = active_manifest_hashes(publisher, args.site_data)
    if hashes == current_hashes:
        return "unchanged", release_id

    # Re-run the publisher's gates immediately before the release write. Never
    # set --force: report age, Parquet availability, and shrink checks stay active.
    dry_args = [
        "--site-data", str(args.site_data), "--published", str(args.published),
        "--store", str(args.store), "--keep", str(args.keep_releases),
        "--max-age-hours", str(args.max_age_hours), "--dry-run",
    ]
    dry_output = io.StringIO()
    with contextlib.redirect_stdout(dry_output):
        dry_exit = publisher.main(dry_args)
    if dry_exit != 0:
        safe_reason = "publisher_safety_gate_refused"
        for line in dry_output.getvalue().splitlines():
            if "REFUSED:" not in line:
                continue
            message = line.split("REFUSED:", 1)[1]
            if "rows dropped" in message:
                safe_reason = "parquet_row_shrink_gate"
            elif "report shrank" in message:
                safe_reason = "report_size_shrink_gate"
            elif "report is" in message and "limit" in message:
                match = re.search(r"report is ([\d.]+) h old \(limit ([\d.]+) h\)", message)
                safe_reason = f"report_stale_{match.group(1)}h_limit_{match.group(2)}h" if match else "report_stale"
        raise RefreshError("publisher safety gate refused this snapshot", safe_reason)
    if args.dry_run:
        return "dry-run-ready", release_id

    if input_signature(gather()) != input_signature(stable_files):
        raise InputsChanging("source files changed after the publisher safety gate")
    if input_hashes(gather()) != hashes:
        raise InputsChanging("source checksums changed immediately before publishing")

    publish_args = [arg for arg in dry_args if arg != "--dry-run"]
    with contextlib.redirect_stdout(io.StringIO()):
        publish_exit = publisher.main(publish_args)
    if publish_exit != 0:
        raise RefreshError("publisher failed; the previous release remains active", "publisher_failed")
    pointer = publisher.read_json(args.site_data / "CURRENT.json") or {}
    new_id = pointer.get("release")
    if not isinstance(new_id, str) or new_id == release_id:
        raise RefreshError("publisher did not advance the release pointer")
    return "published", new_id


def wait_for_change(args, publisher, sleep=time.sleep) -> None:
    report = args.published / publisher.REPORT
    baseline = report.stat().st_mtime_ns if report.is_file() else None
    deadline = time.monotonic() + args.timeout_minutes * 60
    while time.monotonic() < deadline:
        sleep(min(args.poll_seconds, max(0, deadline - time.monotonic())))
        if report.is_file():
            current = report.stat().st_mtime_ns
            if baseline is None or current > baseline:
                return
    raise RefreshError("timed out waiting for the published report to change")


def main(argv=None) -> int:
    args = create_parser().parse_args(argv)
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    log_path = audit_path()
    lock_path = log_path.with_name("refresh.lock")
    publisher = load_publisher()
    try:
        validate_args(args)
        with exclusive_lock(lock_path):
            if args.wait_for_change:
                wait_for_change(args, publisher)
            status, release_id = publish_if_ready(args, publisher)
            record = {
                "timestamp_utc": now, "status": status, "release": release_id,
                "dry_run": args.dry_run,
                **active_manifest_details(publisher, args.site_data),
            }
            append_audit(log_path, record)
            print(json.dumps(record, sort_keys=True))
            return 0
    except Exception as exc:  # no exception text: it can contain UNC paths
        record = {
            "timestamp_utc": now, "status": "blocked", "error_type": type(exc).__name__,
            "reason": getattr(exc, "safe_reason", "check_configuration_or_source_access"),
            "dry_run": args.dry_run,
        }
        try:
            append_audit(log_path, record)
        except OSError:
            pass
        print(json.dumps(record, sort_keys=True), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
