"""NVL family SICC-vs-FEM cross-product HTML (self-contained Plotly).

Reads the per-product UPS+ILAS parquet files produced by
Scripts/data-pulling/nvl_family/run_nvl_family_pull.py and builds, for every product, per-domain
scatter data of Class SICC versus a UPM FEM column, for two voltage targets (V1 = 0.70 V, V2 = 0.95 V).

SICC measures
  sys     VA-NA-<tok>-SICC_SYSTEM_AT_REF_CLASSHOT  (fused at V1 for mobile products, V2 for desktop products)
  tester  VA-NA-<tok>-SICC_TESTER_AT_REF_CLASSHOT  (native voltage detected from the data)
  raw     VA-IN-NA-GSDS_D_S::PP_SICC_U1PU*_CLASSHOT_<tok>-V{1,2}_Value (+ _Temperature / _Voltage)
A product whose native voltage differs from the graph voltage is converted in the browser with the PET
model:  S' = S_ref * exp(PETV*dv + PETT*dt + PETVT*dt*dv),  PETV = SV + SRV*ln(S_ref),  PETT = ST + SRT*ln(S_ref),
dv = V - Vref, dt = T - Tref  (S_ref solved from the native value, then evaluated at the target V/T).
Parameters: 2026_43_NVLAX_PET_parameters.xlsx (shared by all products by default).
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
FAMILY_DIR = HERE.parents[1] / "data-pulling" / "nvl_family"

PARAMS_XLSX = r"R:\Products\NVL\NVL-AX\Weekly data pull\2026_43_NVLAX_PET_parameters.xlsx"
S2T_XLSX = r"R:\Products\NVL\NVL-AX\Parametric tools automation\WW46 S2T multipliers.xlsx"
AX_TP_DIR = r"R:\Products\NVL\NVL-AX\Weekly data pull\By-Class-TP-final"
AX_DAILY_DIR = r"R:\Products\NVL\NVL-AX\Weekly data pull"  # daily Vmin_YYYYMMDD.csv of the 5AM NVLAX automation (not yet organised per TP)
# product -> S2T column group (AM has no column of its own: AX assumed); plotted domain -> S2T row
S2T_GROUP = {"AX": "AX", "AM": "AX", "P": "P", "H": "H", "HX": "HX", "U": "U",
             "S8C": "S", "S16C": "S", "S28C": "S", "S28C_bLLC": "S", "S52C_bLLC": "S"}
S2T_ROW = {"Core": "IA", "Atom": "AT", "Ring": "CCF", "GT": "GT", "SAAT": "LPATOM", "NPU": "NPU", "LP Atom": "LPATOM",
           "DE": "DE", "Media": "MEDIA", "IPU": "IPU", "SA Rest": "SAREST"}
DIE_MAP_CSV = r"C:\temp\nvl_family_discovery\die_code_map.csv"
SICC_RE = re.compile(r"^VA-NA-(?P<tok>[A-Z0-9]+)-SICC_(?P<m>SYSTEM|TESTER)_AT_REF_CLASSHOT$")
RAW_RE = re.compile(r"^VA-IN-NA-GSDS_D_S::PP_SICC_U1PU\d_CLASSHOT_(?P<tok>[A-Z]+\d*)-(?P<v>V[12])_(?P<f>Value|Voltage|Temperature)$")
FEM_RE = re.compile(r"^TPI_UPM::UPM_X_SCREEN_K_START_X_X_X_X_FEM_CALC_UPM_FEM_?(?P<n>.+)_SORT_U1\.(?P<u>U\d)$")
# raw UPM FULLDIE speed columns, e.g. UPM_0107_DPMH156P48ULVTINVD4_FULLDIE_0950_MED_SORT_U1.U5 (CPU POR) and
# UPM_2007_DPMH130P48ULVTINVD4_FULLDIE_0950_MED_SORT_U1.U4 (TSMC GT)
UPM_RE = re.compile(r"^(?P<n>UPM_\d+_[A-Z0-9]+_FULLDIE_0[69]50_MED)_SORT_U1\.(?P<u>U\d)$")

# product -> GT EU count (family image); AX and AM have no PostSi data yet (placeholders)
GT_EU = {"AX": 512, "AM": 256, "P": 192, "H": 64, "U": 64, "HX": 32,
         "S8C": 32, "S16C": 32, "S28C": 32, "S28C_bLLC": 32, "S52C_bLLC": 32}
PLACEHOLDERS = ["AX", "AM"]
MOBILE = ["AX", "AM", "H", "P", "U"]          # system at ref fused at V1; all other products fused at V2
CPU_NOT_IN_CMT = {"8PF6": "8P+16E N2P (not in CMT; per family image)"}

# at-ref token -> (domain, PET component); SRAM rails are not plotted
DOMAIN_RULES = [
    (r"^IA[AB]\d+$", "Core", "IA"),
    (r"^AT[AB]\d+$", "Atom", "AT"),
    (r"^CCF[AB]$", "Ring", "CCF"),
    (r"^GT$", "GT", "GT"),
    (r"^LPATOMB?$", "LP Atom", "AT"),
    (r"^DE$", "DE", "SAREST"),
    (r"^MEDIA$", "Media", "SAREST"),
    (r"^NPU$", "NPU", "SAREST"),
    (r"^IPU$", "IPU", "SAREST"),
    (r"^SAREST$", "SA Rest", "SAREST"),
]
# raw (GSDS) token -> (domain, PET component)
RAW_RULES = [
    (r"^IA\d+$", "Core", "IA"),
    (r"^AT\d+$", "Atom", "AT"),
    (r"^CCF$", "Ring", "CCF"),
    (r"^GT$", "GT", "GT"),
    (r"^SAAT$", "SAAT", "SAREST"),
]
DOMAIN_ORDER = ["Core", "Atom", "Ring", "GT", "SAAT", "NPU", "LP Atom", "DE", "Media", "IPU", "SA Rest"]

# Sort SICC (X of the 'Sort to Class' tab): per domain, a list of (variant label, regex body with {V} = V1/V2).
# Columns look like PTH_POWER_CJ816P::POWER_X_<body>..._SORT_U1.U5; the per-unit value is the sum over the matched rails.
SORT_PREFIX = r"^PTH_POWER_[A-Z0-9]+::POWER_X_"
SORT_SUFFIX = r".*_SORT_U1\.U\d$"


def _cpu_sort(rail: str):
    return [("K_BEGIN 24A", r"MEASURE_K_BEGIN_X_X_X_X_SICC_ALL_24A_{V}\|PP_SICC_ALL_24A_{V}_" + rail + r"\|"),
            ("E_BEGIN 0.5A", r"MEASURE_E_BEGIN_X_X_X_X_SICC_ALL_0P5A_{V}\|PP_SICC_ALL_500MA_{V}_" + rail + r"\|"),
            ("E_SDTBEGIN 24A", r"MEASURE_E_SDTBEGIN_X_X_X_X_SICC_ALL_24A_{V}\|PP_SICC_ALL_24A_{V}_" + rail + r"\|")]


def _hub_sort(rail: str):
    return [("K_BEGIN PGOFF", r"ANADC_K_BEGIN_X_X_X_X_SASICC_24A_{V}\|PP_SICC_HUB_{V}_24A_" + rail + r"_PGOFF\|\|PC"),
            ("K_SDTBEGIN PGOFF", r"ANADC_K_SDTBEGIN_X_X_X_X_SASICC_24A_{V}\|PP_SICC_HUB_{V}_24A_" + rail + r"_PGOFF_SDT\|\|PC")]


def _cal500_sort(rail: str):
    # SCREEN_K_BEGIN ..._CAL_500MA_{V}_PP_SICC_<rail>_SORT_U1.U5 (PMUX and SUM variants excluded)
    return [("CAL 500MA K_BEGIN", r"SCREEN_K_BEGIN_X_X_X_X_CAL_500MA_{V}_PP_SICC_" + rail + r"")]


SORT_MAP = {
    "Core": _cal500_sort(r"CORE\d"),
    "Atom": _cal500_sort(r"ATOM\d"),
    "Ring": _cal500_sort(r"RING"),
    "GT": [("CALCPP K_BEGIN", r"SCREEN_K_BEGIN_X_X_X_X_GT_ICC_CALCPP_SICC_GT_{V}"),
           ("ANADC E_BEGIN 24A", r"ANADC_E_BEGIN_X_X_NOM_X_GTSICC_24A_{V}\|PP_SICC_GT_{V}_24A_VCCGT_HC\|")],
    "SA Rest": _hub_sort("VCCSA_HC"),
    "NPU": _hub_sort("VCCNPU_HC"),
    "LP Atom": _hub_sort("VCCLPATOM_HC"),
    "SAAT": _hub_sort("VCCLPATOM_HC"),          # assumption: SAAT raw token = LP Atom rail
    "Media": [("CALCPP PGTON", r"SCREEN_E_BEGIN_X_X_X_X_GT_ICC_CALCPP_SICC_MEDIAPGTON_HUB_{V}")],
    "IPU": [("CALCPP PGTON", r"SCREEN_E_BEGIN_X_X_X_X_GT_ICC_CALCPP_SICC_IPUPGTON_HUB_{V}")],
}
SORT_RX = {(dom, lab, v): re.compile(SORT_PREFIX + body.replace("{V}", v) + SORT_SUFFIX)
           for dom, vs in SORT_MAP.items() for lab, body in vs for v in ("V1", "V2")}
VOLT_DEFAULT = {"V1": 0.70, "V2": 0.95}
# Vref/Tref defaults: PET_calc.xlsx (IA 0.95 V / GT 0.70 V, 100 C); others assumed 0.70 V / 100 C
VT_REF = {"IA": (0.95, 100.0), "AT": (0.70, 100.0), "CCF": (0.70, 100.0), "GT": (0.70, 100.0), "SAREST": (0.70, 100.0)}
ATTRS = ["SV", "SRV", "ST", "SRT", "SVT"]


def classify(token: str, rules=DOMAIN_RULES):
    for rx, dom, comp in rules:
        if re.match(rx, token):
            return dom, comp
    return None, None


def load_pet_params(path: str) -> dict:
    import openpyxl
    ws = openpyxl.load_workbook(path, data_only=True).active
    raw: dict[tuple[str, str], object] = {}
    for r in ws.iter_rows(min_row=2, values_only=True):
        raw[(r[2], r[3])] = r[7]

    def resolve(comp: str, attr: str, depth: int = 0):
        v = raw.get((comp, attr))
        if depth > 6 or v is None:
            return None
        if isinstance(v, (int, float)):
            return float(v)
        s = str(v)
        m = re.match(r"\{NA::(\w+)::(\w+)@double\}", s)
        if m:
            return resolve(m.group(1), m.group(2), depth + 1)
        m = re.match(r"\{THIS::(\w+)\}", s)
        if m:
            return resolve(m.group(1), attr, depth + 1)
        return None

    comp_map = {"IA": "IA", "AT": "AT", "CCF": "CCF", "GT": "GT", "SAREST": "SAREST"}
    return {c: {a: resolve(src, a) for a in ATTRS} for c, src in comp_map.items()}


def pet_convert(s: np.ndarray, va: float, ta: np.ndarray | float, vb: float, tb: float, ps: dict) -> np.ndarray:
    """Convert S measured at (va, ta) to (vb, tb): solve S_ref, then evaluate at the target."""
    def expo(sref, v, t):
        ln = np.log(sref)
        dv, dtt = v - ps["Vref"], t - ps["Tref"]
        return (ps["SV"] + ps["SRV"] * ln) * dv + (ps["ST"] + ps["SRT"] * ln) * dtt + ps["SVT"] * dtt * dv
    sref = np.array(s, dtype=float)
    for _ in range(15):
        sref = s / np.exp(expo(sref, va, ta))
    return sref * np.exp(expo(sref, vb, tb))


def load_s2t(path: str) -> dict:
    """S2T (system-to-tester) multipliers: {row: {group: value}} from the first sheet (header row = groups)."""
    import openpyxl
    ws = openpyxl.load_workbook(path, data_only=True).worksheets[0]
    rows = [r for r in ws.iter_rows(values_only=True) if any(c is not None for c in r)]
    groups = [str(c) for c in rows[0][1:] if c is not None]
    return {"groups": groups, "rows": [str(r[0]) for r in rows[1:]],
            "vals": {str(r[0]): {g: float(r[1 + i]) for i, g in enumerate(groups)} for r in rows[1:]}}


def die_composition(products: dict) -> list[dict]:
    dm = pd.read_csv(DIE_MAP_CSV)
    rows = []
    for name, info in products.items():
        sub = dm[dm.pfx == info["prefix"]]
        row = {"product": name, "program": info["tp"], "step": info.get("devrevstep", ""), "prefix": info["prefix"]}
        for slot in ("CPU1", "CPU2", "GT", "PCD", "HUB"):
            s = sub[sub.slot == slot].sort_values("units", ascending=False)
            if s.empty:
                row[slot] = ""
                continue
            top = s.iloc[0]
            nm = str(top.CMT_name).split(";")[0].strip()
            if nm == "NOT IN CMT":
                nm = next((v for k, v in CPU_NOT_IN_CMT.items() if str(top.code).startswith(k)), "NOT IN CMT")
            row[slot] = f"{top.code}: {nm}"
        rows.append(row)
    return rows


def cpu_config(txt: str) -> str:
    m = re.search(r"(\d+P\+\d+E)", txt or "")
    return m.group(1) if m else "unknown"


def collect_points(df: pd.DataFrame, cols: list[str], cap: int, rng) -> dict:
    us, vs = [], []
    for c in cols:
        v = pd.to_numeric(df[c], errors="coerce").to_numpy(dtype=float)
        ok = np.isfinite(v) & (v > 0)
        us.append(np.nonzero(ok)[0])
        vs.append(v[ok])
    if not us:
        return {"u": [], "v": []}
    u, v = np.concatenate(us), np.concatenate(vs)
    if len(v) > cap:
        sel = np.sort(rng.choice(len(v), cap, replace=False))
        u, v = u[sel], v[sel]
    return {"u": u.astype(int).tolist(), "v": [round(float(x), 4) for x in v]}


def med(x) -> float:
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    return float(np.median(x)) if len(x) else float("nan")


def classify_columns(allcols):
    """SICC at-ref / raw / FEM / sort-SICC columns of a header and the list of columns to read."""
    at_ref = {c: SICC_RE.match(c) for c in allcols if SICC_RE.match(c)}
    raw = {c: RAW_RE.match(c) for c in allcols if RAW_RE.match(c)}
    fem = {c: FEM_RE.match(c) or UPM_RE.match(c) for c in allcols if FEM_RE.match(c) or UPM_RE.match(c)}
    want = ["VISUAL_ID"] + list(at_ref) + list(raw) + list(fem)
    sort_cols: dict[tuple, list[str]] = {}
    for c in allcols:
        if "SICC" in c and "_SORT_U1.U" in c and c.startswith("PTH_POWER_"):
            for key, rx in SORT_RX.items():
                if rx.match(c):
                    sort_cols.setdefault(key, []).append(c)
    want += [c for cs in sort_cols.values() for c in cs]
    return at_ref, raw, fem, sort_cols, list(dict.fromkeys(want))


def load_daily_ax(daily_dir: str) -> dict[str, pd.DataFrame]:
    """NVLAX rows of the daily Vmin_YYYYMMDD.csv files written by the 5AM NVLAX automation (nothing is pulled here).
    Returns {test program: frame}; the newest day wins per VISUAL_ID."""
    import csv as _csv
    out: dict[str, pd.DataFrame] = {}
    files = sorted(p for p in Path(daily_dir).glob("Vmin_*.csv") if re.fullmatch(r"Vmin_\d{8}\.csv", p.name)) if daily_dir else []
    for fp in files:
        with open(fp, encoding="utf-8-sig", errors="replace", newline="") as fh:
            allcols = next(_csv.reader(fh))
        if "Program Name_CLASSHOT" not in allcols:
            continue
        want = classify_columns(allcols)[4]
        df = pd.read_csv(fp, usecols=list(dict.fromkeys(want + ["Program Name_CLASSHOT"])), encoding="utf-8-sig", low_memory=False)
        df = df[df["Program Name_CLASSHOT"].astype(str).str.startswith("NVLAX")]
        for tp, g in df.groupby("Program Name_CLASSHOT"):
            g = g.drop(columns="Program Name_CLASSHOT")
            out[tp] = pd.concat([out[tp], g]) if tp in out else g
            out[tp] = out[tp].drop_duplicates("VISUAL_ID", keep="last")
        print(f"daily {fp.name}: {int(len(df))} NVLAX rows")
    return out


def family_sources(data_dir: str, products: dict) -> list[tuple[str, str, dict]]:
    """Require a completed top-level snapshot of the selected TP for each family."""
    sources = []
    missing = []
    for name, info in products.items():
        candidates = sorted(Path(data_dir).glob(f"{name}_{info['tp']}_UPS_ILAS_*.parquet"), reverse=True)
        selected = None
        for path in candidates:
            manifest = path.with_suffix(".manifest.json")
            try:
                meta = json.loads(manifest.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if (meta.get("product") == name and meta.get("tp") == info["tp"] and
                    meta.get("ilas_status") in ("OK", "OK_MEMORY_SAFE")):
                selected = path
                break
        if selected is None:
            missing.append(f"{name}: {info['tp']}")
        else:
            sources.append((name, str(selected), info))
    if missing:
        raise ValueError("PET SICC requires a completed UPS+ILAS snapshot for every selected family: " + "; ".join(missing))
    return sources


def read_ax_sources(file_path: str | None, file_columns: list[str] | None,
                    wanted: list[str], daily_rows: pd.DataFrame | None) -> pd.DataFrame:
    parts = []
    if file_path:
        present = [c for c in wanted if file_columns and c in file_columns]
        parts.append(pd.read_csv(file_path, usecols=present, encoding="utf-8-sig", low_memory=False).reindex(columns=wanted))
    if daily_rows is not None:
        parts.append(daily_rows.reindex(columns=wanted))
    return pd.concat(parts).drop_duplicates("VISUAL_ID", keep="last")


def build(data_dir: str, max_units: int, max_points: int, seed: int, ax_dir: str = AX_TP_DIR, ax_min_units: int = 1,
          ax_daily_dir: str = AX_DAILY_DIR) -> dict:
    products = json.loads((FAMILY_DIR / "products.json").read_text())["products"]
    params = load_pet_params(PARAMS_XLSX)
    ps_ia = dict(params["IA"], Vref=VT_REF["IA"][0], Tref=VT_REF["IA"][1])
    rng = np.random.default_rng(seed)
    out: dict[str, dict] = {}
    validation = []
    # sources: (key, file, info). Family products come from parquet; NVLAX test programs from By-Class-TP-final CSVs.
    sources = family_sources(data_dir, products)
    ax_tps = []
    daily = load_daily_ax(ax_daily_dir) if ax_dir else {}
    ax_files = {Path(fp).stem: fp for fp in sorted(glob.glob(str(Path(ax_dir) / "NVLAX*.csv")))} if ax_dir else {}
    # the per-TP file names are truncated program names (e.g. NVLAX62A0H25H00S6): daily programs fold into the longest matching stem
    folded: dict[str, pd.DataFrame] = {}
    for prog, g in daily.items():
        stems = [s for s in ax_files if prog.startswith(s)]
        key = max(stems, key=len) if stems else prog
        folded[key] = pd.concat([folded[key], g]) if key in folded else g
        folded[key] = folded[key].drop_duplicates("VISUAL_ID", keep="last")
    daily = folded
    for tp in sorted(set(ax_files) | set(daily)):
        sources.append((f"AX:{tp}", ax_files.get(tp), {"tp": tp, "devrevstep": "", "ax_tp": True}))
    for name, f, info in sources:
        import pyarrow.parquet as pq
        is_csv = f is None or f.lower().endswith(".csv")
        base = name.split(":")[0]
        file_columns = None
        if f is None:  # test program present only in the daily pull
            allcols = list(daily[info["tp"]].columns)
        elif is_csv:
            import csv as _csv
            with open(f, encoding="utf-8-sig", errors="replace", newline="") as fh:
                file_columns = next(_csv.reader(fh))
            allcols = list(dict.fromkeys(file_columns + list(daily.get(info["tp"], pd.DataFrame()).columns)))
        else:
            allcols = pq.ParquetFile(f).schema.names
        at_ref, raw, fem, sort_cols, want = classify_columns(allcols)
        if is_csv:
            df = read_ax_sources(f, file_columns, want, daily.get(info["tp"]))
            if len(df) < ax_min_units:
                continue
        else:
            df = pd.read_parquet(f, columns=want)
        total = len(df)
        if total > max_units:
            df = df.iloc[np.sort(rng.choice(total, max_units, replace=False))]
        df = df.reset_index(drop=True)

        # ---- FEM per sampled unit
        fem_out = {}
        for c, m in fem.items():
            v = pd.to_numeric(df[c], errors="coerce").to_numpy(dtype=float)
            if np.isfinite(v).any():
                fem_out[f"{m.group('u')}:{m.group('n')}"] = [None if not np.isfinite(x) else round(float(x), 4) for x in v]

        # ---- domain -> columns
        dom_cols: dict[str, dict] = {}
        for c, m in at_ref.items():
            dom, comp = classify(m.group("tok"))
            if dom is None:
                continue
            key = "sys" if m.group("m") == "SYSTEM" else "tester"
            dom_cols.setdefault(dom, {"comp": comp}).setdefault(key, []).append(c)
        for c, m in raw.items():
            if m.group("f") != "Value":
                continue
            dom, comp = classify(m.group("tok"), RAW_RULES)
            if dom is None:
                continue
            dom_cols.setdefault(dom, {"comp": comp}).setdefault("raw" + m.group("v"), []).append(c)

        # ---- raw voltage / temperature per component and per unit
        volt: dict[str, dict] = {"V1": {}, "V2": {}}
        for c, m in raw.items():
            if m.group("f") != "Voltage":
                continue
            _, comp = classify(m.group("tok"), RAW_RULES)
            if comp and comp not in volt[m.group("v")]:
                volt[m.group("v")][comp] = round(med(pd.to_numeric(df[c], errors="coerce")), 3)
        for v in ("V1", "V2"):
            for comp in VT_REF:
                volt[v].setdefault(comp, volt[v].get("IA", VOLT_DEFAULT[v]))
        temp = {}
        for v in ("V1", "V2"):
            tc = next((c for c, m in raw.items() if m.group("f") == "Temperature" and m.group("v") == v
                       and re.match(r"^(IA|AT)\d+$", m.group("tok"))), None)
            if tc:
                t = pd.to_numeric(df[tc], errors="coerce").to_numpy(dtype=float)
                temp[v] = [None if not np.isfinite(x) else round(float(x), 2) for x in t]
            else:
                temp[v] = [100.0] * len(df)

        # ---- Sort SICC per unit: sum over the rails of each (domain, variant, voltage); k = number of rails
        sort_out: dict = {}
        for (dom, lab, v), cs in sort_cols.items():
            arr = np.column_stack([pd.to_numeric(df[c], errors="coerce").to_numpy(dtype=float) for c in cs])
            s = arr.sum(axis=1)
            s[~np.isfinite(arr).all(axis=1)] = np.nan
            if dom in ("Core", "Atom", "Ring") and lab.startswith("CAL 500MA"):
                # exclude units with any rail clamped at exactly 25.0 (saturated Sort value), V1 and V2
                clamped = (np.abs(arr - 25.0) < 1e-6).any(axis=1)
                s[clamped] = np.nan
                print(f"  {name} {dom} Sort {v}: excluded {int(clamped.sum())} of {len(s)} units (rail == 25.0)")
            if np.isfinite(s).any():
                sort_out.setdefault(dom, {}).setdefault(lab, {})[v] = {
                    "s": [None if not np.isfinite(x) else round(float(x), 4) for x in s], "k": len(cs)}

        domains = {}
        for dom, d in dom_cols.items():
            entry = {"comp": d["comp"]}
            for key in ("sys", "tester", "rawV1", "rawV2"):
                if key in d:
                    entry[key] = collect_points(df, d[key], max_points, rng)
            domains[dom] = entry

        # ---- native voltage detection (Core): nearest raw V1/V2 median in log space
        def native(key: str):
            d = dom_cols.get("Core", {})
            if key not in d:
                return None
            m = med(np.concatenate([pd.to_numeric(df[c], errors="coerce").to_numpy(dtype=float) for c in d[key]]))
            r1 = med(np.concatenate([pd.to_numeric(df[c], errors="coerce").to_numpy(dtype=float) for c in d["rawV1"]])) if "rawV1" in d else np.nan
            r2 = med(np.concatenate([pd.to_numeric(df[c], errors="coerce").to_numpy(dtype=float) for c in d["rawV2"]])) if "rawV2" in d else np.nan
            if not np.isfinite(m) or not np.isfinite(r1) or not np.isfinite(r2):
                return None
            return "V1" if abs(np.log(m / r1)) < abs(np.log(m / r2)) else "V2"

        sys_native = "V1" if base in MOBILE else "V2"
        out[name] = {"tp": info["tp"], "step": info.get("devrevstep", ""), "units": int(total), "n": int(len(df)),
                     "file": Path(f).name if f else "daily Vmin_YYYYMMDD.csv", "domains": domains, "gt_eu": GT_EU.get(base), "fem": fem_out, "sort": sort_out,
                     "temp": temp, "volt": volt, "sys_native": sys_native,
                     "sys_detected": native("sys"), "tester_native": native("tester")}

        # ---- PET validation on Core IA00: convert raw V1 -> V2 and back, compare with measured raw
        c1 = next((c for c, m in raw.items() if m.group("tok") == "IA00" and m.group("v") == "V1" and m.group("f") == "Value"), None)
        c2 = next((c for c, m in raw.items() if m.group("tok") == "IA00" and m.group("v") == "V2" and m.group("f") == "Value"), None)
        if c1 and c2:
            a = pd.to_numeric(df[c1], errors="coerce").to_numpy(dtype=float)
            b = pd.to_numeric(df[c2], errors="coerce").to_numpy(dtype=float)
            t1 = np.array([np.nan if x is None else x for x in temp["V1"]], dtype=float)
            t2 = np.array([np.nan if x is None else x for x in temp["V2"]], dtype=float)
            ok = np.isfinite(a) & np.isfinite(b) & (a > 0) & (b > 0) & np.isfinite(t1) & np.isfinite(t2)
            if ok.any():
                up = pet_convert(a[ok], volt["V1"]["IA"], t1[ok], volt["V2"]["IA"], 100.0, ps_ia)
                dn = pet_convert(b[ok], volt["V2"]["IA"], t2[ok], volt["V1"]["IA"], 100.0, ps_ia)
                # reference: measured values moved to 100 C at their own voltage
                b100 = pet_convert(b[ok], volt["V2"]["IA"], t2[ok], volt["V2"]["IA"], 100.0, ps_ia)
                a100 = pet_convert(a[ok], volt["V1"]["IA"], t1[ok], volt["V1"]["IA"], 100.0, ps_ia)
                validation.append({"product": name, "n": int(ok.sum()),
                                   "v1_to_v2_ratio": round(med(up / b100), 3), "v2_to_v1_ratio": round(med(dn / a100), 3)})

    for ph in PLACEHOLDERS:
        if ph == "AX" and any(k.startswith("AX:") for k in out):
            continue            # real NVLAX data is available per test program
        out[ph] = {"tp": "", "step": "", "units": 0, "n": 0, "file": "", "domains": {}, "gt_eu": GT_EU[ph], "fem": {}, "sort": {},
                   "temp": {"V1": [], "V2": []}, "volt": {"V1": {}, "V2": {}}, "sys_native": "V1",
                   "sys_detected": None, "tester_native": None, "placeholder": True}
    dies = {r["product"]: r for r in die_composition(products)}
    for name, p in out.items():
        base = name.split(":")[0]
        p["cpu"] = cpu_config(dies.get(name, {}).get("CPU1", "")) if name in dies else ("8P+16E" if base == "AX" else "4P+8E")
    ax_list = sorted((k for k in out if k.startswith("AX:")), key=lambda k: out[k]["tp"])
    big = [k for k in ax_list if out[k]["units"] > 1000]
    ax_default = max(big or ax_list, key=lambda k: out[k]["tp"], default=None)   # latest TP with >1000 units
    return {"products": out, "dies": list(dies.values()), "params": params, "ax_tps": ax_list, "ax_default": ax_default,
            "s2t": load_s2t(S2T_XLSX), "s2t_group": S2T_GROUP, "s2t_row": S2T_ROW,
            "vt_ref": {k: list(v) for k, v in VT_REF.items()}, "domain_order": DOMAIN_ORDER,
            "mobile": MOBILE, "validation": validation,
            "generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M")}


def load_doc() -> str:
    """Documentation tab: pet_sicc_doc.html with {{img:name|caption}} replaced by the PNGs in doc_images (base64)."""
    import base64
    src = HERE / "pet_sicc_doc.html"
    if not src.exists():
        return ""

    def rep(m):
        name, cap = m.group(1), m.group(2)
        p = HERE / "doc_images" / f"{name}.png"
        if p.exists():
            b64 = base64.b64encode(p.read_bytes()).decode()
            return f'<figure><img src="data:image/png;base64,{b64}" alt="{name}"><figcaption>{cap}</figcaption></figure>'
        return f'<figure class="missing">screenshot "{name}" not generated<figcaption>{cap}</figcaption></figure>'
    return re.sub(r"\{\{img:([a-z0-9_]+)\|(.*?)\}\}", rep, src.read_text(encoding="utf-8"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=r"R:\Products\NVL\NVL-AX\Cross product comper")
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-units", type=int, default=3000, help="units sampled per product")
    ap.add_argument("--max-points", type=int, default=6000, help="max points per product/domain/measure")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--ax-dir", default=AX_TP_DIR, help="folder with NVLAX per-Class-TP CSVs ('' to disable)")
    ap.add_argument("--ax-min-units", type=int, default=1, help="skip NVLAX TP files with fewer units")
    ap.add_argument("--ax-daily-dir", default=AX_DAILY_DIR, help="folder with the 5AM daily Vmin_YYYYMMDD.csv ('' to disable)")
    a = ap.parse_args()

    data = build(a.data_dir, a.max_units, a.max_points, a.seed, a.ax_dir, a.ax_min_units, a.ax_daily_dir)
    from plotly.offline import get_plotlyjs
    tpl = (HERE / "pet_sicc_template.html").read_text(encoding="utf-8")
    html = (tpl.replace("/*DOCHTML*/", load_doc()).replace("/*DATA*/", json.dumps(data, separators=(",", ":")))
            .replace("/*PLOTLYJS*/", get_plotlyjs()))
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(html, encoding="utf-8")
    print("wrote", a.out)
    print("units (sampled/total):", {k: f"{v['n']}/{v['units']}" for k, v in data["products"].items()})
    print("native V  sys(declared/detected) tester:",
          {k: (v["sys_native"], v["sys_detected"], v["tester_native"]) for k, v in data["products"].items() if not v.get("placeholder")})
    print("Sort SICC rails per (domain/variant/V), first product with data:")
    for k, v in data["products"].items():
        if v.get("sort"):
            print("  ", k, {d: {lab: {vv: x["k"] for vv, x in vs.items()} for lab, vs in labs.items()} for d, labs in v["sort"].items()})
            break
    print("PET validation (Core IA00, median converted/measured@100C):")
    for r in data["validation"]:
        print("  ", r)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
