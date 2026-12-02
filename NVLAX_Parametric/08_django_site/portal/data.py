"""Read-only access to the TP-partitioned Parquet store (<root>/parquet/TP=<tp>/data.parquet).

Everything returned is bounded: page sizes, scatter points and column counts are capped, TP
names are validated against the partitions that really exist, and column names against the
partition schema, so no request value reaches the file system or a filter unchecked.
"""
import threading
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
from django.conf import settings

from . import release

LOT_COL = "LOTFROMFS"
VID_COL = "VISUAL_ID"

_ttl_cache = {}
_ttl_lock = threading.Lock()


def _cached(key, ttl, fn):
    now = time.monotonic()
    with _ttl_lock:
        hit = _ttl_cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _ttl_lock:
        _ttl_cache[key] = (now, val)
    return val


def clear_cache():
    with _ttl_lock:
        _ttl_cache.clear()
    release.clear_cache()


def _parquet_dir():
    return release.current()["parquet"]


def list_tps():
    def load():
        d = _parquet_dir()
        if not d.is_dir():
            return []
        return sorted(
            p.name[3:] for p in d.glob("TP=*") if (p / "data.parquet").is_file()
        )

    return _cached(("tps", release.current()["id"]), 60, load)


def _file(tp):
    if tp not in list_tps():
        raise KeyError(tp)
    return _parquet_dir() / f"TP={tp}" / "data.parquet"


def columns(tp):
    f = _file(tp)
    return _cached(
        ("cols", release.current()["id"], tp), 300, lambda: list(pq.ParquetFile(f).schema_arrow.names)
    )


def tp_overview():
    out = []
    for tp in list_tps():
        f = _file(tp)
        md = pq.ParquetFile(f).metadata
        out.append({"tp": tp, "rows": md.num_rows, "columns": md.num_columns})
    return out


def _read(tp, cols, filters=None):
    return pq.read_table(_file(tp), columns=cols, filters=filters)


def _filters(tp, lot=None, visual_id=None):
    cols = columns(tp)
    flt = []
    if lot:
        if LOT_COL not in cols:
            raise ValueError(f"no {LOT_COL} column")
        flt.append((LOT_COL, "=", lot))
    if visual_id:
        if VID_COL not in cols:
            raise ValueError(f"no {VID_COL} column")
        flt.append((VID_COL, "=", visual_id))
    return flt or None


def _clean(df):
    return df.astype(object).where(df.notna(), None)


def units(tp, cols=None, lot=None, visual_id=None, page=1, page_size=100):
    lim = settings.NVLAX["LIMITS"]
    schema = columns(tp)
    cols = [c for c in (cols or []) if c in schema][: lim["UNIT_COLUMNS_MAX"]]
    wanted = [c for c in (VID_COL, LOT_COL) if c in schema]
    wanted += [c for c in cols if c not in wanted]
    page_size = max(1, min(int(page_size), lim["PAGE_SIZE_MAX"]))
    page = max(1, int(page))
    table = _read(tp, wanted, _filters(tp, lot, visual_id))
    total = table.num_rows
    chunk = table.slice((page - 1) * page_size, page_size).to_pandas()
    return {
        "tp": tp, "total": total, "page": page, "page_size": page_size,
        "columns": wanted, "rows": _clean(chunk).to_dict("records"),
    }


def _numeric_series(tp, metric, lot=None):
    if metric not in columns(tp):
        raise ValueError("unknown metric")
    cols = [metric] + ([LOT_COL] if LOT_COL in columns(tp) else [])
    df = _read(tp, cols, _filters(tp, lot)).to_pandas()
    df[metric] = pd.to_numeric(df[metric], errors="coerce")
    return df.dropna(subset=[metric]), metric


def summary(tp, metric, lot=None, bins=30):
    df, metric = _numeric_series(tp, metric, lot)
    if df.empty:
        return {"tp": tp, "metric": metric, "count": 0}
    s = df[metric]
    counts, edges = np.histogram(s.to_numpy(), bins=bins)
    out = {
        "tp": tp, "metric": metric, "count": int(s.size),
        "mean": float(s.mean()), "median": float(s.median()),
        "std": float(s.std()) if s.size > 1 else 0.0,
        "min": float(s.min()), "max": float(s.max()),
        "p05": float(s.quantile(0.05)), "p95": float(s.quantile(0.95)),
        "hist": {"counts": counts.tolist(), "edges": [float(e) for e in edges]},
    }
    if LOT_COL in df:
        g = df.groupby(LOT_COL)[metric].agg(["count", "median"]).sort_values("count", ascending=False)
        out["lots"] = [
            {"lot": str(k), "n": int(r["count"]), "median": float(r["median"])}
            for k, r in g.head(200).iterrows()
        ]
        out["lot_count"] = int(g.shape[0])
    return out


def scatter(tp, metric, max_points=None):
    """Fair-share sample across lots, capped at SCATTER_MAX_POINTS."""
    lim = settings.NVLAX["LIMITS"]["SCATTER_MAX_POINTS"]
    max_points = min(int(max_points or lim), lim)
    if metric not in columns(tp):
        raise ValueError("unknown metric")
    schema = columns(tp)
    cols = [c for c in (VID_COL, LOT_COL, metric) if c in schema]
    df = _read(tp, cols).to_pandas()
    df[metric] = pd.to_numeric(df[metric], errors="coerce")
    df = df.dropna(subset=[metric])
    total = len(df)
    if total > max_points and LOT_COL in df:
        per_lot = max(1, max_points // max(1, df[LOT_COL].nunique()))
        df = (
            df.groupby(LOT_COL, group_keys=False)
            .apply(lambda g: g.sample(min(len(g), per_lot), random_state=0))
            .head(max_points)
        )
    elif total > max_points:
        df = df.sample(max_points, random_state=0)
    return {
        "tp": tp, "metric": metric, "total": total, "returned": len(df),
        "points": _clean(df).to_dict("records"),
    }
