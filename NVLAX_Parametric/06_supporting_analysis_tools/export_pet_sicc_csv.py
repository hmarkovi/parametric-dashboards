"""Export the full per-unit data behind the PET SICC report to CSV (all products, all NVLAX Class TPs).

One row per unit.  Columns (see column_dictionary.csv written next to the data):
  id        VISUAL_ID, LOTFROMFS, Sort lot/wafer/x/y, Class lot/operation/program/bins
  Class     SICC system / tester at ref per token, raw GSDS SICC (+ voltage, temperature)
  calc      x S2T, PET-converted to V1 / V2 (system, tester), raw normalised to 100 C, Sort SICC sum / mean
  Sort      every matched Sort SICC rail column (per-product files only)
  FEM       UPM FEM / FULLDIE columns, plus the divided (normalised) UPM value used as X in the report
The calculations are identical to the ones in pet_sicc_template.html / build_pet_sicc_html.py.
"""
from __future__ import annotations

import argparse
import csv as _csv
import datetime as dt
import glob
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build_pet_sicc_html as B  # noqa: E402

DIV = {"UPM_2007_DPMH130P48ULVTINVD4_FULLDIE_0950_MED": 7694, "UPM_0107_DPMH156P48ULVTINVD4_FULLDIE_0950_MED": 9154}
ID_FIXED = ["VISUAL_ID", "LOTFROMFS"]
ID_RX = re.compile(r"^(SORT_(LOT|WAFER|X|Y)_U1\.U\d|(Lot|Facility|Operation|Package|Program Name|DevRevStep|"
                   r"FUNCTIONAL_BIN|DATA_BIN|INTERFACE_BIN|LOTS End WW|LOTS End Date Time)_(?!9910)(?!.*_U1\.U\d).+)$")
VOLT_NAMES = ("V1", "V2")


def safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")


def num(df, c):
    return pd.to_numeric(df[c], errors="coerce").to_numpy(dtype=float)


def pet_vec(s, comp, va, ta, vb, tb, params):
    """Vectorised PET conversion; NaN where the input is not finite or not positive."""
    s = np.asarray(s, dtype=float)
    ta = np.broadcast_to(np.asarray(ta, dtype=float), s.shape)
    ok = np.isfinite(s) & (s > 0) & np.isfinite(ta)
    out = np.full(s.shape, np.nan)
    if ok.any():
        ps = dict(params[comp], Vref=B.VT_REF[comp][0], Tref=B.VT_REF[comp][1])
        out[ok] = B.pet_convert(s[ok], va, ta[ok], vb, tb, ps)
    return out


def sources(data_dir, ax_dir):
    products = json.loads((B.FAMILY_DIR / "products.json").read_text())["products"]
    out = []
    for name, info in products.items():
        files = sorted(glob.glob(str(Path(data_dir) / "**" / f"{name}_{info['tp']}_UPS_ILAS_*.parquet"), recursive=True))
        if files:
            out.append((name, files[-1], info))
    for fp in sorted(glob.glob(str(Path(ax_dir) / "NVLAX*.csv"))) if ax_dir else []:
        tp = Path(fp).stem
        out.append((f"AX:{tp}", fp, {"tp": tp, "devrevstep": "", "ax_tp": True}))
    return out


def export_one(name, f, info, params, s2t, dic, summary):
    import pyarrow.parquet as pq
    is_csv = f.lower().endswith(".csv")
    base = name.split(":")[0]
    if is_csv:
        with open(f, encoding="utf-8-sig", errors="replace", newline="") as fh:
            allcols = next(_csv.reader(fh))
    else:
        allcols = pq.ParquetFile(f).schema.names

    ids = [c for c in ID_FIXED if c in allcols] + [c for c in allcols if c not in ID_FIXED and ID_RX.match(c)]
    at_ref = {c: B.SICC_RE.match(c) for c in allcols if B.SICC_RE.match(c)}
    raw = {c: B.RAW_RE.match(c) for c in allcols if B.RAW_RE.match(c)}
    fem = {c: B.FEM_RE.match(c) or B.UPM_RE.match(c) for c in allcols if B.FEM_RE.match(c) or B.UPM_RE.match(c)}
    sort_cols: dict[tuple, list[str]] = {}
    for c in allcols:
        if "SICC" in c and "_SORT_U1.U" in c and c.startswith("PTH_POWER_"):
            for key, rx in B.SORT_RX.items():
                if rx.match(c):
                    sort_cols.setdefault(key, []).append(c)
    want = list(dict.fromkeys(ids + list(at_ref) + list(raw) + list(fem) + [c for cs in sort_cols.values() for c in cs]))
    if is_csv:
        df = pd.read_csv(f, usecols=want, encoding="utf-8-sig", low_memory=False).drop_duplicates("VISUAL_ID")
    else:
        df = pd.read_parquet(f, columns=want)
    df = df.reset_index(drop=True)
    n = len(df)

    cols: dict[str, np.ndarray | pd.Series] = {}
    desc: dict[str, tuple] = {}

    def put(col, val, kind, dom="", tok="", text=""):
        cols[col] = val
        desc[col] = (kind, dom, tok, text)

    put("Product", np.full(n, base), "id", text="Product (NVLAX = one row set per Class TP)")
    put("ClassTP", np.full(n, info["tp"]), "id", text="Class test program")
    for c in ids:
        put(c, df[c].to_numpy(), "id", text="identifier / lot / sort location / class bin")

    # ---- domain columns
    dom_cols: dict[str, dict] = {}
    for c, m in at_ref.items():
        dom, comp = B.classify(m.group("tok"))
        if dom is None:
            continue
        key = "sys" if m.group("m") == "SYSTEM" else "tester"
        dom_cols.setdefault(dom, {"comp": comp}).setdefault(key, []).append(c)
    for c, m in raw.items():
        if m.group("f") != "Value":
            continue
        dom, comp = B.classify(m.group("tok"), B.RAW_RULES)
        if dom is None:
            continue
        dom_cols.setdefault(dom, {"comp": comp}).setdefault("raw" + m.group("v"), []).append(c)

    # ---- voltage per component (median of the raw voltage columns) and temperature per unit
    volt: dict[str, dict] = {"V1": {}, "V2": {}}
    for c, m in raw.items():
        if m.group("f") != "Voltage":
            continue
        _, comp = B.classify(m.group("tok"), B.RAW_RULES)
        if comp and comp not in volt[m.group("v")]:
            volt[m.group("v")][comp] = round(B.med(num(df, c)), 3)
    for v in VOLT_NAMES:
        for comp in B.VT_REF:
            volt[v].setdefault(comp, volt[v].get("IA", B.VOLT_DEFAULT[v]))
    temp = {}
    for v in VOLT_NAMES:
        tc = next((c for c, m in raw.items() if m.group("f") == "Temperature" and m.group("v") == v
                   and re.match(r"^(IA|AT)\d+$", m.group("tok"))), None)
        temp[v] = num(df, tc) if tc else np.full(n, 100.0)
        put(f"Temp_unit_{v}_C", temp[v], "calc", text=f"unit temperature used to normalise raw {v} (IA/AT temperature column; 100 C if absent)")

    # ---- native voltages
    def vmed(cs):
        return B.med(np.concatenate([num(df, c) for c in cs])) if cs else np.nan

    def native(key):
        d = dom_cols.get("Core", {})
        if key not in d:
            return None
        m, r1, r2 = vmed(d[key]), vmed(d.get("rawV1", [])), vmed(d.get("rawV2", []))
        if not (np.isfinite(m) and np.isfinite(r1) and np.isfinite(r2)):
            return None
        return "V1" if abs(np.log(m / r1)) < abs(np.log(m / r2)) else "V2"

    sys_native = "V1" if base in B.MOBILE else "V2"
    tester_native = native("tester")
    put("Sys_native_V", np.full(n, sys_native), "id", text="voltage at which System at ref is fused (mobile V1, desktop V2)")
    put("Tester_native_V", np.full(n, tester_native or ""), "id", text="voltage detected for Tester at ref (blank = not available)")

    # ---- Class chain per token
    for dom, d in dom_cols.items():
        comp = d["comp"]
        row_key = B.S2T_ROW.get(dom)
        k2 = s2t["vals"].get(row_key, {}).get(B.S2T_GROUP.get(base), 1.0) if row_key else 1.0
        dn = safe(dom)
        for key, label, native_v in (("sys", "SYS", sys_native), ("tester", "TESTER", tester_native)):
            for c in d.get(key, []):
                tok = at_ref[c].group("tok")
                x = num(df, c)
                put(f"Class_{dn}_{tok}_{label}_at_ref", x, "class", dom, tok, f"{label.title()} at ref (native V = {native_v})")
                s = x * (k2 if key == "tester" else 1.0)
                if key == "tester":
                    put(f"Class_{dn}_{tok}_{label}_at_ref_xS2T", s, "calc", dom, tok, f"Tester at ref x S2T multiplier {k2}")
                if native_v is None:
                    continue
                for V in VOLT_NAMES:
                    if V == native_v:
                        y = s
                    else:
                        y = pet_vec(s, comp, volt[native_v].get(comp) or B.VOLT_DEFAULT[native_v], 100.0,
                                    volt[V].get(comp) or B.VOLT_DEFAULT[V], 100.0, params)
                    put(f"Class_{dn}_{tok}_{label}_at_ref{'_xS2T' if key == 'tester' else ''}_PET_{V}", y, "calc", dom, tok,
                        f"{label.title()} at ref{' x S2T' if key == 'tester' else ''} PET-converted to {V} "
                        f"({volt[V].get(comp)} V, 100 C)" + (" (no conversion needed)" if V == native_v else ""))
        for V in VOLT_NAMES:
            for c in d.get("raw" + V, []):
                tok = raw[c].group("tok")
                x = num(df, c)
                put(f"Raw_{dn}_{tok}_{V}_SICC", x, "class", dom, tok, f"raw GSDS SICC at {V}")
                s = x * k2
                put(f"Raw_{dn}_{tok}_{V}_SICC_xS2T", s, "calc", dom, tok, f"raw SICC x S2T multiplier {k2}")
                vv = volt[V].get(comp) or B.VOLT_DEFAULT[V]
                put(f"Raw_{dn}_{tok}_{V}_SICC_norm100C_xS2T", pet_vec(s, comp, vv, temp[V], vv, 100.0, params), "calc", dom, tok,
                    f"raw SICC x S2T normalised to 100 C at {vv} V (PET)")
        summary.append({"product": name, "domain": dom, "pet_component": comp, "s2t_row": row_key,
                        "s2t_group": B.S2T_GROUP.get(base), "s2t_multiplier": k2, "sys_native_V": sys_native,
                        "tester_native_V": tester_native, "volt_V1": volt["V1"].get(comp), "volt_V2": volt["V2"].get(comp),
                        "vref": B.VT_REF[comp][0], "tref": B.VT_REF[comp][1]})
    for c, m in raw.items():
        if m.group("f") in ("Voltage", "Temperature"):
            dom, _ = B.classify(m.group("tok"), B.RAW_RULES)
            if dom:
                put(f"Raw_{safe(dom)}_{m.group('tok')}_{m.group('v')}_{m.group('f')}", num(df, c), "class", dom, m.group("tok"),
                    f"raw GSDS {m.group('f').lower()} at {m.group('v')}")

    # ---- Sort SICC: summed over the matched rails (X of the Sort to Class tab)
    sort_rails: dict[str, np.ndarray] = {}
    for (dom, lab, v), cs in sort_cols.items():
        arr = np.column_stack([num(df, c) for c in cs])
        s = arr.sum(axis=1)
        s[~np.isfinite(arr).all(axis=1)] = np.nan
        nm = f"Sort_{safe(dom)}_{safe(lab)}_{v}"
        put(nm + "_sum", s, "sort", dom, "", f"Sort SICC {lab} {v}: sum over {len(cs)} rail column(s)")
        put(nm + "_mean", s / len(cs), "sort", dom, "", f"Sort SICC {lab} {v}: mean over {len(cs)} rail column(s)")
        for c in cs:
            sort_rails[c] = df[c].to_numpy()
            desc[c] = ("sort_rail", dom, "", f"Sort SICC rail column ({lab} {v}); source column")

    # ---- FEM / UPM
    for c, m in fem.items():
        put(c, num(df, c), "fem", "", m.group("n"), "UPM FEM / FULLDIE speed column")
        d = DIV.get(m.group("n"))
        if d:
            put(f"{c}__div{d}", num(df, c) / d, "calc", "", m.group("n"), f"UPM value / {d} (X axis of the Class tabs)")

    out = pd.DataFrame(cols)
    rails = pd.DataFrame(sort_rails)
    for c, v in desc.items():
        dic.setdefault(c, {"column": c, "kind": v[0], "domain": v[1], "token": v[2], "description": v[3]})
    print(f"{name}: {n} units, {out.shape[1]} columns (+{rails.shape[1]} sort rail columns)")
    return out, rails


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=r"R:\Products\NVL\NVL-AX\Cross product comper")
    ap.add_argument("--out-dir", default=rf"R:\Products\NVL\NVL-AX\Analysis\PET_SICC_export_{dt.date.today():%Y%m%d}")
    ap.add_argument("--ax-dir", default=B.AX_TP_DIR)
    a = ap.parse_args()

    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    params = B.load_pet_params(B.PARAMS_XLSX)
    s2t = B.load_s2t(B.S2T_XLSX)
    dic: dict[str, dict] = {}
    summary: list[dict] = []
    frames = []
    for name, f, info in sources(a.data_dir, a.ax_dir):
        out, rails = export_one(name, f, info, params, s2t, dic, summary)
        fn = out_dir / f"{safe(name)}_{info['tp']}_PET_SICC.csv" if not name.startswith("AX:") else out_dir / f"{safe(name)}_PET_SICC.csv"
        pd.concat([out, rails], axis=1).to_csv(fn, index=False, encoding="utf-8-sig", float_format="%.6g")
        frames.append(out)
    allf = pd.concat(frames, ignore_index=True, sort=False)
    allf.to_csv(out_dir / "ALL_products_PET_SICC.csv", index=False, encoding="utf-8-sig", float_format="%.6g")
    pd.DataFrame(list(dic.values())).to_csv(out_dir / "column_dictionary.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(summary).to_csv(out_dir / "product_domain_settings.csv", index=False, encoding="utf-8-sig")
    print("combined:", allf.shape, "->", out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
