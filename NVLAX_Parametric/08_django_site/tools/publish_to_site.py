"""Push the latest report + Parquet store to the NVLAX site as an immutable release.

    python publish_to_site.py --site-data \\\\HAGWWW1306\\<site-share>\\data

Layout written:  <site-data>\\releases\\<YYYYMMDD_HHMMSS>\\{report\\*.html, parquet\\TP=*\\data.parquet, manifest.json}
                 <site-data>\\CURRENT.json      (flipped last, atomically)

The website only ever reads the release named in CURRENT.json, so a failed or partial run never changes
what users see. Exit codes: 0 published (or dry-run ok), 2 a safety gate refused, 3 copy/verify failed.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

DEFAULT_PUBLISHED = Path(r"R:\Products\NVL\NVL-AX\Parametric tools automation\Published")
DEFAULT_STORE = Path(r"R:\Products\NVL\NVL-AX\Weekly data pull\Parquet_store")
REPORT = "NVLAX_Parametric_Tracking_LATEST.html"
PPT = "NVLAX_Parametric_Tracking_LATEST_PPT.html"
PET = "PET_SICC_LATEST.html"
SORT = "SORT_CDYN_LATEST.html"


class Gate(Exception):
    pass


def log(msg):
    print(f"[publish {dt.datetime.now():%H:%M:%S}] {msg}", flush=True)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(4 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parquet_rows(path):
    import pyarrow.parquet as pq

    return pq.ParquetFile(path).metadata.num_rows


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001
        return None


def write_json_atomic(path, obj):
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def gather(published, store, max_age_h):
    report = published / REPORT
    ppt = published / "PPT-enabled" / PPT
    pet = published / PET
    if not report.is_file():
        raise Gate(f"report not found: {report}")
    if not pet.is_file():
        raise Gate(f"PET SICC report not found: {pet}")
    age_h = (time.time() - report.stat().st_mtime) / 3600
    if age_h > max_age_h:
        raise Gate(f"report is {age_h:.1f} h old (limit {max_age_h} h): {report}")
    pet_age_h = (time.time() - pet.stat().st_mtime) / 3600
    if pet_age_h > max_age_h:
        raise Gate(f"PET SICC report is {pet_age_h:.1f} h old (limit {max_age_h} h): {pet}")
    pair_tolerance_s = 2 * 3600
    for label, companion in (("PPT", ppt), ("PET SICC", pet)):
        if companion.is_file() and abs(report.stat().st_mtime - companion.stat().st_mtime) > pair_tolerance_s:
            raise Gate(f"report and {label} artifacts were not refreshed together")
    parts = sorted((store / "parquet").glob("TP=*/data.parquet"))
    if not parts:
        raise Gate(f"no Parquet partitions under {store / 'parquet'}")
    files = [("report/" + REPORT, report), ("report/" + PET, pet)]
    if ppt.is_file():
        files.append(("report/" + PPT, ppt))
    sort = published / SORT
    if sort.is_file():
        sort_age_h = (time.time() - sort.stat().st_mtime) / 3600
        if sort_age_h > max_age_h:
            log(f"Sort CDYN report is {sort_age_h:.1f} h old (limit {max_age_h} h); not published: {sort}")
        else:
            files.append(("report/" + SORT, sort))
    else:
        log(f"Sort CDYN report not found (optional, not published): {sort}")
    files += [(f"parquet/{p.parent.name}/data.parquet", p) for p in parts]
    return files


def check_against_current(files, current, force):
    """Refuse a release that is suspiciously smaller than the one being served."""
    rows = sum(parquet_rows(src) for rel, src in files if rel.startswith("parquet/"))
    report_size = next(src.stat().st_size for rel, src in files if rel == "report/" + REPORT)
    prev = (current or {}).get("rows"), (current or {}).get("report_bytes")
    if not force and prev[0] and rows < 0.8 * prev[0]:
        raise Gate(f"rows dropped {prev[0]} -> {rows} (>20%); use --force if intended")
    if not force and prev[1] and report_size < 0.5 * prev[1]:
        raise Gate(f"report shrank {prev[1]} -> {report_size} bytes (>50%); use --force if intended")
    return rows, report_size


def copy_release(files, tmp):
    manifest = {}
    for rel, src in files:
        source_modified = dt.datetime.fromtimestamp(
            src.stat().st_mtime, tz=dt.timezone.utc
        ).isoformat(timespec="seconds")
        dst = tmp / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        want = sha256(src)
        shutil.copyfile(src, dst)
        if sha256(dst) != want:
            raise IOError(f"checksum mismatch after copy: {rel}")
        manifest[rel] = {
            "sha256": want, "bytes": dst.stat().st_size,
            "source_modified_utc": source_modified,
        }
        log(f"copied {rel} ({manifest[rel]['bytes'] / 1e6:.1f} MB)")
    return manifest


def retention(releases, current_id, keep):
    ids = sorted(p.name for p in releases.iterdir() if p.is_dir() and not p.name.startswith("."))
    for rid in ids[:-keep]:
        if rid != current_id:
            shutil.rmtree(releases / rid, ignore_errors=True)
            log(f"removed old release {rid}")
    for p in releases.glob(".incoming-*"):
        if time.time() - p.stat().st_mtime > 86400:
            shutil.rmtree(p, ignore_errors=True)


def rollback(site, rid):
    rel = site / "releases" / rid
    man = read_json(rel / "manifest.json")
    if not man:
        raise Gate(f"release {rid} not found or has no manifest")
    write_json_atomic(site / "CURRENT.json", {**man["pointer"], "release": rid, "rolled_back": True})
    log(f"CURRENT.json now points to {rid}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--site-data", required=True, type=Path, help="site data folder (holds CURRENT.json + releases)")
    ap.add_argument("--published", type=Path, default=DEFAULT_PUBLISHED)
    ap.add_argument("--store", type=Path, default=DEFAULT_STORE)
    ap.add_argument("--keep", type=int, default=5, help="releases to retain (default 5)")
    ap.add_argument("--max-age-hours", type=float, default=36)
    ap.add_argument("--force", action="store_true", help="skip the size/row shrink gates")
    ap.add_argument("--dry-run", action="store_true", help="run the gates only; write nothing")
    ap.add_argument("--rollback", metavar="RELEASE_ID", help="point CURRENT.json at an existing release and exit")
    a = ap.parse_args(argv)
    site = a.site_data
    try:
        if a.rollback:
            rollback(site, a.rollback)
            return 0
        files = gather(a.published, a.store, a.max_age_hours)
        current = read_json(site / "CURRENT.json")
        rows, report_bytes = check_against_current(files, current, a.force)
        log(f"gates ok: {len(files)} files, {rows} rows, report {report_bytes / 1e6:.1f} MB")
        if a.dry_run:
            return 0
        rid = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        releases = site / "releases"
        tmp = releases / f".incoming-{rid}"
        releases.mkdir(parents=True, exist_ok=True)
        try:
            manifest = copy_release(files, tmp)
            pointer = {
                "release": rid, "published": dt.datetime.now().isoformat(timespec="seconds"),
                "built": dt.datetime.fromtimestamp(
                    next(s.stat().st_mtime for r, s in files if r == "report/" + REPORT)
                ).isoformat(timespec="seconds"),
                "rows": rows, "report_bytes": report_bytes, "files": len(files),
            }
            write_json_atomic(tmp / "manifest.json", {"pointer": pointer, "files": manifest})
            os.rename(tmp, releases / rid)
        except Exception:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        write_json_atomic(site / "CURRENT.json", pointer)
        log(f"published release {rid}")
        retention(releases, rid, max(a.keep, 2))
        return 0
    except Gate as exc:
        log(f"REFUSED: {exc}")
        return 2
    except Exception as exc:  # noqa: BLE001
        log(f"FAILED: {type(exc).__name__}: {exc}")
        return 3


if __name__ == "__main__":
    sys.exit(main())
