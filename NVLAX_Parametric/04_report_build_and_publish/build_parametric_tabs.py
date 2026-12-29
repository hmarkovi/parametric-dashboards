"""Build a self-contained 3-tab HTML (Vmin / SICC / DTS) from a merged weekly NVLAX CSV.

Tokens are discovered from the CSV header (no config file).  Vmin and SICC are modelled
against the relevant UPM column per power-unit (PU) group; anything that cannot be mapped
is reported in the "Unmapped / ambiguous tokens" section instead of being guessed.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import importlib.util
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import exact_stats  # noqa: E402  (full-sample statistics blocks embedded next to the plotted sample)
import issue_detectors  # noqa: E402  (detectors for the Issues tab)
import release_flow_matrix  # noqa: E402  (tested frequencies / downflow groups from the TP release)
import tracking_table  # noqa: E402  (slide-6 tracking rows: Pre-Si vs Post-Si, GB, limiter)

DTS_HELPERS_PATH = HERE.parent / "ilas" / "build-nvlax-dts-matplotlib.py"
TEMPLATE_PATH = HERE / "report_template.html"
WEEKLY_DIR = Path(r"R:\Products\NVL\NVL-AX\Weekly data pull")

# Official released NVLAX Class programs (same list the 5AM DTS automation uses).
OFFICIAL_TP_TOKENS = {"25C00", "25D00", "25D10", "25E00", "25G00", "25H00"}
STANDARD_TP_RX = re.compile(r"(\d{2}[A-Z]\d0)S\d+$", re.IGNORECASE)

PROGRAM_COL_CANDIDATES = ["Program Name_CLASSHOT", "Program Name", "PROGRAM_NAME"]
VID_COL_CANDIDATES = ["VISUAL_ID", "Visual ID", "VisualId"]
LOT_COL_CANDIDATES = ["Lot_CLASSHOT", "LOTFROMFS", "Lot"]

VMIN_RX = re.compile(
    r"UPSVFPASSFLOW_(?P<pu>U1PU\d+)_CLASSHOT_(?P<dom>[A-Za-z0-9]+)_(?P<f>\d+(?:\.\d+)?)_(?P<core>\d+)$"
)
DTS_RX = re.compile(
    r"^ILAS_(?P<Domain>.+?)_(?P<Corner>FMIN|F\d+)(?:_Flow(?P<Flow>[^_]+))?_Freq(?P<Freq>[0-9]+(?:\.[0-9]+)?)_C(?P<CoreIndex>\d+)_MaxDTS_C$"
)
ILAS_VMIN_RX = re.compile(
    r"^ILAS_(?P<Domain>.+?)_(?P<Corner>FMIN|F\d+)(?:_Flow(?P<Flow>[^_]+))?_Freq(?P<Freq>[0-9]+(?:\.[0-9]+)?)_C(?P<CoreIndex>\d+)_Vmin$"
)
# Setter tail after the frequency token (plist / content), e.g. ..._F1_1200_SLC_DRG_LLH -> SLC_DRG_LLH
SETTER_PLIST_RX = re.compile(r"_(?:FMIN|F\d+)_(?:\d{3,4}|X)(?:_(?P<pl>.+))?$")
BIN_COL_CANDIDATES = ["INTERFACE_BIN_CLASSHOT", "INTERFACE_BIN"]
# Bin 14 units (functional bin 14*, interface bin 14) are kept for the distribution plots (red asterisks) but never enter a summary statistic.
FUNC_BIN_COL_CANDIDATES = ["FUNCTIONAL_BIN_CLASSHOT", "FUNCTIONAL_BIN"]
BIN14_FLAG_COL = "IS_BIN14"
UNIT_COUNTS_NAME = "Unit_counts_by_lot.csv"
UPM_OVERVIEW = [("GT", "U1PU4"), ("HUB", "U1PU2"), ("Cdie", "U1PU5")]
SICC_ATREF_RX = re.compile(r"^VA-NA-SUMMARY-RESULTS\[(?P<dom>[A-Za-z0-9_]+)::SICC_(?P<m>SYSTEM|TESTER)_AT_REF\]_CLASSHOT$")
# Current AQUA tokens (one collapsed numeric value per unit): VA-NA-<domain>-SICC_(SYSTEM|TESTER)_AT_REF[_CLASSHOT]
SICC_ATREF_NEW_RX = re.compile(r"^VA-NA-(?P<dom>[A-Za-z0-9_]+)-SICC_(?P<m>SYSTEM|TESTER)_AT_REF(?:_CLASSHOT)?$")
SICC_RAW_RX = re.compile(
    r"PP_SICC_(?P<pu>U1PU\d+)_CLASSHOT_(?P<dom>[A-Za-z0-9]+)-V(?P<v>\d+)_(?P<field>Value|Voltage|Temperature)$"
)

# PU group -> UPM rule.  Sources: build-vmin-starting-point.ps1 (UPM seed) verified against CSV headers.
UPM_RULES = {
    "U1PU5": {
        "die": "CDIE (CPU)",
        "candidates": ["UPM_0107_DPMH156P48ULVTINVD4_FULLDIE_0950_MED_SORT_U1.U5"],
        "target": 0.95,
        "divisor": 9154.0,
    },
    "U1PU2": {
        "die": "HUB / SA",
        "candidates": ["TPI_UPM::UPM_X_SCREEN_K_START_X_X_X_X_FEM_CALC_UPM_FEM_LVT_ATOMALL_PDK0P9_0950MV_SORT_U1.U2"],
        "target": 0.915,
        "divisor": None,  # column is already a normalised FEM value
    },
    "U1PU4": {
        "die": "GT",
        "candidates": ["UPM_2007_DPMH130P48ULVTINVD4_FULLDIE_0950_MED_SORT_U1.U4"],
        "target": 1.0,
        "divisor": 7694.0,  # GT speed target (MHz) from the manual rollup deck
    },
}
FAMILY_TO_PU = {"Core": "U1PU5", "Atom": "U1PU5", "Ring": "U1PU5", "GT": "U1PU4", "SA": "U1PU2"}

# Domains of the SICC PreSi table:
# (table domain, raw token regex, at-ref token regex, pooled label or None for a single token, PreSi SICC row or None)
# Raw tokens come from PP_SICC_*_CLASSHOT_<token>-Vn_Value, at-ref tokens from VA-NA-SUMMARY-RESULTS[<token>::SICC_*_AT_REF].
# The PreSi row is the 'Class Hot / SICC' row label of the PreSi Parameters file; None = no PreSi target known.
SICC_TABLE_DOMAINS = [
    ("Core", r"IA\d+", r"IAA\d+", "IA* (all cores)", "Core"),
    ("Ring", r"CCF", r"CCFA", None, "Ring"),
    ("Atom", r"AT\d+", r"ATA\d+", "AT* (all atoms)", "AtomQuad"),
    ("SA-Atom", r"SAAT", r"LPATOMB", None, "LP ATOM"),
    ("NPU", r"SANPU", r"NPU", None, "VPU"),
    ("GT", r"GT", r"GT", None, "GT"),
    ("SAQ", None, r"QCLK", None, "Qclk"),
    ("SAC", None, r"CCLK", None, "CCLK"),
    ("SAN", None, r"NCLK", None, "Nclk"),
    ("SAHUB", r"SAHUB", None, None, "SA Total"),
    ("SA", r"SA", None, None, None),
    ("DE", None, r"DE", None, "DE"),
    ("Media", None, r"MEDIA", None, "Media"),
    ("IPU", None, r"IPU", None, None),
]
PRESI_ROW_ALIAS = {"Cclk": "SAC", "CCLK": "SAC", "Qclk": "SAQ", "Nclk": "SAN"}  # PreSi row name -> CSV domain name
PRESI_MODELS_DIR = Path(r"R:\Products\NVL\NVL-AX\PreSi models")  # legacy 'VF PreSi WWnn model.xlsx' files
PRESI_PARAMS_DIR = PRESI_MODELS_DIR / "PreSi Parameters"  # combined PreSi workbooks (VF + SICC / CDYN) and legacy SICC / CDYN csv files
PRESI_SUPPLEMENT_PATH = HERE.parents[2] / "local_review" / "presi_sicc_mapping" / "presi_sicc_supplement.csv"
# Every model found there is embedded and selectable in the page (see discover_presi_models); the newest week is the default.
PRESI_WB_RX = re.compile(r"PARAMETRIC_DATA_\d{2}(WW\d{2})", re.IGNORECASE)
PRESI_LEGACY_VF_RX = re.compile(r"VF PreSi (WW\d+) model", re.IGNORECASE)
PRESI_LEGACY_SICC_RX = re.compile(r"PreSi_(WW\d+)_SICC", re.IGNORECASE)
PRESI_WB_VF_SHEET, PRESI_WB_SICC_SHEET = "VF Curve data", "Parametric_Dashboard"
# Clock name of a 'Clkd Name' block of the combined workbook -> PreSi domain token (the tokens POSTSI_TO_PRESI maps to)
PRESI_CLK_TO_TOKEN = {"uclk": "CCF", "mclk": "CR", "atomclk": "AT", "gtclk": "GT", "qclk": "SAQ", "psclk": "SAPS", "mediaclk": "SAME",
                      "cclk": "SAC", "nclk": "SAN", "cdclk": "SACD", "atomclkice": "SAAT", "dpu_clk": "SADPU", "isclk": "SAPIS"}
PRESI_ROW_RENAME = {"IceAtomQuad": "LP ATOM"}  # combined workbook SICC row label -> the label SICC_TABLE_DOMAINS uses (SA-Atom)
S2T_STATIC_TOL = 1e-3  # System/Tester ratio counts as one static value when (max - min) <= tol * |median|

# PostSi CSV domain token -> PreSi domain name (source: 'PreSi to PostSi name dictionary.xls')
POSTSI_TO_PRESI = {
    "AT": "AT", "CCF": "CCF", "CR": "CR", "CRFCT": "CR", "GT": "GT", "GTVPG": "GT", "SAAT": "SAAT", "SAC": "SAC",
    "SACD": "SACD", "SADPU": "SADPU", "SAIOC": "SAN", "SAME": "SAME", "SAN": "SAN", "SAPS": "SAPS", "SAQ": "SAQ",
}
# Domains that are not analysed.  SAVPU (the NPU/VPU rail; limiter setters are ATSPEED_NPU_*) is analysed, as in PAS.
EXCLUDED_DOMAINS: set[str] = set()

DEFAULT_MAX_UNITS = 10000  # units whose individual points are drawn in the scatter plots (about 2.4 KB per unit); every statistic uses ALL units
# Grids of the exact statistics blocks (exact_stats.py): lin key = round(value * scale), log key = round(log10(value) * scale)
VMIN_SCALE, UPM_SCALE, DTS_SCALE, S2T_SCALE, SICC_LOG_SCALE = 1e4, 1e5, 1e2, 1e5, 1e4
PARQUET_PART_GLOB = "parquet/TP=*/data.parquet"  # layout written by weekly_parquet_store.py

MIN_FIT_POINTS = 5
WEAK_R2 = 0.10
DOWNFLOW_COVERAGE = 0.5   # a corner reached by fewer than this share of the units (vs the domain's best-covered corner) is a downflow corner
VMIN_VALID = (0.2, 1.8)
UPM_SIGMA = 3.0

# Limiter table in the HTML: a test program with more than LIMITER_LARGE_SAMPLE_UNITS units keeps only the LIMITER_TOP_PATTERNS most
# frequent limiting patterns per (domain, corner, frequency, flow, core, module); the rest are summed into one MISC row.
# vmin_limiter_patterns.csv and the parquet files keep the full detail.
LIMITER_LARGE_SAMPLE_UNITS = 1000
LIMITER_TOP_PATTERNS = 5
LIMITER_MISC_PATTERN = "Miscellaneous"
LIMITER_MISC_PLIST = "(various)"


def load_dts_helpers():
    spec = importlib.util.spec_from_file_location("dts_helpers", DTS_HELPERS_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules["dts_helpers"] = module
    spec.loader.exec_module(module)
    return module


def read_header(path: Path) -> list[str]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return next(csv.reader(handle))


def first_existing(candidates: list[str], columns: set[str]) -> str | None:
    for item in candidates:
        if item in columns:
            return item
    return None


def parquet_parts(root: Path) -> list[Path]:
    parts = sorted(root.glob(PARQUET_PART_GLOB))
    if not parts:
        raise SystemExit(f"No Parquet partitions ({PARQUET_PART_GLOB}) under {root}")
    return parts


def parquet_header(parts: list[Path]) -> list[str]:
    import pyarrow.parquet as pq
    header: dict[str, None] = {}
    for p in parts:
        for name in pq.read_schema(p).names:
            header.setdefault(name, None)
    return list(header)


def load_parquet(parts: list[Path], usecols: set[str]) -> pd.DataFrame:
    """Read only the report columns of every TP partition; a column missing in a partition is empty there."""
    import pyarrow.parquet as pq
    frames = []
    for p in parts:
        cols = [c for c in pq.read_schema(p).names if c in usecols]
        frames.append(pq.read_table(p, columns=cols).to_pandas())
    return pd.concat(frames, ignore_index=True) if len(frames) > 1 else frames[0]


def parquet_manifest_unmapped(root: Path, current: list[dict]) -> list[dict]:
    """Unmapped-token entries recorded at ingest time (they describe columns that are not stored in the Parquet)."""
    path = root / "manifest.json"
    if not path.exists():
        return []
    have = {(u["family"], u["token"]) for u in current}
    best: dict[tuple, dict] = {}
    for tp in json.loads(path.read_text(encoding="utf-8")).get("tps", {}).values():
        for u in tp.get("unmapped", []):
            key = (u["family"], u["token"])
            if key not in have and (key not in best or u.get("count", 0) > best[key].get("count", 0)):
                best[key] = u
    return list(best.values())


def fair_share_quota(counts: dict[str, int], cap: int) -> dict[str, int]:
    """Water-filling: small programs keep every unit, the remaining budget is split evenly over the larger ones."""
    quota, remaining = {}, cap
    ordered = sorted(counts, key=lambda k: (counts[k], k))
    for i, name in enumerate(ordered):
        quota[name] = min(counts[name], remaining // (len(ordered) - i))
        remaining -= quota[name]
    return quota


def sample_mask(df: pd.DataFrame, vid_col: str, lot_col: str | None, prog_col: str, quota: dict[str, int]) -> np.ndarray:
    """Deterministic sample: within a program the units with the lowest hash of VisualID|lot are kept (stable between runs)."""
    key = df[vid_col].astype(str)
    if lot_col:
        key = key + "|" + df[lot_col].astype(str)
    h = pd.util.hash_pandas_object(key, index=False).to_numpy()
    keep = np.zeros(len(df), dtype=bool)
    prog = df[prog_col].to_numpy()
    for name, q in quota.items():
        idx = np.where(prog == name)[0]
        if len(idx) <= q:
            keep[idx] = True
        else:
            keep[idx[np.argsort(h[idx], kind="stable")[:q]]] = True
    return keep


def sicc_family(token: str) -> str:
    t = token.upper()
    if re.match(r"^(IA|CR|CORE)", t):
        return "Core"
    if t.startswith("LPAT") or re.match(r"^(DE|IPU|MEDIA|NPU)", t):
        return "SA"
    if t.startswith("AT"):
        return "Atom"
    if t.startswith("CCF"):
        return "Ring"
    if t.startswith("GT"):
        return "GT"
    if t.startswith("SA"):
        return "SA"
    return "Other"


CROSS_PRODUCT_RX = re.compile(r"^(NVLHM|NVLHX|NVLP|NVLS|NVLUM)", re.IGNORECASE)  # non-NVLAX programs: own tag, outside the NVLAX shift chain
CROSS_PRODUCT_ORDER = {"NVLHM": 2, "NVLHX": 3, "NVLP": 4, "NVLS": 5, "NVLUM": 6}


TP_VERSION_RX = re.compile(r"H(\d{2})([A-Z])([0-9A-Z]{2})")


def tp_release_key(program: str) -> tuple:
    """Presentation order of a test program: year, letter, then the two-character step (25C00 < 25D00 < 25D10 < 25E00 ...);
    sub-variants (e.g. ...J0DCX48) follow their base step; names without a version token sort last."""
    m = TP_VERSION_RX.search(program)
    return (0, m.group(1), m.group(2), m.group(3), program) if m else (1, "", "", "", program)


def tp_tag(program: str) -> str:
    cross = CROSS_PRODUCT_RX.match(program)
    if cross:
        return cross.group(1).upper()
    match = STANDARD_TP_RX.search(program)
    if not match:
        return "other"
    return "official" if match.group(1).upper() in OFFICIAL_TP_TOKENS else "standard-name"


def finite(series: pd.Series) -> np.ndarray:
    return pd.to_numeric(series, errors="coerce").to_numpy(dtype=float)


def bin14_mask(frame: pd.DataFrame, bin_col: str | None, func_col: str | None, flag_col: str | None) -> np.ndarray:
    """Bin 14 unit = IS_BIN14 flag, or functional bin 14* (FUNCTIONAL_BIN_CLASSHOT), or interface bin 14."""
    mask = np.zeros(len(frame), dtype=bool)
    if flag_col:
        mask |= frame[flag_col].astype(str).str.strip().str.lower().isin(["1", "true", "yes", "y"]).to_numpy()
    if func_col:
        mask |= frame[func_col].astype(str).str.strip().str.match(r"^14\d*(\.0)?$").to_numpy()
    if bin_col:
        mask |= np.nan_to_num(finite(frame[bin_col]), nan=-1) == 14
    return mask


def load_unit_counts(path: Path | None) -> list[dict]:
    """Unit_counts_by_lot.csv from the pull: every unit that ran per program / lot, split Bin 100 / Bin 14 / other bins."""
    if not path or not path.is_file():
        return []
    t = pd.read_csv(path, dtype=str, keep_default_na=False)
    out = []
    for _, row in t.iterrows():
        def num(name):
            try:
                return int(float(row.get(name, "") or 0))
            except ValueError:
                return 0
        out.append({"program": row.get("Program", ""), "lot": row.get("Lot", ""), "facility": row.get("Facility", ""),
                    "total": num("TotalUnits"), "bin100": num("Bin100"), "bin14": num("Bin14"), "other": num("OtherBins"),
                    "otherDetail": row.get("OtherBinDetail", ""), "asOf": row.get("AsOf", "")})
    return out


def r(value: float, nd: int = 5):
    if value is None or not np.isfinite(value):
        return None
    return round(float(value), nd)


def linfit(x: np.ndarray, y: np.ndarray):
    if x.size < MIN_FIT_POINTS or np.ptp(x) < 1e-9:
        return None
    slope, intercept = np.polyfit(x, y, 1)
    resid = y - (slope * x + intercept)
    ss_tot = float(((y - y.mean()) ** 2).sum())
    r2 = 1.0 - float((resid ** 2).sum()) / ss_tot if ss_tot > 0 else float("nan")
    return float(slope), float(intercept), r2


def _binomial_upper_tail(n: int, positive: int) -> float | None:
    """Exact one-sided sign-test probability under independent paired signs."""
    if n <= 0 or positive < 0 or positive > n:
        return None
    logs = [math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1) - n * math.log(2)
            for k in range(positive, n + 1)]
    peak = max(logs)
    return min(1.0, math.exp(peak) * sum(math.exp(x - peak) for x in logs))


def _paired_sign_p(diffs: np.ndarray) -> float | None:
    values = np.asarray(diffs, dtype=float)
    values = values[np.isfinite(values) & (np.abs(values) > 1e-12)]
    if values.size < 10:
        return None
    return _binomial_upper_tail(int(values.size), int((values > 0).sum()))


def _bh_adjust(pvalues: list[float | None]) -> list[float | None]:
    valid = [(i, float(p)) for i, p in enumerate(pvalues) if p is not None and math.isfinite(float(p))]
    if not valid:
        return [None] * len(pvalues)
    ordered = sorted(valid, key=lambda x: x[1])
    adjusted = [None] * len(pvalues)
    next_q = 1.0
    count = len(ordered)
    for rank in range(count, 0, -1):
        index, pvalue = ordered[rank - 1]
        next_q = min(next_q, pvalue * count / rank)
        adjusted[index] = min(1.0, next_q)
    return adjusted


def core_sicc_diagnostics(frame: pd.DataFrame, prog: np.ndarray, programs: list[dict], vid_col: str,
                          upm_series: dict, sicc_atref: list[tuple]) -> list[dict]:
    """Compare per-core logic SICC on paired units, using one common fit across all cores.

    The sign tests are one-sided, non-parametric paired tests. SRAM tokens are
    intentionally excluded; they remain separate series in the SICC tab.
    """
    system_cols = {token: col for col, token, measure in sicc_atref
                   if measure == "system_at_ref" and re.fullmatch(r"(?:IAA|ATA)\d{2}", token)}
    groups = {"Core": sorted(t for t in system_cols if t.startswith("IAA")),
              "Atom": sorted(t for t in system_cols if t.startswith("ATA"))}
    out = []
    for domain, tokens in groups.items():
        if len(tokens) < 2:
            continue
        pu = "U1PU5"
        upm = upm_series.get(pu)
        target = upm.get("target") if upm else None
        for p in range(len(programs)):
            row_idx = np.flatnonzero(prog == p)
            if row_idx.size < 10:
                continue
            x = upm["x"][row_idx] if upm is not None else np.full(row_idx.size, np.nan)
            raw_by_core = {token: finite(frame.iloc[row_idx][system_cols[token]]) for token in tokens}
            all_x, all_log_y = [], []
            for y in raw_by_core.values():
                ok = np.isfinite(y) & (y > 0) & np.isfinite(x)
                if ok.any():
                    all_x.append(x[ok])
                    all_log_y.append(np.log(y[ok]))
            fit = None
            if all_x:
                xx, yy = np.concatenate(all_x), np.concatenate(all_log_y)
                fit = linfit(xx, yy)
            use_fit = bool(fit and target is not None and math.isfinite(fit[2]) and fit[2] >= WEAK_R2)
            method = "shared all-core UPM fit" if use_fit else "raw (UPM missing or weak fit)"
            normalized = {}
            for token, y in raw_by_core.items():
                z = y.copy()
                if use_fit:
                    ok = np.isfinite(y) & (y > 0) & np.isfinite(x)
                    z[:] = np.nan
                    z[ok] = y[ok] * np.exp(fit[0] * (target - x[ok]))
                normalized[token] = z
            panel = pd.DataFrame(normalized, index=row_idx)
            panel["_vid"] = frame.iloc[row_idx][vid_col].astype(str).str.strip().to_numpy()
            panel = panel.dropna(subset=tokens)
            panel = panel[(panel[tokens] > 0).all(axis=1)]
            # Keep one paired record per Visual ID; ambiguous duplicate IDs are not treated as independent units.
            panel = panel.reset_index().drop_duplicates("_vid", keep=False).set_index("index")
            if len(panel) < 10:
                continue
            log_panel = np.log(panel[tokens])
            high_rows, spread_rows = [], []
            for token in tokens:
                others = [t for t in tokens if t != token]
                delta = (log_panel[token] - log_panel[others].mean(axis=1)).to_numpy()
                own_dev = np.abs(log_panel[token] - log_panel[token].median())
                other_dev = pd.concat([np.abs(log_panel[t] - log_panel[t].median()) for t in others], axis=1).mean(axis=1)
                spread_delta = (own_dev - other_dev).to_numpy()
                high_rows.append({"token": token, "diff": delta,
                                  "p": _paired_sign_p(delta)})
                spread_rows.append({"token": token, "diff": spread_delta,
                                    "p": _paired_sign_p(spread_delta)})
            high_q = _bh_adjust([r["p"] for r in high_rows])
            spread_q = _bh_adjust([r["p"] for r in spread_rows])
            for i, token in enumerate(tokens):
                values = panel[token].to_numpy(dtype=float)
                others = np.concatenate([panel[t].to_numpy(dtype=float) for t in tokens if t != token])
                p95 = float(np.quantile(values, .95))
                other_p95 = float(np.quantile(others, .95))
                q_high, q_spread = high_q[i], spread_q[i]
                comments = []
                if q_high is not None and q_high < .05:
                    effect = 100 * (math.exp(float(np.median(high_rows[i]["diff"]))) - 1)
                    comments.append(f"paired higher SICC; median effect {effect:+.1f}% vs other cores (BH q={q_high:.4g})")
                if q_spread is not None and q_spread < .05:
                    comments.append(f"significantly wider absolute log-spread (BH q={q_spread:.4g})")
                if other_p95 > 0 and p95 / other_p95 >= 1.5:
                    comments.append(f"descriptive high-tail signal: P95 {p95 / other_p95:.2f}x other-core P95")
                if comments:
                    out.append({"p": p, "d": domain, "core": token, "n": int(len(panel)),
                                "median": r(float(np.median(values)), 5), "p95": r(p95, 5),
                                "iqr": r(float(np.quantile(values, .75) - np.quantile(values, .25)), 5),
                                "pHigher": high_rows[i]["p"], "qHigher": q_high,
                                "pSpread": spread_rows[i]["p"], "qSpread": q_spread,
                                "method": method, "comment": "; ".join(comments)})
    return out


def read_xlsx_rows(path: Path, sheet_name: str | None = None) -> list[dict[str, str]]:
    """Rows of one sheet (the first one by default) as {column letter: text} without openpyxl."""
    import xml.etree.ElementTree as ET
    import zipfile
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(path) as z:
        shared = [("".join(t.text or "" for t in si.iter(f"{{{ns['m']}}}t")))
                  for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", ns)]
        sheet_file = "xl/worksheets/sheet1.xml"
        if sheet_name is not None:
            rid_attr = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
            rels = {rel.get("Id"): rel.get("Target")
                    for rel in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
            target = next((rels[s.get(rid_attr)] for s in ET.fromstring(z.read("xl/workbook.xml")).iter(f"{{{ns['m']}}}sheet")
                           if s.get("name") == sheet_name), None)
            if target is None:
                raise KeyError(f"sheet '{sheet_name}' not found in {path.name}")
            sheet_file = target.lstrip("/") if target.startswith("/") else "xl/" + target
        sheet = ET.fromstring(z.read(sheet_file))
    rows = []
    for row in sheet.iter(f"{{{ns['m']}}}row"):
        cells = {}
        for c in row.findall("m:c", ns):
            v = c.find("m:v", ns)
            if v is None:
                continue
            cells[re.match(r"[A-Z]+", c.get("r")).group(0)] = shared[int(v.text)] if c.get("t") == "s" else v.text
        rows.append(cells)
    return rows


def _param_grid(path: Path, sheet_name: str | None = None) -> list[dict[int, str]]:
    """Rows of a parameter file as {column index: text}."""
    if path.suffix.lower() == ".csv":
        with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
            return [{i: v for i, v in enumerate(row) if v.strip()} for row in csv.reader(handle)]
    def col_index(letters: str) -> int:
        n = 0
        for ch in letters:
            n = n * 26 + ord(ch) - 64
        return n - 1
    return [{col_index(k): v for k, v in cells.items() if str(v).strip()} for cells in read_xlsx_rows(path, sheet_name)]


def read_presi_sicc(path: Path, sheet_name: str | None = None) -> tuple[dict[str, dict], str]:
    """PreSi 'Class Hot / SICC' rows of the latest NVL-AX model column.

    Returns ({row label: {"v1": 0.7V/100C [A], "v2": 0.95V/100C [A]}}, model column name).  The model column is the
    'NVL-AX ... YYwwWW' header with the newest week; the combined PreSi workbook has no such header, its 'typical' column
    (the NVL-AX model value) is used instead.  The 0.95V line of a row inherits the label of its 0.7V line.
    """
    grid = _param_grid(path, sheet_name)
    best = None
    for row in grid[:8]:
        for idx, text in row.items():
            name = " ".join(text.split())
            m = re.search(r"NVL-AX\b.*?(\d{2})ww(\d{2})", name, re.IGNORECASE)
            if m and (best is None or (int(m[1]), int(m[2])) > best[0]):
                best = ((int(m[1]), int(m[2])), idx, name)
    if best is None:
        typical = next(((idx, row) for row in grid[:8] for idx, text in sorted(row.items()) if text.strip().lower() == "typical"), None)
        if typical is None:
            raise ValueError("no 'NVL-AX ... <yy>ww<ww>' model column (or 'typical' column) found")
        idx = typical[0]
        label = next((" ".join(row[idx].split()) for row in grid[:8] if "NVL-AX" in row.get(idx, "").upper()), "")
        best = (None, idx, (label + " typical").strip())
    _, col, col_name = best
    num = re.compile(r"^\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)")
    out: dict[str, dict] = {}
    param, domain, in_sicc = "", "", False
    for row in grid:
        if row.get(1, "").strip():
            param = row[1].strip()
            in_sicc = param == "SICC"
        if not in_sicc:
            continue
        vm = re.search(r"(\d+(?:\.\d+)?)\s*V", row.get(4, ""))
        if not vm:
            continue
        volt = float(vm[1])
        if volt < 0.8 and row.get(2, "").strip():
            domain = " ".join(row[2].split())
        if not domain:
            continue
        nm = num.match(row.get(col, ""))
        out.setdefault(domain, {"v1": None, "v2": None})["v1" if volt < 0.8 else "v2"] = float(nm[1]) if nm else None
    supplemental = read_presi_sicc_supplement(PRESI_SUPPLEMENT_PATH)
    added = []
    for (parameter, domain, variant), value in supplemental.items():
        if parameter != "SICC":
            continue
        record = out.setdefault(domain, {"v1": None, "v2": None})
        key = variant.casefold()
        if key in record and record[key] is None:
            record[key] = value
            added.append(f"{domain} {variant}")
    if added:
        col_name += f" + verified supplement ({PRESI_SUPPLEMENT_PATH.name}: {', '.join(added)})"
    return out, col_name


def read_presi_sicc_supplement(path: Path) -> dict[tuple[str, str, str], float]:
    """Validated, source-cited fallback values; never overrides a populated workbook target."""
    if not path.is_file():
        return {}
    condition_rx = re.compile(
        r"(?:Vref\s*=\s*0?\.7\s*,\s*T\s*=\s*100\s*C(?:\s*,\s*TT)?|V1\s*=\s*0?\.7\s*V?\s*/\s*100\s*C)", re.IGNORECASE)
    result: dict[tuple[str, str, str], float] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"parameter", "domain_source", "v1", "conditions", "source_file", "source_sheet", "source_cells"}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            return {}
        for row in reader:
            if str(row.get("include_sram", "")).strip().casefold() in {"1", "true", "yes", "y"}:
                continue
            if not condition_rx.search(str(row.get("conditions", ""))):
                continue
            if not all(str(row.get(k, "")).strip() for k in ("source_file", "source_sheet", "source_cells")):
                continue
            parameter = str(row.get("parameter", "")).strip().upper()
            domain = str(row.get("domain_source", "")).strip()
            if not parameter or not domain:
                continue
            for variant in ("v1", "v2"):
                raw = str(row.get(variant, "")).strip()
                try:
                    value = float(raw)
                except ValueError:
                    continue
                if math.isfinite(value) and value > 0:
                    result[(parameter, domain, variant)] = value
    return result


def read_presi_sicc_supplement_notes(path: Path) -> dict[str, str]:
    """Source comments for validated SICC reference rows shown in the SICC tab."""
    if not path.is_file():
        return {}
    condition_rx = re.compile(
        r"(?:Vref\s*=\s*0?\.7\s*,\s*T\s*=\s*100\s*C(?:\s*,\s*TT)?|V1\s*=\s*0?\.7\s*V?\s*/\s*100\s*C)", re.IGNORECASE)
    notes = {}
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if str(row.get("parameter", "")).strip().upper() != "SICC":
                continue
            if str(row.get("include_sram", "")).strip().casefold() in {"1", "true", "yes", "y"}:
                continue
            if not condition_rx.search(str(row.get("conditions", ""))):
                continue
            if not all(str(row.get(k, "")).strip() for k in ("source_file", "source_sheet", "source_cells")):
                continue
            domain = str(row.get("domain_source", "")).strip()
            note = str(row.get("notes", "")).strip()
            if domain and note:
                notes[domain] = note
    return notes


def read_presi_vf(path: Path) -> dict[str, list[list[float]]]:
    """PreSi VF model: columns B (domain token) / C (freq GHz) / D (Vmin V), sorted by frequency."""
    out: dict[str, list[list[float]]] = defaultdict(list)
    for cells in read_xlsx_rows(path):
        if not all(k in cells for k in "BCD"):
            continue
        try:
            point = [round(float(cells["C"]), 4), round(float(cells["D"]), 4)]
        except ValueError:
            continue  # header row
        out[cells["B"].strip().upper()].append(point)
    return {k: sorted(v) for k, v in out.items()}


def drop_droops(points: list[list[float]]) -> list[list[float]]:
    """Drop every point whose Vmin is below an earlier (lower-frequency) point, so the curve never droops.
    Points after a frequency gap above 0.5 GHz (left over from a different, lower-voltage segment) are dropped too."""
    keep: list[list[float]] = []
    for p in sorted(points):
        if keep and p[0] - keep[-1][0] > 0.5:
            break
        if not keep or p[1] >= keep[-1][1]:
            keep.append(p)
    return keep


def read_presi_vf_blocks(path: Path) -> dict[str, list[list[float]]]:
    """PreSi VF model of the combined workbook, sheet 'VF Curve data': one block per clock ("Clkd Name <clk> ..." line, then a
    'Vsense | Freq | Vccmin' header, then rows).  Vmin = Vsense (column A), frequency in GHz = column B."""
    out: dict[str, list[list[float]]] = {}
    token, collecting = None, False
    for cells in read_xlsx_rows(path, PRESI_WB_VF_SHEET):
        a, b = cells.get("A", "").strip(), cells.get("B", "").strip()
        m = re.match(r"Clkd Name\s+(\S+)", a, re.IGNORECASE)
        if m:
            token, collecting = PRESI_CLK_TO_TOKEN.get(m[1].lower()), False
            continue
        if a.lower() == "vsense":
            collecting = token is not None and token not in out
            if collecting:
                out[token] = []
            continue
        if not collecting:
            continue
        if not a and not b:
            continue  # blank row inside / after the block (the GT block is shorter than the others)
        try:
            out[token].append([round(float(b), 4), round(float(a), 4)])
        except ValueError:
            collecting = False  # next block's 'Process Name' line
    return {k: sorted(v) for k, v in out.items()}


def discover_presi_models() -> list[dict]:
    """Every PreSi model on disk, newest week first.

    - combined workbook ('...PARAMETRIC_DATA_<yy>WW<ww>.xlsx' in the PreSi Parameters folder): VF curves from its 'VF Curve data'
      sheet and SICC targets from its 'Parametric_Dashboard' sheet;
    - legacy pair: 'VF PreSi WWnn model.xlsx' (PreSi models folder) + the '...PreSi_WWnn_SICC...csv' of the same week.
    Excel lock files are ignored; a workbook wins over a legacy pair of the same week."""
    found: dict[str, dict] = {}
    # The owner-supplied workbook lives in the root model folder. Prefer it over a
    # same-week copy in PreSi Parameters; the two can have identical names but different contents.
    for folder in (PRESI_MODELS_DIR, PRESI_PARAMS_DIR):
        for p in folder.glob("*.xlsx"):
            m = PRESI_WB_RX.search(p.name)
            if p.name.startswith("~$") or not m:
                continue
            wid = m[1].upper()
            existing = found.get(wid)
            if existing is None or (existing["vf"].parent == p.parent and p.stat().st_mtime > existing["mtime"]):
                found[wid] = {"id": wid, "kind": "workbook", "vf": p, "sicc": p, "mtime": p.stat().st_mtime}
    for p in PRESI_MODELS_DIR.glob("*.xlsx"):
        m = PRESI_LEGACY_VF_RX.search(p.name)
        if p.name.startswith("~$") or not m or m[1].upper() in found:
            continue
        wid = m[1].upper()
        csvs = [c for c in PRESI_PARAMS_DIR.glob("*.csv") if (cm := PRESI_LEGACY_SICC_RX.search(c.name)) and cm[1].upper() == wid]
        found[wid] = {"id": wid, "kind": "legacy", "vf": p, "sicc": max(csvs, key=lambda c: c.stat().st_mtime) if csvs else None}
    for m in found.values():
        m["name"] = f"NVLAX PreSi {m['id']}"
    return sorted(found.values(), key=lambda m: -int(m["id"][2:]))


def load_presi_model(m: dict) -> dict:
    """Read one discovered model: {'vf': {token: [[GHz, V]]}, 'rows': {SICC row: {v1, v2}}, 'col': model column, ...}.
    A missing SICC file / sheet keeps the VF curves and leaves the SICC targets empty."""
    out = {**m, "rows": {}, "rowNotes": read_presi_sicc_supplement_notes(PRESI_SUPPLEMENT_PATH),
           "col": "", "sicc_error": "", "vf_file": m["vf"].name, "sicc_file": m["sicc"].name if m["sicc"] else None}
    if m["kind"] == "workbook":
        out["vf"] = read_presi_vf_blocks(m["vf"])
        sheet = PRESI_WB_SICC_SHEET
    else:
        out["vf"] = read_presi_vf(m["vf"])
        sheet = None
    if not out["vf"]:
        raise ValueError("no VF curves found")
    if m["sicc"] is None:
        out["sicc_error"] = "no SICC / CDYN file for this week"
        return out
    try:
        rows, col = read_presi_sicc(m["sicc"], sheet)
        out["rows"] = {PRESI_ROW_RENAME.get(k, k): v for k, v in rows.items()} if m["kind"] == "workbook" else rows
        out["col"] = col
    except Exception as exc:  # SICC part optional
        out["sicc_error"] = f"{type(exc).__name__}: {exc}"
    return out


def resolve_upm(pu: str, header: set[str]):
    """Return (rule-with-column or None, note)."""
    rule = UPM_RULES.get(pu)
    if rule is None:
        return None, f"no UPM rule defined for {pu}"
    hits = [c for c in rule["candidates"] if c in header]
    if len(hits) == 1:
        return {**rule, "col": hits[0]}, ""
    suffix = "SORT_U1." + pu.replace("U1PU", "U")
    near = sorted(c for c in header if "UPM" in c.upper() and c.endswith(suffix) and "950" in c.upper())
    note = f"expected UPM column not in CSV ({rule['candidates'][0]})"
    if near:
        note += "; candidates NOT used: " + "; ".join(near[:6])
    return None, note


TPCHAR_COLS = ["tp", "tp_key_s", "release_date", "built_date", "milestone", "stepping", "fuse_folder", "atlas_milestone",
               "atlas_date", "weeks_release_to_atlas", "milestone_near", "milestone_conflict", "changes_summary"]


def load_tp_characterization(path: Path) -> dict:
    """TP characterization table (build_tp_characterization.py) embedded as the 'TP characterization' tab."""
    if not path.is_file():
        return {"rows": [], "source": str(path), "modified": "", "missing": True}
    t = pd.read_csv(path, dtype=str).fillna("")
    for c in TPCHAR_COLS:
        if c not in t:
            t[c] = ""
    t = t.sort_values("release_date")[TPCHAR_COLS]
    return {"rows": t.to_dict("records"), "source": str(path), "missing": False,
            "modified": dt.datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")}


def load_report_template(path: Path) -> str:
    """Reject incomplete templates before spending time processing the input data."""
    text = path.read_text(encoding="utf-8")
    required = {
        "/*__DATA__*/null": 1,
        "/*__SHARED__*/null": 1,
        "/*__BUILD__*/null": 1,
        "/*__PPT_BEGIN__*/": 2,
        "/*__PPT_END__*/": 2,
        "<!--__PPT_BEGIN__-->": 1,
        "<!--__PPT_END__-->": 1,
        "function boxStrip(": 1,
        "function renderStamp(": 1,
        "function renderDts(": 1,
        "function renderTracking(": 1,
    }
    invalid = [f"{marker} (expected {count}, found {text.count(marker)})"
               for marker, count in required.items() if text.count(marker) != count]
    if invalid:
        raise SystemExit(f"Invalid or incomplete report template {path}: " + "; ".join(invalid))
    return text


def parse_args_and_paths():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--tp-characterization", default=str(WEEKLY_DIR / "TP_characterization.csv"),
                    help="TP_characterization.csv for the 'TP characterization' tab (tab shows a notice when the file is missing).")
    ap.add_argument("--input-csv", default="", help="Merged weekly CSV. Default: latest Vmin_YYYYMMDD.csv in the weekly folder.")
    ap.add_argument("--input-parquet", default="", help="Parquet store root (see weekly_parquet_store.py); all TPs in the store are reported. Overrides --input-csv.")
    ap.add_argument("--max-units", type=int, default=DEFAULT_MAX_UNITS,
                    help="Cap on units whose individual points are drawn in the per-unit scatter / strip plots (fair share per program, deterministic sample). "
                         "Every statistic, fit, median, percentile, count and table uses ALL units whatever this cap is. 0 = draw every unit.")
    ap.add_argument("--output-dir", default="", help="Default: <input stem>_parametric_tabs next to the CSV (Parquet: <store>/reports/...).")
    ap.add_argument("--label", default="", help="Parquet input only: artifact name stem (default Vmin_ALL_<date>); the report is <label>_parametric_tabs.html.")
    ap.add_argument("--program", default="", help="Optional exact program name filter (validation).")
    ap.add_argument("--pool-programs", default="", help="Comma-separated exact program names to treat as one cohort; source program values remain unchanged for sidecar matching.")
    ap.add_argument("--pool-name", default="", help="Display name for --pool-programs (default: 'Pooled program cohort').")
    ap.add_argument("--cohort-metadata", default="", help="Optional JSON with programLabel, cohortTag and groups mapping cohort names to Class TP names for the Overview.")
    ap.add_argument("--unit-counts", default="",
                    help=f"{UNIT_COUNTS_NAME} written by the pull (all units per program/lot incl. Bin 14 and other bins). "
                         "Default: next to the input CSV, else the weekly folder; the Overview omits the all-units columns when absent.")
    ap.add_argument("--official-tps", default="", help="Comma list of extra official TP tokens, e.g. 25G00,25H00.")
    ap.add_argument("--template", default=str(TEMPLATE_PATH), help="HTML template to use for this build.")
    args = ap.parse_args()
    if args.pool_programs and args.program:
        ap.error("--program and --pool-programs cannot be used together")
    load_report_template(Path(args.template))

    OFFICIAL_TP_TOKENS.update(t.strip().upper() for t in args.official_tps.split(",") if t.strip())

    if args.input_parquet:
        input_csv = Path(args.input_parquet) / (args.label or f"Vmin_ALL_{dt.date.today():%Y%m%d}")  # label only; no such file
        default_out = Path(args.input_parquet) / "reports" / f"{input_csv.name}_parametric_tabs"
    elif args.input_csv:
        input_csv = Path(args.input_csv)
        default_out = input_csv.parent / f"{input_csv.stem}_parametric_tabs"
    else:
        found = sorted(WEEKLY_DIR.glob("Vmin_[0-9]" * 1 + "*.csv"))
        found = [p for p in found if re.fullmatch(r"Vmin_\d{8}\.csv", p.name)]
        if not found:
            raise SystemExit(f"No Vmin_YYYYMMDD.csv found in {WEEKLY_DIR}")
        input_csv = found[-1]
        default_out = input_csv.parent / f"{input_csv.stem}_parametric_tabs"
    out_dir = Path(args.output_dir) if args.output_dir else default_out
    out_dir.mkdir(parents=True, exist_ok=True)
    return args, input_csv, out_dir


def discover(header: list[str]) -> SimpleNamespace:
    """Parse the column names: which columns are charted, UPM resolution, unmapped tokens, and the minimal column set (`usecols`)
    the report needs.  Shared with the Parquet ingest so the stored columns always match what the report reads."""
    hset = set(header)
    prog_col = first_existing(PROGRAM_COL_CANDIDATES, hset)
    vid_col = first_existing(VID_COL_CANDIDATES, hset)
    lot_col = first_existing(LOT_COL_CANDIDATES, hset)
    if not (prog_col and vid_col):
        raise SystemExit("Program-name / Visual-ID column not found.")

    unmapped: list[dict] = []
    vmin_cols = []  # (col, pu, dom_token, freq, core)
    vmin_orig = 0
    vmin_other = []
    for c in header:
        if "UPSVFPASSFLOW" not in c:
            continue
        m = VMIN_RX.search(c)
        if m:
            vmin_cols.append((c, m["pu"], m["dom"].upper(), float(m["f"]), int(m["core"])))
        elif c.endswith("_Original"):
            vmin_orig += 1
        else:
            vmin_other.append(c)
    n_vmin_all = len(vmin_cols)
    vmin_cols = [t for t in vmin_cols if t[2] not in EXCLUDED_DOMAINS]
    excluded_cols = n_vmin_all - len(vmin_cols)
    if vmin_orig:
        unmapped.append({"family": "Vmin", "token": "UPSVFPASSFLOW_*_CLASSHOT_Original", "count": vmin_orig,
                         "reason": "packed raw string (by design not parsed)", "examples": ""})
    if vmin_other:
        unmapped.append({"family": "Vmin", "token": "UPSVFPASSFLOW_* (unparsed)", "count": len(vmin_other),
                         "reason": "name does not match the Vmin pattern", "examples": "; ".join(vmin_other[:3])})

    dts_cols = [(c, DTS_RX.match(c)) for c in header if c.startswith("ILAS_") and c.endswith("_MaxDTS_C")]
    ilas_cols = []
    bad_ilas = []
    for c in header:
        if c.startswith("ILAS_") and c.endswith("_Vmin"):
            m = ILAS_VMIN_RX.match(c)
            if not m:
                bad_ilas.append(c)
            elif not re.match(r"(%s)\d*$" % "|".join(EXCLUDED_DOMAINS), m["Domain"].upper()):
                ilas_cols.append((c, m))
    if bad_ilas:
        unmapped.append({"family": "Limiter", "token": "ILAS_*_Vmin (unparsed)", "count": len(bad_ilas),
                         "reason": "name does not match the ILAS pattern; not used by Module Pareto / Limiting Pattern / Flow Matrix",
                         "examples": "; ".join(bad_ilas[:3])})
    bin_col = first_existing(BIN_COL_CANDIDATES, hset)
    func_col = first_existing(FUNC_BIN_COL_CANDIDATES, hset)
    flag_col = BIN14_FLAG_COL if BIN14_FLAG_COL in hset else None
    bad_dts = [c for c, m in dts_cols if m is None]
    dts_cols = [(c, m) for c, m in dts_cols if m]
    n_dts_all = len(dts_cols)
    dts_cols = [(c, m) for c, m in dts_cols if not re.match(r"(%s)\d*$" % "|".join(EXCLUDED_DOMAINS), m["Domain"].upper())]
    excluded_cols += n_dts_all - len(dts_cols)
    if excluded_cols:
        unmapped.append({"family": "All", "token": ", ".join(sorted(EXCLUDED_DOMAINS)), "count": excluded_cols,
                         "reason": "domain not analysed by design (SADPU is the relevant domain)", "examples": ""})
    if bad_dts:
        unmapped.append({"family": "DTS", "token": "ILAS_*_MaxDTS_C (unparsed)", "count": len(bad_dts),
                         "reason": "name does not match the DTS pattern", "examples": "; ".join(bad_dts[:3])})

    sicc_atref = []  # (col, token, measure)
    sicc_atref_legacy = []  # old VA-NA-SUMMARY-RESULTS[...] names; only used when no new-style column exists for the same series
    sicc_raw = []    # (col, pu, token, v)
    sicc_sort = 0
    sicc_other = []
    for c in header:
        if "SICC" not in c.upper():
            continue
        m = SICC_ATREF_NEW_RX.match(c)
        if m:
            sicc_atref.append((c, m["dom"].upper(), m["m"].lower() + "_at_ref"))
            continue
        m = SICC_ATREF_RX.match(c)
        if m:
            sicc_atref_legacy.append((c, m["dom"].upper(), m["m"].lower() + "_at_ref"))
            continue
        m = SICC_RAW_RX.search(c)
        if m:
            if m["field"] == "Value":
                sicc_raw.append((c, m["pu"], m["dom"].upper(), int(m["v"])))
            continue  # Voltage / Temperature companions are not charted
        if "PTH_POWER" in c or "PC_SORT" in c or "SORT_U1" in c:
            sicc_sort += 1
        else:
            sicc_other.append(c)
    _new_series = {(t, m) for _, t, m in sicc_atref}
    sicc_atref += [x for x in sicc_atref_legacy if (x[1], x[2]) not in _new_series]
    if sicc_sort:
        unmapped.append({"family": "SICC", "token": "PTH_POWER*::...SICC... (raw SORT)", "count": sicc_sort,
                         "reason": "SORT-side raw SICC is not charted in this version", "examples": ""})
    if sicc_other:
        unmapped.append({"family": "SICC", "token": "SICC* (other)", "count": len(sicc_other),
                         "reason": "name does not match a known SICC pattern", "examples": "; ".join(sicc_other[:3])})

    # UPM resolution per PU group in use
    used_pus = sorted({p for _, p, *_ in vmin_cols} | {p for _, p, *_ in sicc_raw} |
                      {FAMILY_TO_PU[sicc_family(t)] for _, t, _ in sicc_atref if sicc_family(t) in FAMILY_TO_PU})
    upm_info: dict[str, dict | None] = {}
    upm_status = []
    for pu in used_pus:
        rule, note = resolve_upm(pu, hset)
        upm_info[pu] = rule
        upm_status.append({"pu": pu, "die": UPM_RULES.get(pu, {}).get("die", "?"),
                           "column": rule["col"] if rule else None, "available": bool(rule), "note": note})
        if not rule:
            unmapped.append({"family": "UPM", "token": f"{pu} UPM", "count": 1,
                             "reason": "UPM unavailable -> Vmin uses 'Median-based; UPM unavailable', SICC has no UPM fit. " + note,
                             "examples": ""})
        elif UPM_RULES[pu].get("alt_note"):
            unmapped.append({"family": "UPM", "token": rule["col"], "count": 1, "reason": UPM_RULES[pu]["alt_note"], "examples": ""})

    # ------------------------------------------------------------------ load
    usecols = {vid_col, prog_col}
    if lot_col:
        usecols.add(lot_col)
    usecols.update(c for c, *_ in vmin_cols)
    usecols.update(c for c, *_ in sicc_atref)
    usecols.update(c for c, *_ in sicc_raw)
    usecols.update(rule["col"] for rule in upm_info.values() if rule)
    usecols.update(c for c in header if tracking_table.TRACKING_COL_RX.match(c))   # system / tester CDYN @ref, FV_MODEL (tracking table)
    for c in (bin_col, func_col, flag_col):
        if c:
            usecols.add(c)
    for c, _ in ilas_cols:
        usecols.add(c)
        for suffix in ("_Setter", "_LP"):
            sib = c[: -len("_Vmin")] + suffix
            if sib in hset:
                usecols.add(sib)
    for c, _ in dts_cols:
        usecols.add(c)
        for suffix in ("_Setter", "_LP"):
            sib = c.replace("_MaxDTS_C", suffix)
            if sib in hset:
                usecols.add(sib)
    return SimpleNamespace(**locals())


def main() -> int:
    args, input_csv, out_dir = parse_args_and_paths()
    dts_helpers = load_dts_helpers()
    use_parquet = bool(args.input_parquet)

    # ------------------------------------------------------------------ discovery + load
    if use_parquet:
        pq_parts = parquet_parts(Path(args.input_parquet))
        header = parquet_header(pq_parts)
    else:
        header = read_header(input_csv)
    d = discover(header)
    hset, prog_col, vid_col, lot_col, bin_col = d.hset, d.prog_col, d.vid_col, d.lot_col, d.bin_col
    func_col, flag_col = d.func_col, d.flag_col
    unmapped, vmin_cols, ilas_cols, dts_cols = d.unmapped, d.vmin_cols, d.ilas_cols, d.dts_cols
    sicc_atref, sicc_raw, upm_info, upm_status = d.sicc_atref, d.sicc_raw, d.upm_info, d.upm_status
    if use_parquet:
        df = load_parquet(pq_parts, d.usecols)
        unmapped.extend(parquet_manifest_unmapped(Path(args.input_parquet), unmapped))
    else:
        text_cols = {c: str for c in d.usecols if c.endswith(("_Setter", "_LP"))}  # keep leading zeros of LP / setter tokens
        df = pd.read_csv(input_csv, usecols=sorted(d.usecols), dtype=text_cols, low_memory=False)
    total_rows = len(df)
    df[prog_col] = df[prog_col].fillna("").astype(str).str.strip()
    df = df[(df[prog_col] != "") & (df[prog_col].str.lower() != "nan")]
    if args.program:
        df = df[df[prog_col].str.upper() == args.program.strip().upper()]
    pool_names = [name.strip() for name in args.pool_programs.split(",") if name.strip()]
    if pool_names:
        if len(pool_names) < 2 or len(set(pool_names)) != len(pool_names):
            raise SystemExit("--pool-programs requires at least two unique exact program names.")
        missing_pool = sorted(set(pool_names) - set(df[prog_col].unique()))
        if missing_pool:
            raise SystemExit("Pooled program(s) not found in the input: " + ", ".join(missing_pool))
        df = df[df[prog_col].isin(pool_names)]
    df = df.reset_index(drop=True)
    # Bin 14 units: every plotted distribution keeps them (red asterisks), but they are removed from `df`, so no statistic,
    # fit, UPM median / outlier window, limiter or flow count below ever sees them.
    is14 = bin14_mask(df, bin_col, func_col, flag_col)
    df14 = df[is14].reset_index(drop=True)
    df = df[~is14].reset_index(drop=True)
    if df.empty:
        raise SystemExit("No rows left after program filtering.")
    n = len(df)

    prog_counts = df[prog_col].value_counts()
    if pool_names:
        pool_label = args.pool_name.strip() or "Pooled program cohort"
        programs = [{"name": pool_label, "units": int(prog_counts.sum()), "tag": "pooled", "cross": False,
                     "sourcePrograms": pool_names}]
        pidx = {name: 0 for name in pool_names}
    else:
        # NVLAX programs first, in TP release order (C, D00, D10, E, F, G, H, ...); then each cross-product family, also in release order
        order = sorted(prog_counts.index, key=lambda p: (CROSS_PRODUCT_ORDER.get(tp_tag(p), 0), tp_release_key(p)))
        programs = [{"name": p, "units": int(prog_counts[p]), "tag": tp_tag(p), "cross": tp_tag(p) in CROSS_PRODUCT_ORDER} for p in order]
        pidx = {p["name"]: i for i, p in enumerate(programs)}
    cohort_metadata = {}
    if args.cohort_metadata:
        try:
            cohort_metadata = json.loads(Path(args.cohort_metadata).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SystemExit(f"Could not read cohort metadata {args.cohort_metadata}: {exc}") from exc
        if not isinstance(cohort_metadata, dict) or not isinstance(cohort_metadata.get("groups", {}), dict):
            raise SystemExit("Cohort metadata must be an object with a 'groups' mapping.")
        groups = cohort_metadata.get("groups", {})
        unknown_groups = sorted(set(groups) - {p["name"] for p in programs})
        if unknown_groups:
            raise SystemExit("Cohort metadata names do not match report cohorts: " + ", ".join(unknown_groups))
        for program in programs:
            class_tps = groups.get(program["name"], [])
            if not isinstance(class_tps, list) or not all(isinstance(tp, str) for tp in class_tps):
                raise SystemExit(f"Class TP names for {program['name']} must be a list of strings.")
            program["classTps"] = sorted({tp.strip() for tp in class_tps if tp.strip()})
            if cohort_metadata.get("cohortTag"):
                program["tag"] = str(cohort_metadata["cohortTag"])
    prog_of_row = df[prog_col].map(pidx).to_numpy()
    selections = ["ALL"] + [str(i) for i in range(len(programs))]

    # Bin 14 rows: only programs that also have analysed units can be shown (the program selector is built from `df`)
    df14 = df14[df14[prog_col].isin(pidx)].reset_index(drop=True)
    n14 = len(df14)
    prog14 = df14[prog_col].map(pidx).to_numpy(dtype=int) if n14 else np.zeros(0, dtype=int)
    for i, p in enumerate(programs):
        p["bin14"] = int((prog14 == i).sum())

    def sel_mask(sel: str) -> np.ndarray:
        return np.ones(n, dtype=bool) if sel == "ALL" else prog_of_row == int(sel)

    # UPM series (normalised, outlier-filtered over full population)
    upm_series: dict[str, dict] = {}
    for pu, rule in upm_info.items():
        if not rule:
            continue
        raw = finite(df[rule["col"]])
        x = raw / rule["divisor"] if rule["divisor"] else raw
        ok = np.isfinite(x)
        med, sd = (float(np.median(x[ok])), float(np.std(x[ok]))) if ok.any() else (float("nan"), float("nan"))
        lo, hi = med - UPM_SIGMA * sd, med + UPM_SIGMA * sd
        keep = ok & (x >= lo) & (x <= hi)
        upm_series[pu] = {"x": np.where(keep, x, np.nan), "xall": np.where(ok, x, np.nan), "col": rule["col"], "target": rule["target"],
                          "lo": lo, "hi": hi, "excluded": int(ok.sum() - keep.sum()), "valid": int(ok.sum())}

    # Every statistic, fit, median, percentile, count and table below is computed on ALL units.  Only the individual points drawn in
    # the scatter / strip plots are a deterministic fair-share sample when the population exceeds --max-units (`plot_rows`); the
    # page states "plot shows k of N" next to those graphs.
    for p in programs:
        p["shown"] = p["units"]
    plot_rows = np.ones(n, dtype=bool)
    if args.max_units and n > args.max_units:
        quota = fair_share_quota({p["name"]: p["units"] for p in programs}, args.max_units)
        plot_rows = sample_mask(df, vid_col, lot_col, prog_col, quota)
        for i, p in enumerate(programs):
            p["shown"] = int((plot_rows & (prog_of_row == i)).sum())

    # Visual ID per plotted unit: one shared table, points carry an integer index into it (hover in the Vmin / SICC scatter plots);
    # units that are not plotted have index -1.
    uid_of_row = np.full(n, -1, dtype=int)
    codes, uid_table = pd.factorize(df[vid_col].astype(str).str.strip()[plot_rows])
    uid_of_row[plot_rows] = codes
    uid_list = [str(v) for v in uid_table]
    # Bin 14 units get their own table entries after the analysed units (hover shows the Visual ID)
    uid14_of_row, uid14_table = pd.factorize(df14[vid_col].astype(str).str.strip()) if n14 else (np.zeros(0, dtype=int), [])
    uid14_of_row = np.asarray(uid14_of_row, dtype=int) + len(uid_list)
    uid_list += [str(v) for v in uid14_table]
    bin14_units = sorted({str(v) for v in uid14_table})

    def upm_x14(pu):
        """Normalised UPM of the Bin 14 rows (no outlier window: they are shown, not analysed)."""
        rule = upm_info.get(pu) if pu else None
        if not rule or not n14:
            return None
        raw = finite(df14[rule["col"]])
        return raw / rule["divisor"] if rule["divisor"] else raw

    # ------------------------------------------------------------------ Vmin
    dom_display = {}
    vmin_groups: dict[str, dict] = defaultdict(lambda: {"pu": None, "tokens": set(), "series": defaultdict(list)})
    for col, pu, tok, freq, core in vmin_cols:
        disp = dts_helpers.resolve_domain_name(tok)
        g = vmin_groups[disp]
        if g["pu"] not in (None, pu):
            unmapped.append({"family": "Vmin", "token": f"{disp}", "count": 1,
                             "reason": f"domain spans multiple PU groups ({g['pu']}, {pu}); using first", "examples": col})
            continue
        g["pu"] = pu
        g["tokens"].add(tok)
        g["series"][(freq, core)].append(col)

    vmin_json = {}
    vmin_rows = []
    full_store: dict[str, dict] = {"vmin": {}, "sicc": {}, "dts": {}, "upm": {}}   # every unit, for the detectors / tracking table (not serialised)
    no_presi: dict[str, list[str]] = defaultdict(list)
    presi_models: list[dict] = []
    for pm_found in discover_presi_models():
        try:
            presi_models.append(load_presi_model(pm_found))
        except Exception as exc:  # one broken model must not hide the others
            unmapped.append({"family": "Vmin", "token": "PreSi VF model", "count": 1,
                             "reason": f"{pm_found['name']} not loaded ({type(exc).__name__}: {exc}); not selectable in the page", "examples": ""})
    if not presi_models:
        unmapped.append({"family": "Vmin", "token": "PreSi VF model", "count": 1,
                         "reason": f"no PreSi model found in {PRESI_PARAMS_DIR}; no PreSi line on the VF curve", "examples": ""})
    for pm in presi_models:
        if pm["sicc_error"]:
            unmapped.append({"family": "SICC", "token": "PreSi SICC targets", "count": 1,
                             "reason": f"{pm['name']}: SICC targets not loaded ({pm['sicc_error']}); table has no PreSi target for it", "examples": ""})
    presi_default = presi_models[0]["id"] if presi_models else ""  # newest week
    presi_model_name = presi_models[0]["name"] if presi_models else ""
    for disp in sorted(vmin_groups):
        g = vmin_groups[disp]
        pu = g["pu"]
        up = upm_series.get(pu)
        rule = UPM_RULES.get(pu, {})
        freqs = sorted({f for f, _ in g["series"]})
        cores = sorted({c for _, c in g["series"]})
        dom = {"pu": pu, "die": rule.get("die", "?"), "tokens": sorted(g["tokens"]),
               "upm": up["col"] if up else None, "target": rule.get("target"),
               "freqs": freqs, "cores": cores, "pts": {}, "b14": {}, "st": {}, "hs": {"k": "lin", "s": VMIN_SCALE}}
        full_store["vmin"][disp] = {}
        x14 = upm_x14(pu) if up else None
        for (freq, core), cols in sorted(g["series"].items()):
            y = np.full(n, np.nan)
            for c in cols:
                v = finite(df[c])
                y = np.where(np.isfinite(y), y, v)
           
            y = np.where((y > VMIN_VALID[0]) & (y < VMIN_VALID[1]), y, np.nan)
            ok_y = np.isfinite(y)                      # every unit with a valid Vmin: counts, medians, percentiles
            xw = up["x"] if up else None               # UPM inside the +-3 sigma window (NaN outside): fits only
            ok_fit = ok_y & np.isfinite(xw) if up else np.zeros(n, dtype=bool)
            ok_plot = (ok_fit if up else ok_y) & plot_rows
            if n14:
                y14 = np.full(n14, np.nan)
                for c in cols:
                    y14 = np.where(np.isfinite(y14), y14, finite(df14[c]))
                y14 = np.where((y14 > VMIN_VALID[0]) & (y14 < VMIN_VALID[1]), y14, np.nan)
                ok14 = np.isfinite(y14) & (np.isfinite(x14) if x14 is not None else True)
                if ok14.any():
                    dom["b14"][f"{freq}|{core}"] = [[r(x14[i], 5) if x14 is not None else None, r(y14[i], 4), int(prog14[i]), int(uid14_of_row[i])]
                                                    for i in np.where(ok14)[0]]
            key = f"{freq}|{core}"
            dom["pts"][key] = [
                [r(up["x"][i], 5) if up else None, r(y[i], 4), int(prog_of_row[i]), int(uid_of_row[i])] for i in np.where(ok_plot)[0]
            ]
            if not ok_y.any():
                continue
            yv, pv = y[ok_y], prog_of_row[ok_y]
            xv = xw[ok_y] if up else None
            blocks = exact_stats.blocks_by_prog(yv, pv, kind="lin", scale=VMIN_SCALE, x=xv, fy=yv if up else None, exact_q=True)
            dom["st"][key] = blocks
            full_store["vmin"][disp][key] = (xv.astype(np.float32) if up else np.full(yv.size, np.nan, dtype=np.float32),
                                             yv.astype(np.float32), pv.astype(np.int16))
            all_med = float(np.median(yv))
            for sel in selections:
                bl = list(blocks.values()) if sel == "ALL" else [blocks.get(sel)]
                bl = [b for b in bl if b]
                if not bl:
                    continue
                pooled = exact_stats.Pooled(bl, "lin", VMIN_SCALE, with_hist=False)
                med = all_med if sel == "ALL" else bl[0]["q"][1]
                row = {"n": pooled.n}
                fit = pooled.fit(MIN_FIT_POINTS) if up else None
                if fit:
                    a, b, r2, x_lo, x_hi = fit
                    weak = bool(np.isfinite(r2) and r2 < WEAK_R2)
                    row.update(slope=r(a, 5), icpt=r(b, 5), r2=r(r2, 4),
                               v=r(med, 4) if weak else r(a * up["target"] + b, 4),
                               meth=f"Median (weak R2 < {WEAK_R2:g})" if weak else "UPM fit",
                               extrap=False if weak else bool(up["target"] < x_lo or up["target"] > x_hi))
                else:
                    row.update(slope=None, icpt=None, r2=None, v=r(med, 4),
                               meth="Median-based; UPM unavailable" if not up else "Median-based; too few points for UPM fit",
                               extrap=False)
                vmin_rows.append({"Selection": "ALL" if sel == "ALL" else programs[int(sel)]["name"], "Domain": disp, "PU": pu,
                                  "FreqGHz": freq, "Core": core, "N": pooled.n, "NFit": pooled.nf, "Slope": row["slope"], "Intercept": row["icpt"],
                                  "R2": row["r2"], "VminAtTarget": row["v"], "Method": row["meth"], "Extrapolated": row["extrap"],
                                  "UPMColumn": dom["upm"] or "", "Target": dom["target"]})
        dom["presiBy"] = {}
        for pm in presi_models:
            for tok in sorted(g["tokens"]):
                pre = POSTSI_TO_PRESI.get(tok)
                if pre and pm["vf"].get(pre):
                    dom["presiBy"][pm["id"]] = {"pts": drop_droops(pm["vf"][pre]) if pre == "GT" else pm["vf"][pre], "token": pre}
                    break
            else:
                no_presi[pm["id"]].append(disp)
        if presi_default in dom["presiBy"]:  # default model, also under the keys older readers use
            dom["presi"], dom["presiToken"] = dom["presiBy"][presi_default]["pts"], dom["presiBy"][presi_default]["token"]
        vmin_json[disp] = dom

    # ------------------------------------------------------------------ SICC
    sicc_json = {"measures": {}, "series": {}}
    sicc_rows = []
    series_defs = []  # (key, token, measure, col, pu)
    for col, tok, meas in sicc_atref:
        fam = sicc_family(tok)
        pu = FAMILY_TO_PU.get(fam)
        series_defs.append((col, tok, meas, pu))
    for col, pu, tok, v in sicc_raw:
        series_defs.append((col, tok, f"raw_V{v}", pu))
    labels = {"system_at_ref": "SICC system at ref", "tester_at_ref": "SICC tester at ref"}
    for _, _, meas, _ in series_defs:
        labels.setdefault(meas, f"SICC raw class {meas.split('_')[1]} (Value)")
    sicc_json["measures"] = {k: labels[k] for k in sorted({m for _, _, m, _ in series_defs})}
    empty_sicc: list[str] = []
    no_upm_rule: dict[str, list[str]] = {}
    def build_sicc_entry(label, meas, fam, pu, y, up_x, prow, urow, xall=None):
        """y / up_x / prow / urow cover EVERY unit with a valid value (up_x: UPM inside the sigma window, NaN outside, or None without a
        UPM rule); urow = Visual ID table index of the plotted units, -1 for units that are not drawn."""
        up = upm_series.get(pu) if pu else None
        target = up["target"] if up else None
        drawn = np.flatnonzero(urow >= 0)
        entry = {"token": label, "measure": meas, "family": fam, "pu": pu, "upm": bool(up), "target": target,
                 "d": [[r(y[i], 5), int(prow[i]), r(up_x[i], 5) if up_x is not None and np.isfinite(up_x[i]) else None, int(urow[i])]
                       for i in drawn],
                 "hs": {"k": "log", "s": SICC_LOG_SCALE}}
        blocks = exact_stats.blocks_by_prog(y, prow, kind="log", scale=SICC_LOG_SCALE, x=up_x, fy=np.log(y) if up_x is not None else None,
                                            exact_q=True)
        entry["st"] = blocks
        full_store["sicc"][f"{meas}|{label}"] = (y.astype(np.float32), prow.astype(np.int16),
                                                 up_x.astype(np.float32) if up_x is not None else np.full(y.size, np.nan, dtype=np.float32))
        full_store.setdefault("sicc_xall", {})[f"{meas}|{label}"] = (xall.astype(np.float32) if xall is not None
                                                                    else np.full(y.size, np.nan, dtype=np.float32))
        all_q = np.quantile(y, [0.05, 0.5, 0.95]) if y.size else None
        for sel in selections:
            bl = list(blocks.values()) if sel == "ALL" else [blocks.get(sel)]
            bl = [b for b in bl if b]
            if not bl:
                continue
            pooled = exact_stats.Pooled(bl, "log", SICC_LOG_SCALE, with_hist=False)
            q = all_q if sel == "ALL" else bl[0]["q"]
            stat = {"n": pooled.n, "nf": pooled.nf, "med": r(float(q[1]), 5), "p5": r(float(q[0]), 5), "p95": r(float(q[2]), 5)}
            fit = pooled.fit(MIN_FIT_POINTS) if up_x is not None else None
            if fit:
                a, b, r2, x_lo, x_hi = fit
                stat.update(a=r(a, 5), b=r(b, 5), r2=r(r2, 4), at=r(math.exp(a * target + b), 5),
                            extrap=bool(target < x_lo or target > x_hi))
            sicc_rows.append({"Selection": "ALL" if sel == "ALL" else programs[int(sel)]["name"], "Measure": meas, "Token": label,
                              "Family": fam, "PU": pu or "", "N": pooled.n, "NFit": pooled.nf, "Median": stat["med"], "P5": stat["p5"],
                              "P95": stat["p95"], "FitA": stat.get("a"), "FitB": stat.get("b"), "FitR2": stat.get("r2"),
                              "SICCAtUPMTarget": stat.get("at"), "Extrapolated": stat.get("extrap")})
        sicc_json["series"][f"{meas}|{label}"] = entry
        return entry

    pool_src: dict[tuple, list] = defaultdict(list)  # (deck domain, measure) -> [(y, x, prow)]
    for col, tok, meas, pu in series_defs:
        y = finite(df[col])
        y = np.where(y > 0, y, np.nan)
        up = upm_series.get(pu) if pu else None
        ok = np.isfinite(y)
        if not ok.any():
            empty_sicc.append(col)
            continue
        if pu is None:
            no_upm_rule.setdefault(sicc_family(tok), []).append(f"{tok}/{meas}")
        idx = np.where(ok)[0]
        ux = up["x"][idx] if up else None
        # the same raw token (e.g. CCF-V1) can also be measured in a second PU group (U1PU6); that column is not the family's
        # PU, so it gets its own series label instead of overwriting the main one (series are keyed by measure|label)
        main_pu = FAMILY_TO_PU.get(sicc_family(tok))
        label = tok if (main_pu is None or pu is None or pu == main_pu) else f"{tok} [{pu}]"
        entry_s = build_sicc_entry(label, meas, sicc_family(tok), pu, y[idx], ux, prog_of_row[idx], uid_of_row[idx],
                                   xall=up["xall"][idx] if up else None)
        b14_s = []
        if n14:
            y14 = np.where(finite(df14[col]) > 0, finite(df14[col]), np.nan)
            x14 = upm_x14(pu) if up else None
            ok14 = np.isfinite(y14) & (np.isfinite(x14) if x14 is not None else True)
            b14_s = [[r(y14[i], 5), int(prog14[i]), r(x14[i], 5) if x14 is not None else None, int(uid14_of_row[i])] for i in np.where(ok14)[0]]
        entry_s["b14"] = b14_s
        for dom_name, raw_rx, ref_rx, _, _ in SICC_TABLE_DOMAINS:
            rx = raw_rx if meas.startswith("raw_") else ref_rx
            if rx and ux is not None and re.fullmatch(rx, tok):
                pool_src[(dom_name, meas)].append((y[idx], ux, prog_of_row[idx], pu, tok, uid_of_row[idx], b14_s, up["xall"][idx]))

    # pooled series (Core / Atom) and the per-domain "raw / tester / system @ UPM target vs PreSi target" table
    pooled_label = {d[0]: d[3] for d in SICC_TABLE_DOMAINS if d[3]}
    deck_entry: dict[tuple, dict] = {}
    for (deck, meas), parts in pool_src.items():
        if deck in pooled_label and len(parts) > 1:
            deck_entry[(deck, meas)] = build_sicc_entry(
                pooled_label[deck], meas, sicc_family(parts[0][4]), parts[0][3], np.concatenate([p[0] for p in parts]),
                np.concatenate([p[1] for p in parts]), np.concatenate([p[2] for p in parts]), np.concatenate([p[5] for p in parts]),
                xall=np.concatenate([p[7] for p in parts]))
            deck_entry[(deck, meas)]["b14"] = [pt for p in parts for pt in p[6]]
        else:
            deck_entry[(deck, meas)] = sicc_json["series"][f"{meas}|{parts[0][4]}"]

    # PreSi SICC targets of every PreSi model (the page selects one): the model column (workbook 'typical' / newest NVL-AX column)
    sicc_json["presiSrc"], sicc_json["presiSrcBy"], sicc_json["presiRowsBy"] = None, {}, {}
    for pm in presi_models:
        if pm["sicc_error"]:
            continue
        sicc_json["presiSrcBy"][pm["id"]] = {"file": pm["sicc_file"], "column": pm["col"]}
        sicc_json["presiRowsBy"][pm["id"]] = [{"row": row, "alias": PRESI_ROW_ALIAS.get(row), "v1": vals["v1"], "v2": vals["v2"],
                               "note": pm.get("rowNotes", {}).get(row, "")}
                                              for row, vals in pm["rows"].items()]
    sicc_json["presiSrc"] = sicc_json["presiSrcBy"].get(presi_default)
    sicc_json["targetDefs"] = []
    for name, _, _, _, prow in SICC_TABLE_DOMAINS:
        keys = {m: f"{m}|{deck_entry[(name, m)]['token']}" for m in ("raw_V1", "tester_at_ref", "system_at_ref")
                if (name, m) in deck_entry}
        if not keys:
            continue
        by = {pm["id"]: ((pm["rows"].get(prow) or {}).get("v1") if prow else None) for pm in presi_models if not pm["sicc_error"]}
        notes_by = {pm["id"]: pm.get("rowNotes", {}).get(prow, "") for pm in presi_models if not pm["sicc_error"]}
        target = by.get(presi_default)
        sicc_json["targetDefs"].append({"domain": name, "presiRow": prow, "presi": target, "presiBy": by,
                                         "notesBy": notes_by, "keys": keys})
        for mid, val in by.items():
            if val is None:
                unmapped.append({"family": "SICC", "token": name, "count": 1,
                                 "reason": f"NVLAX PreSi {mid}: no PreSi SICC V1 target (no mapped row or empty value); excluded from the PreSi target table",
                                 "examples": prow or ""})
    sicc_json["presiRows"] = sicc_json["presiRowsBy"].get(presi_default, [])
    # capability quadrants over EVERY unit with a UPM reading and a SICC value: qd[domain][PreSi model][program] = counts of
    # [UPM >= target & SICC <= PreSi, UPM >= target & SICC > PreSi, UPM < target & SICC <= PreSi, UPM < target & SICC > PreSi]
    for td in sicc_json["targetDefs"]:
        for skey in td["keys"].values():
            ent = sicc_json["series"][skey]
            if not ent["upm"] or ent["target"] is None:
                continue
            y_q, p_q, _ = full_store["sicc"][skey]
            xa_q = full_store["sicc_xall"][skey]
            okq = np.isfinite(xa_q) & (y_q > 0)
            for mid, val in td["presiBy"].items():
                if val is None:
                    continue
                code = np.where(xa_q[okq] >= ent["target"], 0, 2) + np.where(y_q[okq] <= val, 0, 1)
                per = {}
                for pi, pos in exact_stats.group_index(p_q[okq]):
                    per[str(pi)] = np.bincount(code[pos], minlength=4).tolist()
                ent.setdefault("qd", {}).setdefault(td["domain"], {})[mid] = per

    # S2T multiplier: System at ref / Tester at ref per unit, summarised per at-ref domain and test program
    s2t_cols: dict[str, dict[str, str]] = defaultdict(dict)
    for col, tok, meas in sicc_atref:
        s2t_cols[tok][meas] = col
    s2t_rows = []
    for tok in sorted(s2t_cols):
        cols = s2t_cols[tok]
        if "system_at_ref" not in cols or "tester_at_ref" not in cols:
            continue
        sys_v, tst_v = finite(df[cols["system_at_ref"]]), finite(df[cols["tester_at_ref"]])
        ok_s2t = np.isfinite(sys_v) & np.isfinite(tst_v) & (sys_v > 0) & (tst_v > 0)
        iv = np.flatnonzero(ok_s2t)
        ratio_all, prog_v = sys_v[iv] / tst_v[iv], prog_of_row[iv]
        for pi, pos in exact_stats.group_index(prog_v[okq]):
            ratio = ratio_all[pos]
            med, lo, hi = float(np.median(ratio)), float(ratio.min()), float(ratio.max())
            s2t_rows.append({"d": tok, "fam": sicc_family(tok), "p": pi, "n": int(ratio.size), "med": r(med, 5), "min": r(lo, 5),
                             "max": r(hi, 5), "static": bool(hi - lo <= S2T_STATIC_TOL * abs(med)),
                             "h": exact_stats.encode_hist(exact_stats.grid_keys(ratio, "lin", S2T_SCALE))})
    sicc_json["s2t"] = s2t_rows
    # the same multiplier per table domain (tokens of a pooled domain such as Core / Atom are pooled) and test program
    s2t_dom_rows = []
    for dom_name, _, ref_rx, _, _ in SICC_TABLE_DOMAINS:
        if not ref_rx:
            continue
        toks = [t for t in s2t_cols if re.fullmatch(ref_rx, t) and "system_at_ref" in s2t_cols[t] and "tester_at_ref" in s2t_cols[t]]
        per_prog: dict[int, list] = defaultdict(list)
        for t in toks:
            sv, tv = finite(df[s2t_cols[t]["system_at_ref"]]), finite(df[s2t_cols[t]["tester_at_ref"]])
            iv = np.flatnonzero(np.isfinite(sv) & np.isfinite(tv) & (sv > 0) & (tv > 0))
            rat = sv[iv] / tv[iv]
            for pi, pos in exact_stats.group_index(prog_of_row[iv]):
                per_prog[pi].append(rat[pos])
        for pi in sorted(per_prog):
            ratio = np.concatenate(per_prog[pi])
            med, lo, hi = float(np.median(ratio)), float(ratio.min()), float(ratio.max())
            s2t_dom_rows.append({"dom": dom_name, "p": pi, "n": int(len(ratio)), "med": r(med, 5), "min": r(lo, 5), "max": r(hi, 5),
                                 "static": bool(hi - lo <= S2T_STATIC_TOL * abs(med)),
                                 "h": exact_stats.encode_hist(exact_stats.grid_keys(ratio, "lin", S2T_SCALE))})
    sicc_json["s2tDom"] = s2t_dom_rows
    sicc_json["coreDiagnostics"] = core_sicc_diagnostics(df, prog_of_row, programs, vid_col, upm_series, sicc_atref)
    pd.DataFrame([{"Domain": x["d"], "Program": programs[x["p"]]["name"], "N": x["n"], "S2TMedian": x["med"], "S2TMin": x["min"],
                   "S2TMax": x["max"], "Static": x["static"]} for x in s2t_rows],
                 columns=["Domain", "Program", "N", "S2TMedian", "S2TMin", "S2TMax", "Static"]).to_csv(out_dir / "sicc_s2t.csv", index=False)

    for pid, doms in no_presi.items():
        unmapped.append({"family": "Vmin", "token": "PreSi VF model", "count": len(doms),
                         "reason": f"no matching domain in NVLAX PreSi {pid} (via the PreSi to PostSi dictionary); no PreSi line on the VF curve",
                         "examples": "; ".join(doms)})

    if empty_sicc:
        unmapped.append({"family": "SICC", "token": "SICC columns with no data", "count": len(empty_sicc),
                         "reason": "columns exist in the header but are empty for the selected rows (not charted)",
                         "examples": "; ".join(empty_sicc[:3])})
    for fam, toks in no_upm_rule.items():
        unmapped.append({"family": "SICC", "token": f"family {fam}", "count": len(toks),
                         "reason": "no UPM rule for this family; distribution only", "examples": "; ".join(toks[:4])})

    # ------------------------------------------------------------------ DTS
    def dts_points(frame: pd.DataFrame, prog_idx: np.ndarray, cols) -> pd.DataFrame:
        nrow = len(frame)
        recs = []
        for col, m in cols:
            vals = finite(frame[col])
            ok = np.isfinite(vals)
            if not ok.any():
                continue
            sc, lc = col.replace("_MaxDTS_C", "_Setter"), col.replace("_MaxDTS_C", "_LP")
            setter = frame[sc].fillna("").astype(str) if sc in frame else pd.Series([""] * nrow)
            lp = frame[lc].fillna("").astype(str) if lc in frame else pd.Series([""] * nrow)
            token = m["Domain"]
            freq = float(m["Freq"])
            sub = pd.DataFrame({
                "VisualID": frame[vid_col].astype(str).to_numpy()[ok],
                "ProgIdx": prog_idx[ok],
                "RowIdx": np.flatnonzero(ok),
                "Domain": dts_helpers.resolve_domain_name(token),
                "DomainToken": token,
                "Corner": m["Corner"],
                "Flow": m["Flow"],
                "FrequencyGHz": freq,
                "FrequencyLabel": dts_helpers.get_display_frequency_label(freq),
                "CoreIndex": int(m["CoreIndex"]),
                "CoreLabel": f"core{int(m['CoreIndex'])}",
                "Setter": setter.to_numpy()[ok],
                "LimiterPattern": lp.to_numpy()[ok],
                "DtsTemperatureC": np.round(vals[ok], 4),
            })
            sub["Module"] = [dts_helpers.module_token_from_text(s, l) for s, l in zip(sub["Setter"], sub["LimiterPattern"])]
            recs.append(sub)
        return pd.concat(recs, ignore_index=True) if recs else pd.DataFrame()

    # One domain at a time (all observations of a domain are held, not those of every domain at once).
    dts_by_domain: dict[str, list] = defaultdict(list)
    for col, m in dts_cols:
        dts_by_domain[dts_helpers.resolve_domain_name(m["Domain"])].append((col, m))
    dts_json = {}
    dts_summaries = []
    dts_observations = 0
    for domain in sorted(dts_by_domain):
        dd = dts_points(df, prog_of_row, dts_by_domain[domain])
        if dd.empty:
            continue
        dts_observations += len(dd)
        keyed14 = None
        if n14:
            dd14 = dts_points(df14, prog14, dts_by_domain[domain])
            if not dd14.empty:
                keyed14 = dd14.groupby(["Corner", "FrequencyLabel", "Module"], sort=False)
        groups = []
        full_store["dts"][domain] = []
        keyed = dd.groupby(["Corner", "FrequencyLabel", "Module"], sort=False)
        order_keys = sorted(keyed.groups.keys(), key=lambda k: (dts_helpers.corner_order_key(k[0]), float(k[1]),
                                                                dts_helpers.module_sort_order(k[2]), k[2]))
        for k in order_keys:
            g = keyed.get_group(k)
            vals = g["DtsTemperatureC"].round(2).to_numpy()
            pg = g["ProgIdx"].astype(int).to_numpy()
            drawn = plot_rows[g["RowIdx"].to_numpy()]
            groups.append({"c": k[0], "f": k[1], "m": k[2], "v": vals[drawn].tolist(), "p": pg[drawn].tolist(),
                           "st": exact_stats.blocks_by_prog(vals, pg, kind="lin", scale=DTS_SCALE, exact_q=True)})
            full_store["dts"][domain].append((vals.astype(np.float32), pg.astype(np.int16)))
            if keyed14 is not None and k in keyed14.groups:
                g14 = keyed14.get_group(k)
                groups[-1]["bv"] = g14["DtsTemperatureC"].round(2).tolist()
                groups[-1]["bp"] = g14["ProgIdx"].astype(int).tolist()
        dts_json[domain] = groups
        for sel in selections:
            sub = dd if sel == "ALL" else dd[dd["ProgIdx"] == int(sel)]
            if sub.empty:
                continue
            s = dts_helpers.summarize_points(sub)
            s.insert(0, "Selection", "ALL" if sel == "ALL" else programs[int(sel)]["name"])
            dts_summaries.append(s)
        del dd

    # ------------------------------------------------------------------ limiter analysis (ILAS) + overview
    # Good unit = interface bin 1 (PAS default).  Without a bin column all rows count.

    def good_units(frame: pd.DataFrame) -> np.ndarray:
        if bin_col:
            return np.nan_to_num(finite(frame[bin_col]), nan=-1) == 1
        return np.ones(len(frame), dtype=bool)

    good = good_units(df)
    if not bin_col:
        unmapped.append({"family": "Overview", "token": "Interface bin column", "count": 1,
                         "reason": "no INTERFACE_BIN column in the CSV; every row is counted as a good unit", "examples": ""})

    mod_cache: dict[str, str] = {}
    pl_cache: dict[str, str] = {}

    def module_of(setter: str) -> str:
        if setter not in mod_cache:
            mod_cache[setter] = dts_helpers.module_token_from_text(setter, None)
        return mod_cache[setter]

    def plist_of(setter: str) -> str:
        if setter not in pl_cache:
            short = setter.split("::")[-1].strip().upper()
            mm = SETTER_PLIST_RX.search(short)
            pl_cache[setter] = (mm.group("pl") if mm and mm.group("pl") else "(none)")
        return pl_cache[setter]

    def pattern_of(lp: str, core: int) -> str:
        parts = [x.strip() for x in lp.split("^")] if lp else []
        if not parts:
            return "NA"
        k = core if (len(parts) > 2 and core < len(parts)) else 0
        return parts[k] or "NA"

    dom_ix: dict[str, int] = {}
    cor_ix: dict[str, int] = {}
    mod_ix: dict[str, int] = {}
    pl_ix: dict[str, int] = {}
    pat_ix: dict[str, int] = {}
    cell_ix: dict[tuple, int] = {}
    agg: dict[tuple, int] = defaultdict(int)
    tot_agg: dict[tuple, int] = defaultdict(int)
    flow_agg: dict[tuple, list] = {}
    flows_of_base: dict[str, set] = defaultdict(set)
    cov_of: dict[tuple, int] = defaultdict(int)   # (program, base, freq) -> max good units with a Vmin in any one core column
    land_freq: dict[str, np.ndarray] = {}         # domain token (e.g. AT0) -> highest frequency with a Vmin, per unit
    n_limiter_cols = 0
    for col, m in ilas_cols:
        vm = finite(df[col])
        base_name = col[: -len("_Vmin")]
        sc, lc = base_name + "_Setter", base_name + "_LP"
        token, corner, flow = m["Domain"].upper(), m["Corner"], (m["Flow"] or "")
        freq, core = float(m["Freq"]), int(m["CoreIndex"])
        base = re.sub(r"\d+$", "", token)
        okv = good & np.isfinite(vm)
        if not okv.any():
            continue
        lf = land_freq.setdefault(token, np.full(len(df), np.nan))
        land_freq[token] = np.fmax(lf, np.where(okv, freq, np.nan))
        # flow matrix entry: highest frequency per program / domain / flow / corner where any good unit has a Vmin
        for pi in range(len(programs)):
            cnt = int((okv & (prog_of_row == pi)).sum())
            if cnt:
                cov_of[(pi, base, freq)] = max(cov_of[(pi, base, freq)], cnt)
                key = (pi, base, flow, corner)
                cur = flow_agg.get(key)
                if cur is None or freq > cur[0]:
                    flow_agg[key] = [freq, cnt]
                elif freq == cur[0]:
                    cur[1] = max(cur[1], cnt)
                if flow:
                    flows_of_base[base].add(flow)
        if sc not in df:
            continue
        setter = df[sc].fillna("").astype(str).str.strip().to_numpy()
        okl = okv & (setter != "")
        if not okl.any():
            continue
        lp = df[lc].fillna("").astype(str).str.strip().to_numpy() if lc in df else np.array([""] * n)
        n_limiter_cols += 1
        disp = dts_helpers.resolve_domain_name(token)
        di = dom_ix.setdefault(disp, len(dom_ix))
        ci = cor_ix.setdefault(corner, len(cor_ix))
        cell = cell_ix.setdefault((di, ci, freq, flow, core), len(cell_ix))
        for i in np.where(okl)[0]:
            s = setter[i]
            mi = mod_ix.setdefault(module_of(s), len(mod_ix))
            li = pl_ix.setdefault(plist_of(s), len(pl_ix))
            pi_ = pat_ix.setdefault(pattern_of(lp[i], core), len(pat_ix))
            agg[(cell, mi, li, pi_, int(prog_of_row[i]))] += 1
            tot_agg[(cell, int(prog_of_row[i]))] += 1

    def ordered(ix: dict[str, int], keyfn):
        names = sorted(ix, key=keyfn)
        remap = {ix[nm]: k for k, nm in enumerate(names)}
        return names, remap

    dom_names, dom_map = ordered(dom_ix, lambda s: s)
    cor_names, cor_map = ordered(cor_ix, dts_helpers.corner_order_key)
    mod_names, mod_map = ordered(mod_ix, lambda s: (dts_helpers.module_sort_order(s), s))
    pl_names, pl_map = ordered(pl_ix, lambda s: (s == "(none)", s))
    pat_names, pat_map = ordered(pat_ix, lambda s: s)
    cells = [None] * len(cell_ix)
    for (di, ci, freq, flow, core), k in cell_ix.items():
        cells[k] = [dom_map[di], cor_map[ci], freq, flow, core]
    # HTML copy of the limiter rows: large test programs keep the top patterns per module and frequency, the rest become MISC
    prog_units = pd.Series(prog_of_row).value_counts().to_dict()
    groups: dict[tuple, list] = defaultdict(list)
    for (c, mi, li, pi_, p), v in agg.items():
        groups[(c, mi, p)].append((v, li, pi_))
    html_agg: dict[tuple, int] = {}
    reduced_progs: set[int] = set()
    for (c, mi, p), items in groups.items():
        if int(prog_units.get(p, 0)) > LIMITER_LARGE_SAMPLE_UNITS and len(items) > LIMITER_TOP_PATTERNS + 1:
            items.sort(key=lambda t: (-t[0], t[1], t[2]))
            for v, li, pi_ in items[:LIMITER_TOP_PATTERNS]:
                html_agg[(c, mi, li, pi_, p)] = v
            html_agg[(c, mi, -1, -1, p)] = sum(t[0] for t in items[LIMITER_TOP_PATTERNS:])
            reduced_progs.add(p)
        else:
            for v, li, pi_ in items:
                html_agg[(c, mi, li, pi_, p)] = v
    used_pl = {li for (_, _, li, _, _) in html_agg if li >= 0}
    used_pat = {pi_ for (_, _, _, pi_, _) in html_agg if pi_ >= 0}
    h_pl_names = [nm for nm in pl_names if pl_ix[nm] in used_pl]
    h_pat_names = [nm for nm in pat_names if pat_ix[nm] in used_pat]
    h_pl_map = {pl_ix[nm]: k for k, nm in enumerate(h_pl_names)}
    h_pat_map = {pat_ix[nm]: k for k, nm in enumerate(h_pat_names)}
    if reduced_progs:
        h_pl_map[-1] = len(h_pl_names); h_pl_names.append(LIMITER_MISC_PLIST)
        h_pat_map[-1] = len(h_pat_names); h_pat_names.append(LIMITER_MISC_PATTERN)
    ilas_json = {
        "doms": dom_names, "corners": cor_names, "mods": mod_names, "pls": h_pl_names, "pats": h_pat_names, "cells": cells,
        "rows": [[c, mod_map[mi], h_pl_map[li], h_pat_map[pi_], p, v] for (c, mi, li, pi_, p), v in html_agg.items()],
        "tot": [[c, p, v] for (c, p), v in tot_agg.items()],
        "columns": n_limiter_cols,
        "reduced": {"progs": sorted(reduced_progs), "top": LIMITER_TOP_PATTERNS, "minUnits": LIMITER_LARGE_SAMPLE_UNITS},
    }
    lim_df = pd.DataFrame([{"Program": programs[p]["name"], "Domain": dom_names[cells[c][0]], "Corner": cor_names[cells[c][1]],
                            "FrequencyGHz": cells[c][2], "Flow": cells[c][3], "Core": cells[c][4], "Module": mod_names[mod_map[mi]],
                            "Plist": pl_names[pl_map[li]], "LimitingPattern": pat_names[pat_map[pi_]], "Count": v,
                            "UnitsInCell": tot_agg[(c, p)]} for (c, mi, li, pi_, p), v in agg.items()])
    if lim_df.empty:
        unmapped.append({"family": "Limiter", "token": "ILAS Vmin/Setter/LP", "count": 1,
                         "reason": "no ILAS columns with limiter data; Module Pareto and Limiting Pattern are empty", "examples": ""})

    # flow matrix: FMIN columns carry no flow token; they are shown on the domain's flow row when the domain has exactly one flow
    # (the top flow of one program can be a downflow of another, e.g. AT 4.4 GHz: downflow on AX/HX, top flow on P)
    flow_rows = []
    flowless_ambiguous = set()
    for (pi, base, flow, corner), (freq, cnt) in sorted(flow_agg.items()):
        fl = flow
        if not fl:
            if len(flows_of_base.get(base, ())) == 1:
                fl = next(iter(flows_of_base[base]))
            else:
                fl = "-"
                flowless_ambiguous.add(base)
        flow_rows.append([pi, base, fl, corner, freq, cnt])
    merged: dict[tuple, list] = {}
    for pi, base, fl, corner, freq, cnt in flow_rows:
        cur = merged.get((pi, base, fl, corner))
        if cur is None or freq > cur[0]:
            merged[(pi, base, fl, corner)] = [freq, cnt]
    flow_rows = [[*k, *v] for k, v in sorted(merged.items())]

    # top flow = highest-frequency corner of the domain; downflow = a corner above the lowest one that only a minority of units reach
    # (data only for the units that failed the top flow and were binned down to it)
    # evaluated per program: every Class TP has its own corner table and its own units
    flow_kind: dict[int, dict[str, dict]] = {}
    for pi_k, base in sorted({(p, b) for p, b, _ in cov_of}):
        fr = sorted(f for p, b, f in cov_of if p == pi_k and b == base)
        mx = max(cov_of[(pi_k, base, f)] for f in fr)
        down = [f for f in fr[1:-1] if cov_of[(pi_k, base, f)] < DOWNFLOW_COVERAGE * mx]
        flow_kind.setdefault(pi_k, {})[base] = {"top": fr[-1], "down": down, "freqs": fr}

    # unified release-based flow model: the tested frequencies (BinMatrix.flm.xml) and the downflow groups (BinMatrixSpecs.flm.usrv)
    # of every TP come from its release; a merged corner (e.g. F7 = [F7, F6, F5]) lists the top flow and all its downflows.
    # Programs without a release keep the data-derived classification above and are flagged "unverified".
    def _fk(f) -> float:
        return round(float(f), 3)

    cov_map: dict[tuple, dict] = defaultdict(dict)
    data_freq: dict[tuple, float] = {}
    for (p_, b_, f_), c_ in cov_of.items():
        cov_map[(p_, b_)][_fk(f_)] = c_
        data_freq[(p_, b_, _fk(f_))] = f_

    def _xml_view(base: str):
        if base == "CRFCT":
            return "CR", {"FCT"}
        if base == "GTVPG":
            return "GT", {"F1", "F2", "FMIN"}
        return base, None

    def _data_rows(pi_: int, bases: list) -> list:
        rows_ = []
        for base_ in bases:
            kd = flow_kind.get(pi_, {}).get(base_)
            cells_: dict[str, list] = {}
            for p_, b_, _fl, corner_, freq_, cnt_ in flow_rows:
                if p_ == pi_ and b_ == base_:
                    role_ = "top" if kd and freq_ == kd["top"] else "down" if kd and freq_ in kd["down"] else "reg"
                    cells_.setdefault(corner_, []).append([freq_, cnt_, role_])
            rows_.append({"b": base_, "cells": cells_, "nx": True})
        return rows_

    rel_json: dict[str, dict] = {}
    no_release: list[str] = []
    for pi, prog in enumerate(programs):
        bases_p = sorted({b for p_, b, _ in cov_of if p_ == pi})
        rel = release_flow_matrix.load_release(prog["name"])
        if rel is None:
            no_release.append(prog["name"])
            rel_json[str(pi)] = {"src": "data", "dir": "", "rows": _data_rows(pi, bases_p)}
            continue
        rows = []
        off_xml = []
        for base in bases_p:
            xdom, only = _xml_view(base)
            fr = rel["freqs"].get(xdom)
            names = {nm: vs for nm, vs in (fr or {}).items() if (nm in only if only is not None else nm != "FCT")}
            if not names:
                rows.extend(_data_rows(pi, [base]))
                off_xml.append(f"{base}: domain not in BinMatrix.flm.xml")
                continue
            groups = [g for g in rel["groups"].get(xdom, []) + (rel["groups"].get("HUB", []) if xdom in ("SAC", "SAQ", "SAAT") else [])
                      if only is None and sum(nm in names for nm in g) >= 2]
            groups = [g for i, g in enumerate(groups) if g not in groups[:i]]
            member = {}
            for g in groups:
                gn = [nm for nm in g if nm in names]
                for i, nm in enumerate(gn):
                    member[nm] = (gn[0], "top" if i == 0 else "down")
            cm = cov_map.get((pi, base), {})
            cells: dict[str, list] = {}
            for nm, vs in names.items():
                col, role = member.get(nm, ("F1" if nm == "FCT" else nm, "reg"))
                for v in vs:
                    cells.setdefault(col, []).append([data_freq.get((pi, base, _fk(v)), v), cm.get(_fk(v), 0), role])
            if not groups:
                hi = max((v for nm, vs in names.items() if nm != "FMIN" for v in vs), default=None)
                for ents in cells.values():
                    for e in ents:
                        if hi is not None and _fk(e[0]) == _fk(hi):
                            e[2] = "top"
            for ents in cells.values():
                ents.sort(key=lambda e: -e[0])
            xml_keys = {_fk(e[0]) for ents in cells.values() for e in ents}
            extra = [[data_freq[(pi, base, f)], c] for f, c in sorted(cm.items()) if f not in xml_keys]
            row = {"b": base, "cells": cells}
            if extra:
                row["extra"] = extra
                off_xml.append(f"{base}: " + ", ".join(f"{f:g}" for f, _ in extra) + " GHz")
            rows.append(row)
            all_f = sorted({e[0] for ents in cells.values() for e in ents} | {f for f, _ in extra})
            tops = [e[0] for ents in cells.values() for e in ents if e[2] == "top"]
            downs = sorted(e[0] for ents in cells.values() for e in ents if e[2] == "down")
            flow_kind.setdefault(pi, {})[base] = {"top": max(tops) if tops else all_f[-1], "down": downs, "freqs": all_f}
        rel_json[str(pi)] = {"src": rel["source"], "dir": rel["dir"], "rows": rows}
        if off_xml:
            unmapped.append({"family": "Flow matrix", "token": prog["name"], "count": len(off_xml),
                             "reason": "tested frequency of the data is not in the release BinMatrix.flm.xml (or domain missing): " + "; ".join(off_xml),
                             "examples": rel["dir"]})
    if no_release:
        unmapped.append({"family": "Flow matrix", "token": f"{len(no_release)} programs without a release", "count": len(no_release),
                         "reason": "release folder with BinMatrix.flm.xml not found; flow matrix derived from the data and marked unverified",
                         "examples": ", ".join(no_release[:6])})
    landed_cnt: dict[tuple, int] = {}
    for token, lf in land_freq.items():
        base = re.sub(r"\d+$", "", token)
        ok = np.isfinite(lf)
        for pi in range(len(programs)):
            vals, cnts = np.unique(lf[ok & (prog_of_row == pi)], return_counts=True)
            for v, c in zip(vals, cnts):
                k = (pi, base, float(v))
                landed_cnt[k] = max(landed_cnt.get(k, 0), int(c))
    landed_rows = [[pi, base, f, c] for (pi, base, f), c in sorted(landed_cnt.items())]
    for disp, dom in vmin_json.items():
        # per program: a frequency is a downflow corner of this program when it is a downflow in every token of the domain that has it
        # (the top flow of one program can be a downflow of another, e.g. AT 4.4 GHz: downflow on AX/HX, top flow on P)
        dom_p: dict[str, list] = {}
        for pi_k, p_kinds in flow_kind.items():
            ks_p = [k for t, k in p_kinds.items() if t in dom["tokens"]]
            fs_p = sorted({f for k in ks_p for f in k["down"] if all(f in kk["down"] for kk in ks_p if f in kk["freqs"])})
            if fs_p:
                dom_p[str(pi_k)] = fs_p
        kinds = [k for p_kinds in flow_kind.values() for t, k in p_kinds.items() if t in dom["tokens"]]
        dom["top"] = max((k["top"] for k in kinds), default=None)
        dom["downP"] = dom_p
        dom["down"] = sorted({f for fs_p in dom_p.values() for f in fs_p})

    ovw_upm = {}
    for label, pu in UPM_OVERVIEW:
        up = upm_series.get(pu)
        if not up:
            continue
        # every good unit with a UPM reading (no sigma window: that window only trims the Vmin / SICC fits)
        okx = good & np.isfinite(up["xall"])
        xv, pv = up["xall"][okx], prog_of_row[okx]
        drawn = plot_rows[okx]
        ovw_upm[label] = {"pu": pu, "col": up["col"], "target": up["target"], "p": pv[drawn].astype(int).tolist(),
                          "x": [r(v, 5) for v in xv[drawn]], "hs": {"k": "lin", "s": UPM_SCALE},
                          "st": exact_stats.blocks_by_prog(xv, pv, kind="lin", scale=UPM_SCALE, x=xv, fy=xv, exact_q=True)}
        full_store["upm"][label] = (xv.astype(np.float32), pv.astype(np.int16))
        x14 = upm_x14(pu)
        if x14 is not None:
            ok14 = np.isfinite(x14)
            if ok14.any():
                ovw_upm[label]["b14"] = {"p": prog14[ok14].astype(int).tolist(), "x": [r(v, 5) for v in x14[ok14]]}
    counts_path = Path(args.unit_counts) if args.unit_counts else next(
        (p for p in (input_csv.parent / UNIT_COUNTS_NAME, WEEKLY_DIR / UNIT_COUNTS_NAME) if p.is_file()), None)
    unit_counts = load_unit_counts(counts_path)
    overview_json = {
        "programLabel": str(cohort_metadata.get("programLabel") or "Class test program"),
        "binCol": bin_col,
        "bin14Rule": " or ".join(x for x in (f"{func_col} = 14*" if func_col else "", f"{bin_col} = 14" if bin_col else "",
                                              f"{flag_col} = 1" if flag_col else "") if x),
        "units": [{"p": i, "rows": int((prog_of_row == i).sum()), "good": int((good & (prog_of_row == i)).sum()),
                   "bin14": programs[i]["bin14"]} for i in range(len(programs))],
        "unitCounts": unit_counts,
        "unitCountsSrc": str(counts_path) if counts_path else "",
        "upm": ovw_upm,
        "flow": flow_rows,
        "flowKind": flow_kind,
        "rel": rel_json,
        "landed": landed_rows,
        "flowlessAmbiguous": sorted(flowless_ambiguous),
    }

    # ------------------------------------------------------------------ side files
    if not lim_df.empty:
        lim_df.to_csv(out_dir / "vmin_limiter_patterns.csv", index=False)
    pd.DataFrame(vmin_rows).to_csv(out_dir / "vmin_fits.csv", index=False)
    pd.DataFrame(sicc_rows).to_csv(out_dir / "sicc_summary.csv", index=False)
    if dts_summaries:
        pd.concat(dts_summaries, ignore_index=True).to_csv(out_dir / "dts_bucket_summary.csv", index=False)
    # dts_points.csv (one row per observation, ~2 GB for the full sample) is no longer written; the per-bucket statistics of every
    # observation are in dts_bucket_summary.csv.  A file left by an earlier run would hold only a sample, so it is removed.
    (out_dir / "dts_points.csv").unlink(missing_ok=True)
    pd.DataFrame(unmapped).to_csv(out_dir / "unmapped_tokens.csv", index=False)

    if use_parquet:
        src_mtime = max(p.stat().st_mtime for p in pq_parts)
    else:
        src_mtime = input_csv.stat().st_mtime
    status = {
        "input": str(args.input_parquet) if use_parquet else str(input_csv),
        "modified": dt.datetime.fromtimestamp(src_mtime).strftime("%Y-%m-%d %H:%M"),
        "generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "rowsTotal": total_rows, "rowsUsed": n, "bin14Rows": n14, "programFilter": args.program or None,
        "sampled": bool(args.max_units and n > args.max_units), "unitsShown": int(plot_rows.sum()), "maxUnits": args.max_units,
        "statsFull": True,
        "partitions": len(pq_parts) if use_parquet else None,
        "columns": {"vmin": len(vmin_cols), "dts": len(dts_cols), "ilasVmin": len(ilas_cols), "siccAtRef": len(sicc_atref), "siccRawValue": len(sicc_raw)},
        "upm": upm_status,
        "upmOutliers": {pu: {"valid": v["valid"], "excluded": v["excluded"], "lo": r(v["lo"], 4), "hi": r(v["hi"], 4)}
                        for pu, v in upm_series.items()},
        "officialTokens": sorted(OFFICIAL_TP_TOKENS),
    }
    # released TPs in release order (token = year + letter + digits, e.g. 25D00 < 25D10 < 25E00); other programs stay out of the shift chain
    chain_keys = []
    for pi, prog in enumerate(programs):
        mt = STANDARD_TP_RX.search(prog["name"])
        if mt and prog["tag"] in ("official", "standard-name"):
            chain_keys.append((mt.group(1).upper(), pi))
    issues = issue_detectors.build_issues(
        programs=programs, vmin_json=vmin_json, sicc_json=sicc_json, dts_json=dts_json, overview_json=overview_json,
        linfit=linfit, weak_r2=WEAK_R2, chain=[pi for _, pi in sorted(chain_keys)], full=full_store)
    # the 'PreSi gap' flags (category 1) depend on the PreSi model: tag the default model's, add those of the other models
    for f in issues["flags"]:
        if f["c"] == 1 and presi_default:
            f["m"] = presi_default
    for pm in presi_models[1:]:
        vj = {d: {**v, "presi": (v.get("presiBy", {}).get(pm["id"]) or {}).get("pts"),
                  "presiToken": (v.get("presiBy", {}).get(pm["id"]) or {}).get("token")} for d, v in vmin_json.items()}
        sj = {**sicc_json, "targetDefs": [{**td, "presi": (td.get("presiBy") or {}).get(pm["id"])} for td in sicc_json["targetDefs"]]}
        for f in issue_detectors.build_presi_flags(programs=programs, vmin_json=vj, sicc_json=sj, linfit=linfit, weak_r2=WEAK_R2,
                                                   chain=[pi for _, pi in sorted(chain_keys)], full=full_store):
            f["m"] = pm["id"]
            issues["flags"].append(f)
    try:
        from tracking_rollup_preview import read_model as _read_model
    except Exception:  # openpyxl missing: the table keeps its values, only the CDYN Pre-Si targets are blank
        _read_model = lambda _p: []  # noqa: E731
    def tracking_release(program_name):
        if not pool_names or program_name != programs[0]["name"]:
            return release_flow_matrix.load_release(program_name)
        releases = [release_flow_matrix.load_release(name) for name in pool_names]
        releases = [release for release in releases if release]
        if not releases:
            return None
        freqs, groups = {}, {}
        for release in releases:
            for domain, flows in release.get("freqs", {}).items():
                target = freqs.setdefault(domain, {})
                for flow, values in flows.items():
                    target[flow] = sorted(set(target.get(flow, []) + values))
            for domain, blocks in release.get("groups", {}).items():
                target = groups.setdefault(domain, [])
                for block in blocks:
                    if block not in target:
                        target.append(block)
        return {"program": program_name, "dir": "; ".join(r.get("dir", "") for r in releases),
                "freqs": freqs, "groups": groups, "source": "merged"}

    tracking = tracking_table.build(
        frame=df, prog=prog_of_row, vid_col=vid_col, prog_col=prog_col, programs=programs, vmin_cols=vmin_cols, vmin_json=vmin_json,
        sicc_json=sicc_json, ilas_json=ilas_json, issues=issues, upm_series=upm_series, presi_models=presi_models,
        presi_default=presi_default, model_paths={m["id"]: m["vf"] for m in discover_presi_models()},
        resolve_domain=dts_helpers.resolve_domain_name, linfit=linfit, weak_r2=WEAK_R2,
        s2t_tol=S2T_STATIC_TOL, read_xlsx_rows=read_xlsx_rows, read_model=_read_model, load_release=tracking_release)
    issues["cs"] = tracking["cs"]
    issues["flags"].extend(tracking["flags"])
    pd.DataFrame([{"Category": f["c"], "Type": f["t"], "Parameter": f["par"], "Die": f["die"], "Domain": f["d"], "Where": f["w"],
                   "PreSiModel": f"NVLAX PreSi {f['m']}" if f.get("m") else "",
                   "Program": programs[f["p"]]["name"], "PreviousProgram": programs[f["p0"]]["name"] if "p0" in f else "",
                   "Value": f["v"], "Unit": f["u"], "Reference": f["rv"], "N": f["n"], "Severity": issue_detectors.SEV_NAME[f["s"]],
                   "Detail": f["nt"]} for f in issues["flags"]]).to_csv(out_dir / "issues.csv", index=False)
    # explicit UPM axis names: the UPM column (without the _SORT_U1.Ux tail) and the divisor that normalises it
    upm_info_json = {pu: {"col": rule["col"], "short": re.sub(r"_SORT_U1\.U\d+$", "", rule["col"]),
                          "div": (int(rule["divisor"]) if float(rule["divisor"]).is_integer() else rule["divisor"]) if rule["divisor"] else None}
                     for pu, rule in upm_info.items() if rule}
    data = {"status": status, "presiModel": presi_model_name,
            "presiModels": [{"id": pm["id"], "name": pm["name"], "vfFile": pm["vf_file"],
                             "siccFile": pm["sicc_file"] if pm["sicc_file"] and not pm["sicc_error"] else None, "default": pm["id"] == presi_default}
                            for pm in presi_models],
            "params": {"minFit": MIN_FIT_POINTS, "weakR2": WEAK_R2}, "dtsHs": {"k": "lin", "s": DTS_SCALE}, "s2tHs": {"k": "lin", "s": S2T_SCALE},
            "programs": programs, "vmin": vmin_json,
            "upmInfo": upm_info_json,
            "sicc": sicc_json, "dts": dts_json, "ilas": ilas_json, "overview": overview_json, "unmapped": unmapped,
            "tpchar": load_tp_characterization(Path(args.tp_characterization)), "issues": issues,
            "tracking": {"rows": tracking["rows"], **tracking["info"]},
            "uids": uid_list}

    payload = json.dumps(data, separators=(",", ":"), allow_nan=False).replace("</", "<\\/")
    html = load_report_template(Path(args.template)).replace("/*__DATA__*/null", payload)
    html_path = out_dir / f"{input_csv.stem}_parametric_tabs.html"
    html_path.write_text(html, encoding="utf-8")

    manifest = {**status, "outputs": [p.name for p in sorted(out_dir.iterdir())],
                "counts": {"vminDomains": len(vmin_json), "siccSeries": len(sicc_json["series"]),
                           "dtsDomains": len(dts_json), "dtsObservations": int(dts_observations),
                           "unmappedEntries": len(unmapped), "issueFlags": len(issues["flags"])}}
    (out_dir / "run_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps(manifest["counts"]))
    print(html_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
# IMPLEMENTATION-TAG: STORE-READER; STATUS: DONE-UNVALIDATED; SNAPSHOT: store-flow-20261223
