"""Rebuild the ILAS_* columns of the published NVL-family UPS_ILAS files from the cached raw Aqua pulls (no Aqua call).

For every product: latest <PROD>_<TP>_UPS_ILAS_<date>.parquet in PUBLISH_DIR -> drop ILAS_* -> re-parse
_work/<PROD>/ilas_raw/*.csv with ilas_py (PAS-aligned rules) -> merge -> rewrite csv/parquet/manifest in place.
The previous files are copied to _work/_prev_ilas/ first.

    python rebuild_ilas_from_raw.py [--product P,HX,...]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import shutil
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ilas_py  # noqa: E402
import run_nvl_family_pull as rp  # noqa: E402


def latest(prod: str, tp: str) -> Path | None:
    files = sorted(rp.PUBLISH_DIR.glob(f"{prod}_{tp}_UPS_ILAS_*.parquet"))
    return files[-1] if files else None


SAQ_V = re.compile(r"^ILAS_(SAQ\d*)_(F\d+)_Flow(\d+)_Freq([0-9.]+)_C(\d+)_Vmin$")


def apply_saq_mtg_override(df: pd.DataFrame) -> int:
    """SAQ: MTG_*_SCREEN tests are not in the ILAS pull; the UPSVF final-Vmin column carries them.
    PAS takes the highest Vmin, so use UPSVF when it exceeds the ILAS value by >= 0.005."""
    n = 0
    for c in [c for c in df.columns if SAQ_V.match(c)]:
        dom, corner, flow, freq, core = SAQ_V.match(c).groups()
        ucol = f"VA-IN-NA-GSDS_D_S::UPSVFPASSFLOW_U1PU2_CLASSHOT_SAQ_{float(freq):.3f}_{flow}"
        if ucol not in df.columns:
            continue
        u = pd.to_numeric(df[ucol], errors="coerce")
        i = pd.to_numeric(df[c], errors="coerce")
        m = u.notna() & (i.isna() | (u - i >= 0.0049))
        if not m.any():
            continue
        df.loc[m, c] = u[m]
        sc = c[:-4] + "Setter"
        if sc in df.columns:
            df[sc] = df[sc].astype(object)
            df.loc[m, sc] = f"MTG_SCREEN_K_ENDHUB_X_X_MIN_X_DDRIO_{corner}"
        n += int(m.sum())
    return n


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--product", help="comma separated product keys (default: all)")
    a = ap.parse_args()
    prods = json.loads((HERE / "products.json").read_text())["products"]
    keys = a.product.split(",") if a.product else list(prods)
    prev = rp.WORK_ROOT / "_prev_ilas"
    prev.mkdir(exist_ok=True)
    for k in keys:
        tp = prods[k]["tp"]
        pq = latest(k, tp)
        raws = sorted((rp.WORK_ROOT / k / "ilas_raw").glob("ilas_raw_*.csv"))
        if pq is None or not raws:
            print(f"[{k}] skipped (parquet={pq}, raw files={len(raws)})", flush=True)
            continue
        print(f"[{k}] {pq.name}: {len(raws)} raw files", flush=True)
        ups = pd.read_parquet(pq)
        ups = ups[[c for c in ups.columns if not c.startswith("ILAS_")]]
        recs = []
        for f in raws:
            raw = pd.read_csv(f, dtype=str, keep_default_na=False, low_memory=False)
            r, _ = ilas_py.parse_stacked(raw)
            recs.append(r)
        rec = pd.concat(recs, ignore_index=True)
        summ = ilas_py.build_summary(rec)
        ups_obj = ups.astype(object)
        for c in ups_obj.columns:
            ups_obj[c] = ups_obj[c].where(ups_obj[c].notna(), "")
        merged, ncols = rp.merge_ilas(ups_obj, summ)
        final = rp.to_typed(merged)
        print(f"[{k}] SAQ MTG overrides: {apply_saq_mtg_override(final)}", flush=True)
        base = pq.with_suffix("")
        for ext in (".csv", ".parquet", ".manifest.json"):
            src = Path(str(base) + ext)
            if src.exists():
                shutil.copy2(src, prev / src.name)
        final.to_csv(Path(str(base) + ".csv"), index=False)
        final.to_parquet(Path(str(base) + ".parquet"), engine="pyarrow", compression="zstd", index=False)
        mf = Path(str(base) + ".manifest.json")
        man = json.loads(mf.read_text()) if mf.exists() else {}
        man.update({"columns": int(final.shape[1]), "ilas_status": "OK", "ilas_columns": ncols,
                    "ilas_units_with_data": int(final.filter(like="ILAS_").notna().any(axis=1).sum()),
                    "families": rp.family_counts(list(final.columns)),
                    "ilas_rebuilt": dt.datetime.now().isoformat(timespec="seconds"),
                    "ilas_rules": "PAS-aligned: cfg corner (FMIN folded), VMAX excluded, ties -> earliest executed, no-cfg instances kept"})
        mf.write_text(json.dumps(man, indent=2))
        print(f"[{k}] wrote {final.shape[0]} units x {final.shape[1]} cols ({ncols} ILAS cols)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
