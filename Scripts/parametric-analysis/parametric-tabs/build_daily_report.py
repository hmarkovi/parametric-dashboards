"""Daily NVLAX parametric report: rebuild the aggregate HTML from every available data source, without double counting.

Data base (both are read on every run):
    <root>\\By-Class-TP-final\\*.csv      the per-Class-TP files organised by the weekly cleanup (oldest rank)
    <root>\\Vmin_YYYYMMDD.csv            the daily pulls not yet organised (newer; ascending date, the latest file ranks highest)
    <cross-dir>\\<PRODUCT>_<TP>_UPS_ILAS_<date>.parquet  newest file of each cross product (NVLHX, NVLP, NVLS); other products never collide
                                         with NVLAX keys and are unticked by default in the report (lowest rank)

Rows are keyed by VISUAL_ID + LOTFROMFS (the key of the weekly merge engine and of the Parquet store).  A key present in several
sources collapses to ONE row: the newest source wins cell by cell, empty cells are filled from older rows (store.upsert).
The merged table is verified (unique keys, no source key lost), written to <out-dir>\\Vmin_ByClassTP_ALL_<YYYYMMDD>.csv, the HTML is
built from it with build_parametric_tabs.py, and only after a successful build the older Vmin_ByClassTP_ALL_* artifacts are removed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gc
import json
import os
import re
import shutil
import subprocess
import sys
import time
import warnings
from pathlib import Path

import pandas as pd

warnings.simplefilter("ignore", pd.errors.PerformanceWarning)

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build_parametric_tabs as builder  # noqa: E402
import weekly_parquet_store as store  # noqa: E402

DEFAULT_ROOT = Path(r"R:\Products\NVL\NVL-AX\Weekly data pull")
DAILY_RX = re.compile(r"Vmin_\d{8}\.csv")
ALL_PREFIX = "Vmin_ByClassTP_ALL_"
DEFAULT_CROSS_DIR = Path(r"R:\Products\NVL\NVL-AX\Cross product comper")
CROSS_PRODUCTS = ("H", "HX", "P", "S8C", "S16C", "S28C", "S28C_bLLC", "S52C_bLLC", "U")  # NVLH, NVLHX, NVLP, NVLS and NVLU (exact prefix match)
CROSS_RX = re.compile(r"^(?P<prod>.+?)_NVL[A-Z0-9]+_UPS_ILAS_(?P<date>\d{8})\.parquet$")
FAMILY_REGISTRY = HERE.parents[1] / "data-pulling" / "nvl_family" / "products.json"
PUBLISH_DEFAULT = Path(r"R:\Products\NVL\NVL-AX\Parametric tools automation\Published")
LATEST_NAME = "NVLAX_Parametric_Tracking_LATEST.html"
PPT_SUBDIR = "PPT-enabled"  # restricted folder: its ACL is limited to the PPT distribution list (set once by an administrator)
PPT_NAME = "NVLAX_Parametric_Tracking_LATEST_PPT.html"
PPT_SERVICE_FILES = ("start_ppt_export_service.ps1", "ppt_export_service.py", "ppt_builder.py", "tracking_slides.py")
SHARED_MARK = "/*__SHARED__*/null"
BUILD_MARK = "/*__BUILD__*/null"
PPT_BLOCK_RX = re.compile(r"/\*__PPT_BEGIN__\*/.*?/\*__PPT_END__\*/|<!--__PPT_BEGIN__-->.*?<!--__PPT_END__-->", re.S)
PPT_MARK_RX = re.compile(r"/\*__PPT_(?:BEGIN|END)__\*/|<!--__PPT_(?:BEGIN|END)__-->")
PPT_LEFTOVERS = ("ppt-btn", "ppt-msg", "exportPpt", "127.0.0.1:8765", "__PPT_")


def general_variant(text: str) -> str:
    """The report for everybody: the Export-to-PPT button, its styles and its code are removed (the feature does not exist in the file)."""
    out = PPT_BLOCK_RX.sub("", text)
    left = [s for s in PPT_LEFTOVERS if s in out]
    if left:
        raise SystemExit(f"Publish aborted: the general report still contains PPT code ({', '.join(left)}).")
    return out


def ppt_variant(text: str) -> str:
    """The report for the PPT group: the feature is kept and the button is always visible. Access is controlled by the folder ACL and, at export
    time, by the local service (it refuses non-members); a missing service is reported when the button is pressed."""
    out = PPT_MARK_RX.sub("", text)
    btn = '<button id="ppt-btn" class="off"'
    if out.count(btn) != 1:
        raise SystemExit("Publish aborted: the PPT button markup was not found exactly once in the template.")
    return out.replace(btn, '<button id="ppt-btn"')


def _replace_atomic(tmp: Path, target: Path) -> None:
    for attempt in range(5):
        try:
            os.replace(tmp, target)
            return
        except PermissionError:
            if attempt == 4:
                tmp.unlink(missing_ok=True)
                raise SystemExit(f"Publish failed: {target} is locked; the previous published report is kept.")
            time.sleep(3)


def _js(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def load_register(pub: Path) -> dict:
    """Shared register written by the owner (tracking_register.json); falls back to the last good copy, then to the seeded register."""
    cur, good = pub / "tracking_register.json", pub / "tracking_register.lastgood.json"
    for p in (cur, good):
        if not p.exists():
            continue
        try:
            o = json.loads(p.read_text(encoding="utf-8-sig"))
            rows = o.get("rows") if isinstance(o, dict) else o
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                raise ValueError("'rows' is not a list of objects")
            sev, order = (o.get("flagSev"), o.get("flagOrder")) if isinstance(o, dict) else (None, None)
            out = {"v": 2, "savedAt": o.get("savedAt") if isinstance(o, dict) else None, "rows": rows,
                   "flagSev": sev if isinstance(sev, dict) else {}, "flagOrder": order if isinstance(order, list) else []}
            if p is cur:
                shutil.copyfile(cur, good)
            else:
                print(f"WARNING: {cur.name} is missing or invalid; using the last good register.")
            print(f"register: {len(rows)} row(s) from {p.name}")
            return out
        except Exception as exc:  # noqa: BLE001 - any bad owner file must not stop the publish
            print(f"WARNING: cannot use {p}: {exc}")
    print("register: none found, publishing the seeded register")
    return {"v": 2, "savedAt": None, "rows": None, "flagSev": {}, "flagOrder": []}


def report_payload(text: str) -> dict:
    marker = "const D0 = "
    if text.count(marker) != 1:
        raise ValueError("Report does not contain exactly one data payload")
    payload, _ = json.JSONDecoder().raw_decode(text[text.index(marker) + len(marker):])
    if not isinstance(payload, dict):
        raise ValueError("Report data payload is not an object")
    return payload


def validate_published_coverage(previous: Path, candidate_text: str) -> None:
    """Block a release that drops a previously published program or analysis series."""
    if not previous.is_file():
        print("No previously published report exists; historical report coverage gate skipped.")
        return
    try:
        old = report_payload(previous.read_text(encoding="utf-8"))
        new = report_payload(candidate_text)
        checks = {
            "programs": ({p["name"] for p in old["programs"]}, {p["name"] for p in new["programs"]}),
            "Vmin domains": (set(old["vmin"]), set(new["vmin"])),
            "DTS domains": (set(old["dts"]), set(new["dts"])),
            "SICC series": (set(old["sicc"]["series"]), set(new["sicc"]["series"])),
        }
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SystemExit(f"Publish aborted: could not validate previous report coverage: {exc}") from exc
    missing = {name: sorted(prior - current) for name, (prior, current) in checks.items() if prior - current}
    if missing:
        raise SystemExit(f"Publish aborted: previously published report coverage is missing: {missing}")
    print("Published report coverage verified: prior programs, Vmin, DTS and SICC series retained.")


def publish(html: Path, csv_name: str, pub: Path, archive_keep: int, ppt_dir: Path | None = None) -> None:
    """Embed the shared register and the publish stamp, then replace LATEST atomically.

    Two files are written: LATEST (everybody; no Export-to-PPT feature at all) and, in ppt_dir (default <pub>\\PPT-enabled), the
    PPT-enabled copy for the members of the PPT distribution list (folder ACL + local-service membership check)."""
    text = html.read_text(encoding="utf-8")
    if text.count(SHARED_MARK) != 1 or text.count(BUILD_MARK) != 1:
        raise SystemExit(f"Publish aborted: {html.name} lacks the publish markers (rebuild it with the current template).")
    if not PPT_BLOCK_RX.search(text):
        raise SystemExit(f"Publish aborted: {html.name} lacks the PPT markers (rebuild it with the current template).")
    validate_published_coverage(pub / LATEST_NAME, text)
    now = dt.datetime.now().astimezone()
    stamp = {"published": now.isoformat(timespec="minutes"), "csv": csv_name}
    text = text.replace(SHARED_MARK, _js(load_register(pub))).replace(BUILD_MARK, _js(stamp))
    general, with_ppt = general_variant(text), ppt_variant(text)
    pub.mkdir(parents=True, exist_ok=True)
    tmp = pub / (LATEST_NAME + ".tmp")
    tmp.write_text(general, encoding="utf-8")
    target = pub / LATEST_NAME
    _replace_atomic(tmp, target)
    print(f"published: {target} ({target.stat().st_size / 1e6:.1f} MB)")
    ppt_dir = ppt_dir or pub / PPT_SUBDIR
    ppt_dir.mkdir(parents=True, exist_ok=True)
    ptmp = ppt_dir / (PPT_NAME + ".tmp")
    ptmp.write_text(with_ppt, encoding="utf-8")
    _replace_atomic(ptmp, ppt_dir / PPT_NAME)
    print(f"published (PPT-enabled, restrict this folder's ACL): {ppt_dir / PPT_NAME}")
    for name in PPT_SERVICE_FILES:  # the local export service, next to the report, so that members can start it from the share
        src = Path(__file__).resolve().parent / name
        if src.is_file():
            shutil.copyfile(src, ppt_dir / name)
        else:
            print(f"WARNING: {name} not found next to build_daily_report.py; not copied to the PPT-enabled folder.")
    if archive_keep > 0:
        arch = pub / "archive"
        arch.mkdir(exist_ok=True)
        shutil.copyfile(target, arch / f"NVLAX_Parametric_Tracking_{now:%Y%m%d}.html")
        old = sorted(arch.glob("NVLAX_Parametric_Tracking_*.html"))
        for p in old[:-archive_keep]:
            p.unlink()


def collect_cross_sources(cross_dir: Path) -> list[Path]:
    """Latest validated snapshot per family/TP already stored in the cross-product folder (all TP generations)."""
    if not cross_dir.is_dir():
        raise SystemExit(f"Cross-product folder not found: {cross_dir}")
    best: dict[tuple[str, str], tuple[str, Path]] = {}
    for p in cross_dir.glob("*_UPS_ILAS_*.parquet"):
        m = CROSS_RX.match(p.name)
        if not m or m.group("prod") not in CROSS_PRODUCTS or not p.with_suffix(".manifest.json").exists():
            continue
        prod = m.group("prod")
        try:
            meta = json.loads(p.with_suffix(".manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        tp = meta.get("tp")
        if (not isinstance(tp, str) or not p.name.startswith(f"{prod}_{tp}_UPS_ILAS_") or
                meta.get("product") != prod or meta.get("ilas_status") not in ("OK", "OK_MEMORY_SAFE") or p.stat().st_size == 0):
            continue
        key = (prod, tp)
        if key not in best or m.group("date") > best[key][0]:
            best[key] = (m.group("date"), p)
    missing = [prod for prod in CROSS_PRODUCTS if not any(key[0] == prod for key in best)]
    if missing:
        raise SystemExit("No validated snapshot in the cross-product folder for: " + ", ".join(missing))
    # Older snapshots are processed first; the established Visual ID + lot upsert keeps
    # latest non-empty measurements when the same unit occurs in multiple generations.
    return [entry[1] for key, entry in sorted(best.items(), key=lambda item: (item[1][0], item[0]))]


def collect_sources(root: Path, csv_dir: Path, cross_dir: Path | None = None) -> list[Path]:
    """Oldest rank first: cross-products, per-TP files, then all available daily pulls."""
    cross = collect_cross_sources(cross_dir) if cross_dir else []
    per_tp = sorted(csv_dir.glob("*.csv"), key=lambda p: (p.stat().st_mtime, p.name))
    daily = sorted((p for p in root.glob("Vmin_*.csv") if DAILY_RX.fullmatch(p.name)), key=lambda p: p.name)
    return cross + per_tp + daily


def resolve_report_template() -> Path:
    """Use the active template when complete; otherwise fall back to the packaged last-good template."""
    try:
        builder.load_report_template(builder.TEMPLATE_PATH)
        return builder.TEMPLATE_PATH
    except SystemExit as primary_error:
        fallback = HERE.parents[2] / "NVLAX_Parametric" / "04_report_build_and_publish" / "report_template.html"
        if not fallback.is_file():
            raise SystemExit(f"Report template is incomplete and no packaged fallback exists: {fallback}") from primary_error
        builder.load_report_template(fallback)
        print(f"WARNING: active report template is incomplete; using last-good packaged template {fallback}: {primary_error}")
        return fallback


def read_source(path: Path) -> tuple[pd.DataFrame | None, str]:
    """Report columns of one CSV, normalised like the Parquet ingest.  (None, reason) when the file cannot be used."""
    df, _d, why = store.read_source_frame(path)
    return df, why


def merge_sources(sources: list[Path]) -> tuple[pd.DataFrame, list[dict]]:
    merged: pd.DataFrame | None = None
    seen: set[str] = set()
    log: list[dict] = []
    for path in sources:
        df, why = read_source(path)
        if df is None:
            print(f"SKIP {path.name}: {why}")
            log.append({"source": path.name, "rows": 0, "new_keys": 0, "skipped": why})
            continue
        keys = store.make_key(df)
        dup_inside = int(keys.duplicated().sum())
        new_keys = int(keys[~keys.isin(seen)].nunique())
        already = int(keys.nunique()) - new_keys
        seen.update(keys)
        merged = store.upsert(merged, df)
        log.append({"source": path.name, "rows": len(df), "new_keys": new_keys, "skipped": ""})
        print(f"{path.name}: rows={len(df)} new keys={new_keys} already present={already}"
              f"{f' duplicate rows inside file={dup_inside}' if dup_inside else ''}")
    if merged is None or merged.empty:
        raise SystemExit("No usable rows in any source.")
    expected = seen
    final_keys = store.make_key(merged)
    if final_keys.duplicated().any():
        raise SystemExit("Verification failed: duplicate VISUAL_ID+LOTFROMFS keys remain after the merge.")
    if set(final_keys) != expected:
        raise SystemExit("Verification failed: merged table keys differ from the union of the source keys.")
    return merged, log


def write_csv_atomic(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    df.to_csv(tmp, index=False)
    os.replace(tmp, path)


def remove_older_artifacts(out_dir: Path, keep_stem: str, keep_previous: int) -> None:
    stems = sorted({re.match(rf"({re.escape(ALL_PREFIX)}\d{{8}})", p.name).group(1)
                    for p in out_dir.iterdir() if re.match(rf"{re.escape(ALL_PREFIX)}\d{{8}}", p.name)})
    older = [s for s in stems if s < keep_stem]
    drop = older[:-keep_previous] if keep_previous > 0 else older
    for stem in drop:
        for p in (out_dir / f"{stem}.csv", out_dir / f"{stem}_parametric_tabs"):
            if p.is_dir():
                shutil.rmtree(p)
            elif p.exists():
                p.unlink()
        print(f"removed older artifacts: {stem}")


def refresh_sort_cdyn(publish_dir: Path) -> None:
    """Incremental Sort CDYN store update and report build. Never fails the main publication: a problem here
    leaves the previous SORT_CDYN_LATEST.html in place and is only reported."""
    d = HERE.parent / "sort-cdyn"
    out = publish_dir / "SORT_CDYN_LATEST.html"
    tmp = out.with_name(out.name + ".building")
    try:
        steps = [([sys.executable, str(d / "sort_cdyn_store.py"), "ingest-class-store"], "Sort CDYN store update"),
                 ([sys.executable, str(d / "sort_cdyn_store.py"), "verify"], "Sort CDYN store verify"),
                 ([sys.executable, str(d / "build_sort_cdyn_html.py"), "--out", str(tmp)], "Sort CDYN report build")]
        for cmd, label in steps:
            rc = subprocess.call(cmd, stdout=subprocess.DEVNULL if "ingest" in cmd[-1] else None)
            if rc:
                print(f"WARNING: {label} failed (exit {rc}); previous Sort CDYN report is kept.", file=sys.stderr)
                return
        os.replace(tmp, out)
        print(f"Sort CDYN report built: {out}")
    except OSError as exc:
        print(f"WARNING: Sort CDYN refresh failed: {exc}", file=sys.stderr)
    finally:
        tmp.unlink(missing_ok=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=str(DEFAULT_ROOT), help="Weekly data pull folder (holds the daily Vmin_YYYYMMDD.csv).")
    ap.add_argument("--csv-dir", default="", help="Per-TP CSV folder. Default: <root>\\By-Class-TP-final.")
    ap.add_argument("--out-dir", default="", help="Default: <root>\\By-Class-TP-final_ALL.")
    ap.add_argument("--cross-dir", default=str(DEFAULT_CROSS_DIR), help="Cross-product folder (NVLHX / NVLS Parquet files).")
    ap.add_argument("--no-cross", action="store_true", help="Do not add the cross-product (NVLHX / NVLS) programs.")
    ap.add_argument("--max-units", type=int, default=None, help="Passed to build_parametric_tabs.py.")
    ap.add_argument("--keep-previous", type=int, default=0, help="Older Vmin_ByClassTP_ALL_* generations to keep (default 0: only the latest).")
    ap.add_argument("--refresh-tp", action="store_true", help="Refresh TP_characterization.csv first (the daily 06:30 task normally does this).")
    ap.add_argument("--no-build", action="store_true", help="Only merge and write the CSV.")
    ap.add_argument("--publish-dir", default=str(PUBLISH_DEFAULT), help="Folder for the shared report (access = the folder ACL).")
    ap.add_argument("--ppt-dir", default="", help=f"Folder of the PPT-enabled report. Default: <publish-dir>\\{PPT_SUBDIR} (restrict its ACL to the PPT distribution list).")
    ap.add_argument("--no-publish", action="store_true", help="Do not publish after the build.")
    ap.add_argument("--publish-only", action="store_true", help="Do not merge or build: re-publish the latest built report (re-embeds tracking_register.json).")
    ap.add_argument("--archive-keep", type=int, default=7, help="Dated copies kept in <publish-dir>\\archive (0 = none).")
    ap.add_argument("--from-store", action="store_true", help="Default; kept for old command lines.")
    ap.add_argument("--from-csv", action="store_true",
                    help="Legacy flow: merge every source into one wide CSV (about 10 GB of memory) instead of the per-unit store.")
    ap.add_argument("--store", default="", help="Per-unit store folder. Default: <root>\\Parquet_store_full.")
    args = ap.parse_args()
    args.from_store = not args.from_csv

    root = Path(args.root)
    csv_dir = Path(args.csv_dir) if args.csv_dir else root / "By-Class-TP-final"
    out_dir = Path(args.out_dir) if args.out_dir else root / "By-Class-TP-final_ALL"
    if args.publish_only:
        built = sorted(out_dir.glob(f"{ALL_PREFIX}*_parametric_tabs/*_parametric_tabs.html"), key=lambda p: p.name)
        if not built:
            raise SystemExit(f"No built report found in {out_dir}.")
        publish(built[-1], built[-1].name.replace("_parametric_tabs.html", ".csv"), Path(args.publish_dir), args.archive_keep,
                Path(args.ppt_dir) if args.ppt_dir else None)
        return 0
    if args.from_store:
        import unit_store
        store_dir = Path(args.store) if args.store else root / "Parquet_store_full"
        unit_store.ingest_all(root, store_dir, csv_dir, None if args.no_cross else Path(args.cross_dir))
        if unit_store.cmd_verify(argparse.Namespace(store=str(store_dir))):
            raise SystemExit("Store verification failed: a unit is present more than once; the report was not built.")
        stem = f"{ALL_PREFIX}{dt.date.today():%Y%m%d}"
        csv_path = out_dir / f"{stem}.csv"  # name only: the store build writes no merged CSV
        if args.no_build:
            return 0
    else:
        sources = collect_sources(root, csv_dir, None if args.no_cross else Path(args.cross_dir))
        if not sources:
            raise SystemExit(f"No CSV found in {csv_dir} or {root}.")
        print(f"{len(sources)} source file(s): {sum(1 for p in sources if p.suffix == '.parquet')} cross-product + "
              f"{sum(1 for p in sources if p.parent == csv_dir)} per-TP + {sum(1 for p in sources if p.parent == root)} daily")

        merged, log = merge_sources(sources)
        stem = f"{ALL_PREFIX}{dt.date.today():%Y%m%d}"
        csv_path = out_dir / f"{stem}.csv"
        write_csv_atomic(merged, csv_path)
        print(f"merged: {len(merged)} unique VISUAL_ID+LOTFROMFS rows, {merged.shape[1]} columns -> {csv_path}")
        del merged, log  # the builder re-reads the CSV in its own process; holding the merged table here exhausts memory
        gc.collect()
        if args.no_build:
            return 0

    if args.refresh_tp:
        store.refresh_tp_characterization()
    template = resolve_report_template()
    if args.from_store:
        cmd = [sys.executable, str(HERE / "build_parametric_tabs.py"), "--input-parquet", str(store_dir), "--label", stem,
               "--output-dir", str(out_dir / f"{stem}_parametric_tabs"),
               "--template", str(template), "--tp-characterization", str(root / "TP_characterization.csv")]
    else:
        cmd = [sys.executable, str(HERE / "build_parametric_tabs.py"), "--input-csv", str(csv_path),
               "--template", str(template), "--tp-characterization", str(root / "TP_characterization.csv")]
    if args.max_units is not None:
        cmd += ["--max-units", str(args.max_units)]
    unit_counts = root / "Unit_counts_by_lot.csv"
    if unit_counts.exists():
        cmd += ["--unit-counts", str(unit_counts)]
    else:
        print(f"note: {unit_counts} not found; Bin 14 / all-units overview columns will be empty.")
    rc = subprocess.call(cmd)
    html = out_dir / f"{stem}_parametric_tabs" / f"{stem}_parametric_tabs.html"
    if rc or not html.exists():
        print(f"ERROR: report build failed (exit {rc}); the previous report is kept.", file=sys.stderr)
        return rc or 1
    print(f"report: {html}")
    remove_older_artifacts(out_dir, stem, args.keep_previous)
    if not args.no_publish:
        try:
            pet_script = HERE.parent / "pet-sicc" / "build_pet_sicc_html.py"
            pet_path = Path(args.publish_dir) / "PET_SICC_LATEST.html"
            pet_tmp = pet_path.with_name(pet_path.name + ".building")
            pet_rc = subprocess.call([sys.executable, str(pet_script), "--out", str(pet_tmp)])
            if pet_rc or not pet_tmp.is_file():
                pet_tmp.unlink(missing_ok=True)
                print(f"ERROR: PET SICC report build failed (exit {pet_rc}); previous website artifacts are kept.", file=sys.stderr)
                return pet_rc or 4
            publish(html, csv_path.name, Path(args.publish_dir), args.archive_keep, Path(args.ppt_dir) if args.ppt_dir else None)
            os.replace(pet_tmp, pet_path)
            print(f"PET SICC report built: {pet_path}")
            refresh_sort_cdyn(Path(args.publish_dir))
        except (SystemExit, OSError) as exc:
            pet_tmp.unlink(missing_ok=True)
            print(f"ERROR: publish failed: {exc}", file=sys.stderr)
            return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# IMPLEMENTATION-TAG: DAILY-STORE-FLOW; STATUS: DONE-UNVALIDATED; SNAPSHOT: store-flow-20261223
