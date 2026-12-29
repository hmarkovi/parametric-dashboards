"""Which release of the data the site serves.

DATA_ROOT unset  -> "live" mode: read the R: Parquet store and Published folder directly (workstation testing).
DATA_ROOT set    -> server mode: <DATA_ROOT>\\CURRENT.json names one immutable release folder written by
                    tools/publish_to_site.py:  <DATA_ROOT>\\releases\\<id>\\{report,parquet}\\...
The pointer is flipped only after a release is fully copied and verified, so a request never sees a
half-published release, and rollback is a one-line pointer change.
"""
import json
import re
import threading
import time
from pathlib import Path

from django.conf import settings

REPORT = "NVLAX_Parametric_Tracking_LATEST.html"
PPT = "NVLAX_Parametric_Tracking_LATEST_PPT.html"
PET = "PET_SICC_LATEST.html"
SORT = "SORT_CDYN_LATEST.html"
ID_RE = re.compile(r"^\d{8}_\d{6}$")
POINTER_TTL = 15

_lock = threading.Lock()
_cache = {}


def clear_cache():
    with _lock:
        _cache.clear()


def _live():
    cfg = settings.NVLAX
    pub = Path(cfg["PUBLISHED_DIR"])
    return {
        "id": "live", "parquet": Path(cfg["PARQUET_ROOT"]) / "parquet",
        "report_file": pub / cfg.get("LATEST_NAME", REPORT), "ppt_file": pub / "PPT-enabled" / PPT,
        "pet_file": pub / PET, "sort_file": pub / SORT,
        "published": None, "built": None, "rows": None, "error": None,
    }


def _read_pointer(root):
    base = {"id": "none", "parquet": root / "_no_release_", "report_file": root / "_none_",
            "ppt_file": root / "_none_", "pet_file": root / "_none_", "sort_file": root / "_none_",
            "published": None, "built": None, "rows": None}
    try:
        j = json.loads((root / "CURRENT.json").read_text(encoding="utf-8-sig"))
        rid = str(j["release"])
        if not ID_RE.match(rid):
            raise ValueError("bad release id")
    except Exception as exc:  # noqa: BLE001 - a bad pointer must not crash the site
        return {**base, "error": f"{type(exc).__name__}: {exc}"}
    rel = root / "releases" / rid
    return {
        "id": rid, "parquet": rel / "parquet", "report_file": rel / "report" / REPORT,
        "ppt_file": rel / "report" / PPT, "pet_file": rel / "report" / PET,
        "sort_file": rel / "report" / SORT, "published": j.get("published"),
        "built": j.get("built"), "rows": j.get("rows"), "error": None,
    }


def current():
    root = settings.NVLAX.get("DATA_ROOT") or ""
    if not root:
        return _live()
    now = time.monotonic()
    with _lock:
        hit = _cache.get(root)
        if hit and now - hit[0] < POINTER_TTL:
            return hit[1]
    val = _read_pointer(Path(root))
    with _lock:
        _cache[root] = (now, val)
    return val
