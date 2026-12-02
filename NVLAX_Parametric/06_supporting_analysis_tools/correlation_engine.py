"""Pass-1 correlation analysis engine.

Matches baseline and correlation rows by Visual ID.  TP and operation are
metadata/filter fields, never match keys.  The engine supports yield, Vmin,
SICC and ILAS MaxDTS_C columns in a wide Classhot table.
"""
from __future__ import annotations

import argparse
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

VID = "VISUAL_ID"
LOT = "LOTFROMFS"
LOT_CH = "Lot_CLASSHOT"
PROG = "Program Name_CLASSHOT"
FUNC_BIN = "FUNCTIONAL_BIN_CLASSHOT"
INTERFACE_BIN = "INTERFACE_BIN_CLASSHOT"

OPERATION_COLUMNS = ("Operation_CLASSHOT", "OPERGROUP", "OPERATION", "Operation", "CLASSHOT_OPERATION")

VMIN_RX = re.compile(r"UPSVFPASSFLOW_(?P<pu>U1PU\d+)_CLASSHOT_(?P<dom>[A-Za-z0-9]+)_(?P<f>\d+(?:\.\d+)?)_(?P<core>\d+)$")
ILAS_RX = re.compile(r"^ILAS_(?P<dom>.+?)_(?P<corner>FMIN|F\d+)(?:_Flow(?P<flow>[^_]+))?_Freq(?P<f>[0-9]+(?:\.[0-9]+)?)_C(?P<core>\d+)_(?P<kind>Vmin|MaxDTS_C)$")
SICC_REF_RX = re.compile(r"^VA-NA-(?P<dom>[A-Za-z0-9_]+)-SICC_(?P<m>SYSTEM|TESTER)_AT_REF(?:_CLASSHOT)?$")
SICC_RAW_RX = re.compile(r"PP_SICC_(?P<pu>U1PU\d+)_CLASSHOT_(?P<dom>[A-Za-z0-9]+)-V(?P<v>\d+)_Value$")

MAX_POINTS = 400
GOOD_BIN_MAX = 9


def split_values(values):
    out = []
    for value in values or []:
        for item in re.split(r"[,;\s]+", str(value)):
            item = item.strip().upper()
            if item:
                out.append(item)
    return list(dict.fromkeys(out))


def find_column(df: pd.DataFrame, candidates):
    for candidate in candidates:
        if candidate in df.columns:
            return candidate
    return None


def median_tilde(value):
    if value is None:
        return np.nan
    parts = pd.to_numeric(pd.Series(str(value).split("~")), errors="coerce").dropna()
    return float(parts.median()) if len(parts) else np.nan


def round_value(value, nd=4):
    return None if value is None or not np.isfinite(value) else round(float(value), nd)


def median(values):
    values = np.asarray(values, dtype=float)
    values = values[np.isfinite(values)]
    return float(np.median(values)) if len(values) else None


def mean(values):
    values = np.asarray(values, dtype=float)
    values = values[np.isfinite(values)]
    return float(np.mean(values)) if len(values) else None


def std(values):
    values = np.asarray(values, dtype=float)
    values = values[np.isfinite(values)]
    return float(np.std(values, ddof=1)) if len(values) > 1 else None


def classify_columns(columns):
    groups = {"vmin": [], "ilas_vmin": [], "dts": [], "sicc": []}
    for column in columns:
        match = VMIN_RX.search(column)
        if match:
            groups["vmin"].append({
                "column": column,
                "domain": match.group("dom"),
                "frequency": float(match.group("f")),
                "core": int(match.group("core")),
                "label": f"{match.group('dom')} {match.group('f')} GHz c{match.group('core')}",
            })
            continue
        match = ILAS_RX.match(column)
        if match:
            kind = "ilas_vmin" if match.group("kind") == "Vmin" else "dts"
            groups[kind].append({
                "column": column,
                "domain": match.group("dom"),
                "frequency": float(match.group("f")),
                "core": int(match.group("core")),
                "corner": match.group("corner"),
                "flow": match.group("flow") or "",
                "label": f"{match.group('dom')} {match.group('corner')} {match.group('f')} GHz c{match.group('core')}",
            })
            continue
        match = SICC_REF_RX.match(column)
        if match:
            groups["sicc"].append({
                "column": column,
                "domain": match.group("dom"),
                "method": match.group("m"),
                "kind": "reference",
                "label": f"{match.group('dom')} {match.group('m')} AT_REF",
            })
            continue
        match = SICC_RAW_RX.search(column)
        if match:
            groups["sicc"].append({
                "column": column,
                "domain": match.group("dom"),
                "method": match.group("pu"),
                "kind": "raw",
                "voltage": int(match.group("v")),
                "label": f"{match.group('dom')} V{match.group('v')} ({match.group('pu')})",
            })
    return groups


@dataclass
class MatchRequest:
    baseline_lots: list[str] = field(default_factory=list)
    correlation_lots: list[str] = field(default_factory=list)
    baseline_tp: str = ""
    correlation_tp: str = ""
    baseline_operations: list[str] = field(default_factory=list)
    correlation_operations: list[str] = field(default_factory=list)
    baseline_vids: list[str] = field(default_factory=list)
    correlation_vids: list[str] = field(default_factory=list)
    good_bin_max: int = GOOD_BIN_MAX


@dataclass
class MatchResult:
    request: MatchRequest
    data: pd.DataFrame
    pairs: pd.DataFrame
    baseline_only: list[str]
    correlation_only: list[str]
    duplicated: dict
    warnings: list[str]


def load_table(csv_path: str | Path) -> pd.DataFrame:
    path = Path(csv_path)
    if not path.exists():
        raise FileNotFoundError(str(path))
    df = pd.read_csv(path, dtype=str, low_memory=False)
    if VID not in df.columns:
        raise ValueError(f"Required column {VID} not found in {path.name}")
    for column in (VID, LOT, LOT_CH, PROG, FUNC_BIN, INTERFACE_BIN):
        if column in df.columns:
            df[column] = df[column].astype("string").str.strip().str.upper()
    df["_lot"] = df[LOT].combine_first(df[LOT_CH]) if LOT in df.columns else df[LOT_CH]
    df["_lot"] = df["_lot"].astype("string").str.strip().str.upper()
    df["_order"] = np.arange(len(df))
    for column in df.columns:
        if column in (VID, LOT, LOT_CH, PROG, FUNC_BIN, INTERFACE_BIN) or column.startswith("_"):
            continue
        if SICC_REF_RX.match(column):
            df[column] = df[column].map(median_tilde).astype("float32")
        else:
            df[column] = pd.to_numeric(df[column], errors="coerce").astype("float32")
    return df


def normalize_tp(value: str) -> str:
    value = (value or "").strip().upper()
    match = re.search(r"(\d{2}[A-Z]\d)", value)
    if match:
        return match.group(1)
    return value


def operation_of(row):
    for column in OPERATION_COLUMNS:
        if column in row and pd.notna(row[column]):
            return str(row[column]).strip().upper()
    return ""


def resolve(df: pd.DataFrame, request: MatchRequest) -> MatchResult:
    warnings = []
    baseline_lots = split_values(request.baseline_lots)
    correlation_lots = split_values(request.correlation_lots)
    baseline_vids = split_values(request.baseline_vids)
    correlation_vids = split_values(request.correlation_vids)
    baseline_ops = split_values(request.baseline_operations)
    correlation_ops = split_values(request.correlation_operations)
    baseline_tp = normalize_tp(request.baseline_tp)
    correlation_tp = normalize_tp(request.correlation_tp)

    operation_columns = [column for column in OPERATION_COLUMNS if column in df.columns]

    def side_mask(lots, vids, tp, operations):
        mask = pd.Series(False, index=df.index)
        if lots:
            mask |= df["_lot"].isin(lots)
        if LOT in df.columns:
            if lots:
                mask |= df[LOT].isin(lots)
        if LOT_CH in df.columns:
            if lots:
                mask |= df[LOT_CH].isin(lots)
        if vids:
            mask |= df[VID].isin(vids)
        side = df[mask]
        if tp:
            side = side[side[PROG].fillna("").str.upper().str.contains(re.escape(tp), regex=True, na=False)]
        if operations:
            if operation_columns:
                op_mask = pd.Series(False, index=side.index)
                for column in operation_columns:
                    op_mask |= side[column].fillna("").astype(str).str.upper().isin(operations)
                side = side[op_mask]
            else:
                warnings.append("No operation column is present in the source table; operation filters could not be applied.")
        return side

    baseline = side_mask(baseline_lots, baseline_vids, baseline_tp, baseline_ops)
    correlation = side_mask(correlation_lots, correlation_vids, correlation_tp, correlation_ops)

    if baseline_lots:
        missing = [lot for lot in baseline_lots if lot not in set(df["_lot"].dropna())]
        if missing:
            warnings.append("Baseline lot(s) not found: " + ", ".join(missing))
    if correlation_lots:
        missing = [lot for lot in correlation_lots if lot not in set(df["_lot"].dropna())]
        if missing:
            warnings.append("Correlation lot(s) not found: " + ", ".join(missing))

    key_columns = [VID, "_lot", PROG]

    def deduplicate(side, name):
        original = len(side)
        side = side.sort_values("_order").drop_duplicates([VID], keep="last")
        duplicates = int(original - len(side))
        if duplicates:
            warnings.append(f"{duplicates} duplicate row(s) removed on the {name} side; each Visual ID keeps one result.")
        return side, duplicates

    baseline, baseline_duplicates = deduplicate(baseline, "baseline")
    correlation, correlation_duplicates = deduplicate(correlation, "correlation")

    pairs = baseline[[VID, "_order", "_lot", PROG]].merge(
        correlation[[VID, "_order", "_lot", PROG]],
        on=VID,
        suffixes=("_baseline", "_correlation"),
        how="inner",
    )
    pairs = pairs[pairs["_lot_baseline"] != pairs["_lot_correlation"]]

    baseline_only = sorted(set(baseline[VID]) - set(pairs[VID]))
    correlation_only = sorted(set(correlation[VID]) - set(pairs[VID]))

    if not baseline_lots and not baseline_vids and not baseline_tp:
        warnings.append("No baseline input supplied.")
    if not correlation_lots and not correlation_vids and not correlation_tp:
        warnings.append("No correlation input supplied.")
    if pairs.empty:
        warnings.append("No matched pairs by Visual ID.")

    return MatchResult(
        request=request,
        data=df,
        pairs=pairs,
        baseline_only=baseline_only,
        correlation_only=correlation_only,
        duplicated={"baseline": baseline_duplicates, "correlation": correlation_duplicates},
        warnings=warnings,
    )


def fit_line(values):
    if len(values) < 4:
        return None
    x = values[:, 0]
    y = values[:, 1]
    if np.ptp(x) < 1e-9:
        return None
    slope, intercept = np.polyfit(x, y, 1)
    residual = y - (slope * x + intercept)
    sst = float(((y - y.mean()) ** 2).sum())
    r2 = 1.0 - float((residual ** 2).sum()) / sst if sst > 0 else None
    return {"slope": round_value(slope), "intercept": round_value(intercept), "r2": round_value(r2)}


def group_stats(df, match, metas, percent=False):
    if not metas or match.pairs.empty:
        return {"columns": [], "points": {}, "vf": {}}

    position = pd.Series(np.arange(len(df)), index=df["_order"].to_numpy())
    baseline_index = position.loc[match.pairs["_order_baseline"]].to_numpy()
    correlation_index = position.loc[match.pairs["_order_correlation"]].to_numpy()
    correlation_lots = match.pairs["_lot_correlation"].to_numpy()

    columns_output = []
    points_output = {}

    for meta_index, meta in enumerate(metas):
        column = meta["column"]
        baseline = df[column].to_numpy(dtype=float)[baseline_index]
        correlation = df[column].to_numpy(dtype=float)[correlation_index]
        valid = np.isfinite(baseline) & np.isfinite(correlation)
        count = int(valid.sum())
        if count == 0:
            continue
        delta = correlation[valid] - baseline[valid]
        if percent:
            with np.errstate(divide="ignore", invalid="ignore"):
                delta = np.where(baseline[valid] != 0, 100.0 * delta / baseline[valid], np.nan)
        lot_median = {}
        lots = sorted(set(correlation_lots[valid]))
        for lot in lots:
            lot_valid = valid & (correlation_lots == lot)
            lot_delta = correlation[lot_valid] - baseline[lot_valid]
            if percent:
                with np.errstate(divide="ignore", invalid="ignore"):
                    lot_delta = np.where(baseline[lot_valid] != 0, 100.0 * lot_delta / baseline[lot_valid], np.nan)
            lot_median[lot] = round_value(median(lot_delta))

        valid_indexes = np.flatnonzero(valid)
        if len(valid_indexes) > MAX_POINTS:
            valid_indexes = valid_indexes[np.linspace(0, len(valid_indexes) - 1, MAX_POINTS).astype(int)]

        key = len(columns_output)
        points_output[key] = [
            [round_value(baseline[index], 4), round_value(correlation[index], 4), int(index), str(correlation_lots[index]), str(match.pairs.iloc[index][VID])]
            for index in valid_indexes
        ]
        fit = fit_line(np.asarray([[baseline[index], correlation[index]] for index in np.flatnonzero(valid)], dtype=float))
        columns_output.append({
            **{key_name: value for key_name, value in meta.items() if key_name != "column"},
            "name": column,
            "count": count,
            "medianBaseline": round_value(median(baseline[valid])),
            "medianCorrelation": round_value(median(correlation[valid])),
            "medianDelta": round_value(median(delta)),
            "meanDelta": round_value(mean(delta)),
            "sdDelta": round_value(std(delta)),
            "lotMedian": lot_median,
            "fit": fit,
        })

    vf = {}
    if columns_output and "frequency" in columns_output[0]:
        for item in columns_output:
            vf.setdefault(item["domain"], []).append({
                "frequency": item["frequency"],
                "baseline": item["medianBaseline"],
                "correlation": item["medianCorrelation"],
                "count": item["count"],
            })
        vf = {domain: sorted(rows, key=lambda row: row["frequency"]) for domain, rows in vf.items()}

    return {"columns": columns_output, "points": points_output, "vf": vf}


def bin_stats(df, match, good_bin_max=GOOD_BIN_MAX):
    if match.pairs.empty or INTERFACE_BIN not in df.columns:
        return {"pairs": [], "switch": {}, "pareto": {}, "goodBinMax": good_bin_max}

    position = pd.Series(np.arange(len(df)), index=df["_order"].to_numpy())
    baseline_index = position.loc[match.pairs["_order_baseline"]].to_numpy()
    correlation_index = position.loc[match.pairs["_order_correlation"]].to_numpy()
    interface_baseline = df[INTERFACE_BIN].to_numpy(dtype=float)[baseline_index]
    interface_correlation = df[INTERFACE_BIN].to_numpy(dtype=float)[correlation_index]

    functional_baseline = None
    functional_correlation = None
    if FUNC_BIN in df.columns:
        functional_baseline = df[FUNC_BIN].to_numpy(dtype=float)[baseline_index]
        functional_correlation = df[FUNC_BIN].to_numpy(dtype=float)[correlation_index]

    valid = np.isfinite(interface_baseline) & np.isfinite(interface_correlation)
    baseline_good = valid & (interface_baseline <= good_bin_max)
    correlation_good = valid & (interface_correlation <= good_bin_max)
    categories = np.full(len(match.pairs), "NA", dtype=object)
    categories[valid & (interface_baseline == interface_correlation)] = "Same"
    categories[baseline_good & ~correlation_good] = "GtB"
    categories[~baseline_good & correlation_good] = "BtG"
    categories[baseline_good & correlation_good] = "GtG"
    categories[~baseline_good & ~correlation_good] = "BtB"

    switch_counts = {name: int((categories == name).sum()) for name in ("GtB", "BtG", "GtG", "BtB", "Same", "NA")}

    pareto_interface = {"baseline": {}, "correlation": {}}
    pareto_functional = {"baseline": {}, "correlation": {}}
    for values, output in ((interface_baseline, pareto_interface["baseline"]), (interface_correlation, pareto_interface["correlation"])):
        counts = pd.Series(values).dropna().astype(int).value_counts().to_dict()
        output.update({str(key): int(value) for key, value in counts.items()})
    if functional_baseline is not None:
        for values, output in ((functional_baseline, pareto_functional["baseline"]), (functional_correlation, pareto_functional["correlation"])):
            counts = pd.Series(values).dropna().astype(int).value_counts().to_dict()
            output.update({str(key): int(value) for key, value in counts.items()})

    switch_table = {}
    for baseline, correlation in zip(interface_baseline, interface_correlation):
        if np.isfinite(baseline) and np.isfinite(correlation):
            key = f"{int(baseline)}>{int(correlation)}"
            switch_table[key] = switch_table.get(key, 0) + 1

    return {
        "pairs": [[None if not np.isfinite(v) else int(v) for v in (baseline, correlation)] for baseline, correlation in zip(interface_baseline, interface_correlation)],
        "functionalPairs": None if functional_baseline is None else [[None if not np.isfinite(v) else int(v) for v in (baseline, correlation)] for baseline, correlation in zip(functional_baseline, functional_correlation)],
        "switch": switch_counts,
        "switchTable": switch_table,
        "pareto": {"interface": pareto_interface, "functional": pareto_functional},
        "goodBinMax": good_bin_max,
    }


def run(csv_path: str | Path, request: MatchRequest):
    source = Path(csv_path)
    if source.is_dir():
        return run_cart_export(source, request)
    df = load_table(source)
    match = resolve(df, request)
    groups = classify_columns([column for column in df.columns if column not in (VID, LOT, LOT_CH, PROG, FUNC_BIN, INTERFACE_BIN)])

    return {
        "generated": time.strftime("%Y-%m-%d %H:%M"),
        "source": Path(csv_path).name,
        "request": {
            "baselineLots": split_values(request.baseline_lots),
            "correlationLots": split_values(request.correlation_lots),
            "baselineTp": request.baseline_tp,
            "correlationTp": request.correlation_tp,
            "baselineOperations": split_values(request.baseline_operations),
            "correlationOperations": split_values(request.correlation_operations),
            "baselineVids": split_values(request.baseline_vids),
            "correlationVids": split_values(request.correlation_vids),
        },
        "match": {
            "baselineUnits": int(df[VID].nunique()),
            "matchedPairs": int(len(match.pairs)),
            "matchedUnits": int(match.pairs[VID].nunique()) if not match.pairs.empty else 0,
            "baselineOnly": match.baseline_only,
            "baselineOnlyCount": len(match.baseline_only),
            "correlationOnly": match.correlation_only,
            "correlationOnlyCount": len(match.correlation_only),
            "duplicates": match.duplicated,
            "warnings": match.warnings,
        },
        "pairs": [[row[VID], row["_lot_baseline"], row["_lot_correlation"]] for _, row in match.pairs.iterrows()],
        "vmin": group_stats(df, match, groups["vmin"]),
        "ilasVmin": group_stats(df, match, groups["ilas_vmin"]),
        "dts": group_stats(df, match, groups["dts"]),
        "sicc": group_stats(df, match, groups["sicc"], percent=True),
        "bin": bin_stats(df, match, request.good_bin_max),
    }


def _cart_find(export_dir: Path, suffix: str):
    matches = sorted(export_dir.glob(f"*{suffix}"))
    if not matches:
        raise FileNotFoundError(f"Missing CART export *{suffix} in {export_dir}")
    return matches[-1]


def run_cart_export(export_dir: str | Path, request: MatchRequest):
    export_dir = Path(export_dir)
    vmin_path = _cart_find(export_dir, "_Vmin-dt.csv")
    sicc_path = _cart_find(export_dir, "_SICC-dt.csv")
    yield_path = _cart_find(export_dir, "_raw_yield_dt.csv")

    vmin = pd.read_csv(vmin_path, dtype=str, low_memory=False)
    sicc = pd.read_csv(sicc_path, dtype=str, low_memory=False)
    yield_raw = pd.read_csv(yield_path, dtype=str, low_memory=False)

    def cart_numeric(series):
        return pd.to_numeric(series, errors="coerce")

    baseline_lots = split_values(request.baseline_lots)
    correlation_lots = split_values(request.correlation_lots)
    if "Lot Baseline" in vmin.columns:
        baseline_lots = list(dict.fromkeys(baseline_lots + [str(v).strip().upper() for v in vmin["Lot Baseline"].dropna().unique() if str(v).strip()]))
    if "Lot Correlation" in vmin.columns:
        correlation_lots = list(dict.fromkeys(correlation_lots + [str(v).strip().upper() for v in vmin["Lot Correlation"].dropna().unique() if str(v).strip()]))

    def vmin_stats():
        columns = []
        points = {}
        vf = {}
        for grouping, group in vmin.groupby(["Domain", "Freq", "Core", "Vmin_Grouping"] if "Vmin_Grouping" in vmin.columns else ["Domain", "Freq", "Core"], sort=False):
            base = cart_numeric(group["Vmin Baseline"])
            corr = cart_numeric(group["Vmin Correlation"])
            valid = base.notna() & corr.notna()
            base = base[valid]
            corr = corr[valid]
            if not len(base):
                continue
            delta = corr.to_numpy(dtype=float) - base.to_numpy(dtype=float)
            lot_corr = group.loc[valid.index[valid], "Lot Correlation"] if "Lot Correlation" in group.columns else pd.Series([], dtype=str)
            lot_median = {}
            if len(lot_corr):
                tmp = pd.DataFrame({"lot": lot_corr.astype(str).str.strip().str.upper(), "delta": delta})
                lot_median = {lot: round_value(median(vals)) for lot, vals in tmp.groupby("lot")["delta"]}
            fit = fit_line(np.column_stack([base.to_numpy(dtype=float), corr.to_numpy(dtype=float)]))
            domain, freq, core = grouping[:3]
            key = len(columns)
            visual_ids = group.loc[valid.index[valid], "VISUAL_ID"].astype(str).tolist()
            lot_values = lot_corr.astype(str).tolist()
            points[key] = [[round_value(b, 4), round_value(c, 4), i, lot_values[i] if i < len(lot_values) else "", visual_ids[i] if i < len(visual_ids) else ""] for i, (b, c) in enumerate(zip(base.tolist(), corr.tolist()))][:MAX_POINTS]
            columns.append({
                "domain": str(domain), "frequency": float(freq), "core": int(float(core)),
                "label": f"{domain} {freq} GHz c{int(float(core))}",
                "name": str(grouping[-1]) if len(grouping) > 3 else f"{domain}_{freq}_c{int(float(core))}",
                "count": int(len(delta)), "medianBaseline": round_value(median(base)),
                "medianCorrelation": round_value(median(corr)), "medianDelta": round_value(median(delta)),
                "meanDelta": round_value(mean(delta)), "sdDelta": round_value(std(delta)),
                "lotMedian": lot_median, "fit": fit,
            })
            vf.setdefault(str(domain), []).append({"frequency": float(freq), "baseline": round_value(median(base)), "correlation": round_value(median(corr)), "count": int(len(delta))})
        vf = {domain: sorted(rows, key=lambda row: row["frequency"]) for domain, rows in vf.items()}
        return {"columns": columns, "points": points, "vf": vf}

    def sicc_stats():
        columns = []
        points = {}
        vf = {}
        for grouping, group in sicc.groupby(["Domain", "V"], sort=False):
            base = cart_numeric(group["SICC Baseline"])
            corr = cart_numeric(group["SICC Correlation"])
            valid = base.notna() & corr.notna()
            base = base[valid]
            corr = corr[valid]
            if not len(base):
                continue
            delta_pct = np.where(base.to_numpy(dtype=float) != 0, 100.0 * (corr.to_numpy(dtype=float) - base.to_numpy(dtype=float)) / base.to_numpy(dtype=float), np.nan)
            lot_corr = group.loc[valid.index[valid], "Lot Correlation"] if "Lot Correlation" in group.columns else pd.Series([], dtype=str)
            lot_median = {}
            if len(lot_corr):
                tmp = pd.DataFrame({"lot": lot_corr.astype(str).str.strip().str.upper(), "delta": delta_pct})
                lot_median = {lot: round_value(median(vals)) for lot, vals in tmp.groupby("lot")["delta"]}
            visual_ids = group.loc[valid.index[valid], "VISUAL_ID"].astype(str).tolist()
            lot_values = lot_corr.astype(str).tolist()
            key = len(columns)
            points[key] = [[round_value(b, 4), round_value(c, 4), i, lot_values[i] if i < len(lot_values) else "", visual_ids[i] if i < len(visual_ids) else ""] for i, (b, c) in enumerate(zip(base.tolist(), corr.tolist()))][:MAX_POINTS]
            columns.append({"domain": str(grouping[0]), "voltage": str(grouping[1]), "label": f"{grouping[0]} {grouping[1]}", "name": f"{grouping[0]}_{grouping[1]}", "count": int(len(delta_pct)), "medianBaseline": round_value(median(base)), "medianCorrelation": round_value(median(corr)), "medianDelta": round_value(median(delta_pct)), "meanDelta": round_value(mean(delta_pct)), "sdDelta": round_value(std(delta_pct)), "lotMedian": lot_median})
        return {"columns": columns, "points": points, "vf": vf}

    def yield_stats():
        lot_set = sorted(set(yield_raw["Lot"].dropna().astype(str).str.strip().str.upper()) if "Lot" in yield_raw.columns else [])
        lots = []
        for lot in lot_set:
            lot_rows = yield_raw[yield_raw["Lot"].astype(str).str.strip().str.upper() == lot]
            lots.append({"lot": lot, "units": int(lot_rows[VID].nunique()), "fb": int(pd.to_numeric(lot_rows["FB"], errors="coerce").nunique()) if "FB" in lot_rows else None})

        fb_baseline = pd.Series(dtype=float)
        fb_correlation = pd.Series(dtype=float)
        ib_baseline = pd.Series(dtype=float)
        ib_correlation = pd.Series(dtype=float)
        for lot in baseline_lots:
            if lot in lot_set:
                rows = yield_raw[yield_raw["Lot"].astype(str).str.strip().str.upper() == lot]
                if "FB" in rows:
                    fb_baseline = pd.concat([fb_baseline, pd.to_numeric(rows["FB"], errors="coerce")], ignore_index=True)
                if "IB" in rows:
                    ib_baseline = pd.concat([ib_baseline, pd.to_numeric(rows["IB"], errors="coerce")], ignore_index=True)
        for lot in correlation_lots:
            if lot in lot_set:
                rows = yield_raw[yield_raw["Lot"].astype(str).str.strip().str.upper() == lot]
                if "FB" in rows:
                    fb_correlation = pd.concat([fb_correlation, pd.to_numeric(rows["FB"], errors="coerce")], ignore_index=True)
                if "IB" in rows:
                    ib_correlation = pd.concat([ib_correlation, pd.to_numeric(rows["IB"], errors="coerce")], ignore_index=True)

        def pareto(values):
            return {str(int(k)): int(v) for k, v in pd.Series(values).dropna().astype(int).value_counts().to_dict().items()}

        fb_base_map = {}
        ib_base_map = {}
        fb_corr_map = {}
        ib_corr_map = {}
        for lot in baseline_lots:
            rows = yield_raw[yield_raw["Lot"].astype(str).str.strip().str.upper() == lot]
            for _, row in rows.iterrows():
                vid = str(row.get(VID, "")).strip()
                if not vid:
                    continue
                if "FB" in row:
                    fb_base_map[vid] = pd.to_numeric(pd.Series([row["FB"]]), errors="coerce").iloc[0]
                if "IB" in row:
                    ib_base_map[vid] = pd.to_numeric(pd.Series([row["IB"]]), errors="coerce").iloc[0]
        for lot in correlation_lots:
            rows = yield_raw[yield_raw["Lot"].astype(str).str.strip().str.upper() == lot]
            for _, row in rows.iterrows():
                vid = str(row.get(VID, "")).strip()
                if not vid:
                    continue
                if "FB" in row:
                    fb_corr_map[vid] = pd.to_numeric(pd.Series([row["FB"]]), errors="coerce").iloc[0]
                if "IB" in row:
                    ib_corr_map[vid] = pd.to_numeric(pd.Series([row["IB"]]), errors="coerce").iloc[0]

        switch_counts = {name: 0 for name in ("GtB", "BtG", "GtG", "BtB", "Same", "NA")}
        switch_table = {}
        matched_yield_vids = sorted(set(fb_base_map) & set(fb_corr_map))
        for vid in matched_yield_vids:
            base = fb_base_map[vid]
            corr = fb_corr_map[vid]
            if not np.isfinite(base) or not np.isfinite(corr):
                category = "NA"
            else:
                base_good = int(base) == 100
                corr_good = int(corr) == 100
                category = "Same" if int(base) == int(corr) else ("GtB" if base_good and not corr_good else "BtG" if not base_good and corr_good else "GtG" if base_good and corr_good else "BtB")
            switch_counts[category] += 1
            if category not in ("Same", "NA"):
                key = f"{int(base)}>{int(corr)}" if np.isfinite(base) and np.isfinite(corr) else "NA"
                switch_table[key] = switch_table.get(key, 0) + 1

        ib_pareto = {"baseline": pareto(pd.Series(list(ib_base_map.values()))), "correlation": pareto(pd.Series(list(ib_corr_map.values())))}
        fb_pareto = {"baseline": pareto(pd.Series(list(fb_base_map.values()))), "correlation": pareto(pd.Series(list(fb_corr_map.values())))}
        baseline_units = sum(r["units"] for r in lots if r["lot"] in baseline_lots)
        correlation_units = sum(r["units"] for r in lots if r["lot"] in correlation_lots)
        return {"lots": lots, "baselineUnits": baseline_units, "correlationUnits": correlation_units, "functionalPareto": fb_pareto, "interfacePareto": ib_pareto, "switch": switch_counts, "switchTable": switch_table, "matchedYieldUnits": len(matched_yield_vids)}
    pair_rows = vmin[["VISUAL_ID", "Lot Baseline", "Lot Correlation"]].drop_duplicates("VISUAL_ID")
    pair_list = [[row[VID], str(row["Lot Baseline"]).strip() if pd.notna(row["Lot Baseline"]) else "", str(row["Lot Correlation"]).strip() if pd.notna(row["Lot Correlation"]) else ""] for _, row in pair_rows.iterrows()]
    yield_data = yield_stats()

    fb_base = []
    fb_corr = []
    switch_counts = yield_data["switch"]
    switch_table = yield_data["switchTable"]
    return {
        "generated": time.strftime("%Y-%m-%d %H:%M"),
        "source": str(export_dir),
        "mode": "cart-export",
        "request": {"baselineLots": baseline_lots, "correlationLots": correlation_lots, "baselineTp": request.baseline_tp, "correlationTp": request.correlation_tp, "baselineOperations": split_values(request.baseline_operations), "correlationOperations": split_values(request.correlation_operations), "baselineVids": split_values(request.baseline_vids), "correlationVids": split_values(request.correlation_vids)},
        "match": {"baselineUnits": int(vmin["Lot Baseline"].dropna().nunique()), "matchedPairs": int(len(pair_rows)), "matchedUnits": int(pair_rows[VID].nunique()), "baselineOnly": [], "baselineOnlyCount": 0, "correlationOnly": [], "correlationOnlyCount": 0, "duplicates": {"baseline": 0, "correlation": 0}, "warnings": []},
        "pairs": pair_list,
        "vmin": vmin_stats(),
        "ilasVmin": {"columns": [], "points": {}, "vf": {}},
        "dts": {"columns": [], "points": {}, "vf": {}},
        "sicc": sicc_stats(),
        "bin": {"pairs": [], "functionalPairs": None, "switch": switch_counts, "switchTable": switch_table, "pareto": {"interface": {"baseline": yield_data["interfacePareto"]["baseline"], "correlation": yield_data["interfacePareto"]["correlation"]}, "functional": {"baseline": yield_data["functionalPareto"]["baseline"], "correlation": yield_data["functionalPareto"]["correlation"]}}, "goodBinMax": request.good_bin_max},
        "yieldData": yield_data,
    }


def main():
    parser = argparse.ArgumentParser(description="Pass-1 Yield/Vmin/SICC correlation engine")
    parser.add_argument("--input-csv", required=True)
    parser.add_argument("--baseline-lots", nargs="*", default=[])
    parser.add_argument("--correlation-lots", nargs="*", default=[])
    parser.add_argument("--baseline-tp", default="")
    parser.add_argument("--correlation-tp", default="")
    parser.add_argument("--baseline-operation", nargs="*", default=[])
    parser.add_argument("--correlation-operation", nargs="*", default=[])
    parser.add_argument("--baseline-vids", nargs="*", default=[])
    parser.add_argument("--correlation-vids", nargs="*", default=[])
    parser.add_argument("--output-json")
    args = parser.parse_args()

    request = MatchRequest(
        baseline_lots=args.baseline_lots,
        correlation_lots=args.correlation_lots,
        baseline_tp=args.baseline_tp,
        correlation_tp=args.correlation_tp,
        baseline_operations=args.baseline_operation,
        correlation_operations=args.correlation_operation,
        baseline_vids=args.baseline_vids,
        correlation_vids=args.correlation_vids,
    )
    data = run(args.input_csv, request)
    text = json.dumps(data, allow_nan=False)
    if args.output_json:
        Path(args.output_json).write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
