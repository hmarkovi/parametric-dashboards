"""Build the NVLAX Sort CDYN report (self-contained HTML) from the Sort CDYN store.

The report is a sibling of the PET-SICC report: one offline HTML file with embedded Plotly and the per-die data,
so every statistic is computed in the browser over ALL dies (no sampling).

    python build_sort_cdyn_html.py [--out SORT_CDYN_LATEST.html] [--config sort_cdyn_config.json]

Tabs: Data description | Statistics (V1 default, V2 toggle) | Trends (material shifts) | Pre-Si compare | Data & sources
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import html
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import sort_cdyn_store as store  # noqa: E402

TEMPLATE = HERE / "sort_cdyn_template.html"
ROUND = 5


# ---- per-die series -----------------------------------------------------------------------------------------
def canonical_instances(df: pd.DataFrame, cat: pd.DataFrame, cfg: dict) -> tuple[pd.DataFrame, list[dict]]:
    """Canonical value per (domain, sub, V, instance): LC when present, else OG (config curation.canonical).
    Returns (frame of canonical instance columns keyed 'domain|sub|V|inst', variant-agreement rows)."""
    tol = float(cfg["curation"]["variant_rel_tol"])
    out, agree = {}, []
    for logical, grp in cat.groupby("logical"):
        cols = {r.var: r.core for r in grp.itertuples()}
        if "LC" in cols or "OG" in cols:
            lc = df[cols["LC"]] if "LC" in cols and cols["LC"] in df else None
            og = df[cols["OG"]] if "OG" in cols and cols["OG"] in df else None
            primary = lc if lc is not None else og
            if lc is not None and og is not None:
                out[logical] = lc.combine_first(og)
                both = lc.notna() & og.notna()
                rel = (lc[both] - og[both]).abs() / lc[both].abs()
                agree.append({"logical": logical, "both": int(both.sum()), "mismatch": int((rel > tol).sum()),
                              "max_rel_diff": float(rel.max()) if both.any() else 0.0,
                              "lc_only": int((lc.notna() & og.isna()).sum()),
                              "og_only": int((og.notna() & lc.isna()).sum())})
            else:
                out[logical] = primary
        else:
            core = grp.iloc[0]["core"]
            out[logical] = df[core]
    return pd.DataFrame(out), agree


def build_series(df: pd.DataFrame, cat: pd.DataFrame, cfg: dict):
    """Per-die series: mean over the domain's instances of the canonical instance value.
    Returns ({'domain|sub|V': Series}, agreement rows, instance counts)."""
    inst_df, agree = canonical_instances(df, cat, cfg)
    meta = cat.drop_duplicates("logical").set_index("logical")
    series, ninst = {}, {}
    groups: dict[str, list[str]] = {}
    for logical, r in meta.iterrows():
        groups.setdefault(f"{r['domain']}|{r['sub']}|{r['v']}", []).append(logical)
    for key, logicals in groups.items():
        series[key] = inst_df[logicals].mean(axis=1, skipna=True)
        ninst[key] = len(logicals)
    return series, agree, ninst


# ---- Pre-Si reference ----------------------------------------------------------------------------------------
def read_presi(cfg: dict) -> dict:
    """{'file','V1':{domain: value},'V2':{...},'source'} from the newest Pre-Si workbook, else the config fallback."""
    pc = cfg["presi"]
    fb = {"V1": dict(pc["fallback_v1"]), "V2": dict(pc["fallback_v2"]), "file": "", "source": "config fallback"}
    try:
        import openpyxl
        files = sorted(glob.glob(str(Path(cfg["paths"]["presi_dir"]) / cfg["paths"]["presi_glob"])),
                       key=os.path.getmtime)
        files = [f for f in files if not os.path.basename(f).startswith("~$")]
        if not files:
            return fb
        wb = openpyxl.load_workbook(files[-1], data_only=True, read_only=True)
        ws = wb[cfg["paths"]["presi_sheet"]]
        got: dict[str, dict] = {"V1": {}, "V2": {}}
        for r in ws.iter_rows(min_row=1, max_row=600, values_only=True):
            if len(r) < 6 or r[0] is None or r[1] is None:
                continue
            if str(r[0]).strip().lower() != pc["socket"].lower() or str(r[1]).strip().upper() != pc["parameter"]:
                continue
            v, val = str(r[3]).strip().upper(), r[5]
            if v in got and isinstance(val, (int, float)):
                got[v][str(r[2]).strip()] = float(val)
        wb.close()
        if got["V1"] and got["V2"]:
            return {**got, "file": os.path.basename(files[-1]), "source": "workbook"}
    except Exception as exc:  # noqa: BLE001 - the report must still build from the fallback
        fb["source"] = f"config fallback ({type(exc).__name__}: {exc})"
    return fb


# ---- payload -------------------------------------------------------------------------------------------------
def _num_list(s: pd.Series) -> list:
    return [None if not np.isfinite(x) else round(float(x), ROUND) for x in s.to_numpy(dtype="float64")]


def _codes(s: pd.Series, order: list[str]) -> list[int]:
    idx = {k: i for i, k in enumerate(order)}
    return [idx.get(str(x), -1) for x in s.astype("string").fillna("(none)")]


def _chrono_order(df: pd.DataFrame, col: str) -> list[str]:
    g = df.assign(_k=df[col].astype("string").fillna("(none)")).groupby("_k")["SORT_END"].min().sort_values()
    return [str(k) for k in g.index]


def _html_table(df: pd.DataFrame, fmt: dict | None = None) -> str:
    if df.empty:
        return "<p class='muted'>none</p>"
    d = df.copy()
    for c, f in (fmt or {}).items():
        if c in d:
            d[c] = d[c].map(lambda v, f=f: "" if pd.isna(v) else f.format(v))
    return d.to_html(index=False, classes="tbl", border=0, escape=True, na_rep="")


def build_payload(cfg: dict, now: dt.datetime | None = None) -> dict:
    now = now or dt.datetime.now(dt.timezone.utc)
    ledger = store.read_ledger(cfg)
    series_defs, dies, dict_, tables = [], {}, {}, {}
    token_rows, agree_rows, prog_rows = [], [], []
    summary_rows = []
    for d, dcfg in cfg["dielets"].items():
        df = store.read_store(cfg, d)
        if df.empty:
            continue
        df["SORT_END"] = pd.to_datetime(df["SORT_END"], utc=True)
        tokens = [c for c in df.columns if c not in store.META]
        cat, _ = store.build_catalog(tokens, d, cfg)
        series, agree, ninst = build_series(df, cat, cfg)
        for a in agree:
            agree_rows.append({"dielet": d, **a})
        for key, s in series.items():
            domain, sub, v = key.split("|")
            sid = f"{d}|{domain}|{sub}"
            if not any(x["id"] == sid for x in series_defs):
                series_defs.append({"id": sid, "dielet": d, "domain": domain, "sub": sub,
                                    "n_inst": ninst[key],
                                    "label": f"{d} {domain}" + (f" {sub}" if sub not in ("PTH", "CALCPP", "ARW") else ""),
                                    "presi_domain": cfg["presi"]["domain_map"].get(domain)})
        for r in cat.itertuples():
            col = df[r.core]
            token_rows.append({"dielet": d, "token": r.core, "domain": r.domain, "sub": r.sub, "V": r.v,
                               "variant": r.var, "n": int(col.notna().sum()),
                               "median": float(col.median()) if col.notna().any() else np.nan,
                               "std": float(col.std()) if col.notna().sum() > 1 else np.nan})
        order = {k: _chrono_order(df, c) for k, c in
                 (("prog", "PROGRAM"), ("dev", "DEVREVSTEP"), ("lot", "SORT_LOT"))}
        order["wk"] = sorted(df["SORT_WEEK"].dropna().astype(str).unique())
        dict_[d] = order
        dies[d] = {"n": int(len(df)),
                   "prog": _codes(df["PROGRAM"], order["prog"]), "dev": _codes(df["DEVREVSTEP"], order["dev"]),
                   "lot": _codes(df["SORT_LOT"], order["lot"]), "wk": _codes(df["SORT_WEEK"], order["wk"]),
                   "v": {k: _num_list(s) for k, s in series.items()}}
        last = df["SORT_END"].max()
        summary_rows.append({"dielet": d, "label": dcfg["label"], "units": int(len(df)),
                             "programs": int(df["PROGRAM"].nunique()), "devrevsteps": int(df["DEVREVSTEP"].nunique()),
                             "sort_lots": int(df["SORT_LOT"].nunique()), "weeks": int(df["SORT_WEEK"].nunique()),
                             "first_end": df["SORT_END"].min().strftime("%Y-%m-%d"),
                             "last_end": last.strftime("%Y-%m-%d"),
                             "age_days": round((now - last.to_pydatetime()).total_seconds() / 86400.0, 1),
                             "reached_class_pct": round(100.0 * float(df["REACHED_CLASS"].mean()), 1)})
        g = df.groupby(["PROGRAM", "DEVREVSTEP"], dropna=False).agg(
            units=("DIE_KEY", "size"), lots=("SORT_LOT", "nunique"), first=("SORT_END", "min"),
            last=("SORT_END", "max")).reset_index()
        g.insert(0, "dielet", d)
        g["first"] = g["first"].dt.strftime("%Y-%m-%d")
        g["last"] = g["last"].dt.strftime("%Y-%m-%d")
        prog_rows.append(g.sort_values("first"))
    dom_order = {k: i for i, k in enumerate(cfg.get("domain_order", ["Core", "Atom", "GT", "SA-Atom"]))}
    series_defs.sort(key=lambda s: (dom_order.get(s["domain"], 99), s["sub"]))
    prog_df = pd.concat(prog_rows, ignore_index=True) if prog_rows else pd.DataFrame()
    tok_df = pd.DataFrame(token_rows)
    agree_df = pd.DataFrame(agree_rows)
    sum_df = pd.DataFrame(summary_rows)

    runs = []
    for run in ledger.get("runs", [])[-12:]:
        for d, r in run.get("dielets", {}).items():
            c = r.get("curation", {})
            runs.append({"finished": run.get("finished", ""), "source": run.get("source", ""), "dielet": d,
                         "partitions": f"{run.get('partitions_changed', 0)}/{run.get('partitions_total', 0)}",
                         "rows_added": r.get("rows_added", 0), "rows_replaced": r.get("rows_replaced", 0),
                         "duplicates_dropped": c.get("duplicate_die_rows_dropped", 0),
                         "no_cdyn_value": c.get("rows_no_cdyn_value", 0),
                         "nonpositive_cells": c.get("nonpositive_or_nonfinite_cells", 0)})
    tables["summary"] = _html_table(sum_df)
    tables["programs"] = _html_table(prog_df)
    tables["tokens"] = _html_table(tok_df, {"median": "{:.4f}", "std": "{:.4f}"})
    tables["agreement"] = _html_table(agree_df, {"max_rel_diff": "{:.2e}"})
    tables["runs"] = _html_table(pd.DataFrame(runs))
    tables["unmapped"] = _html_table(pd.DataFrame(
        [{"dielet": d, "token": t} for d, ts in ledger.get("unmapped_tokens", {}).items() for t in ts]))

    fresh = cfg["freshness"]
    worst = float(sum_df["age_days"].max()) if not sum_df.empty else float("inf")
    level = "stale" if worst > fresh["stale_days"] else ("warn" if worst > fresh["warn_days"] else "ok")
    presi = read_presi(cfg)
    return {
        "built": now.strftime("%Y-%m-%d %H:%M UTC"),
        "config_version": cfg.get("config_version"),
        "freshness": {"level": level, "worst_age_days": worst},
        "reached_class_pct": float(sum_df["reached_class_pct"].min()) if not sum_df.empty else 0.0,
        "shift": cfg["shift"], "voltage": cfg["voltage"],
        "series": series_defs, "dict": dict_, "dies": dies,
        "presi": {"V1": presi["V1"], "V2": presi["V2"], "file": presi["file"], "source": presi["source"],
                  "s2t": cfg["presi"]["s2t_static"], "s2t_note": cfg["presi"].get("s2t_note", "")},
        "dielet_labels": {d: c["label"] for d, c in cfg["dielets"].items()},
        "tables": tables,
        "paths": {"sort_store": cfg["paths"]["sort_store"], "class_store": cfg["paths"]["class_store"]},
        "config_json": json.dumps({k: v for k, v in cfg.items() if not k.startswith("_")}, indent=1,
                                  default=str).replace("&", "&amp;").replace("<", "&lt;"),
    }


# ---- render --------------------------------------------------------------------------------------------------
def render(payload: dict, template: Path, out: Path) -> Path:
    from plotly.offline import get_plotlyjs
    tpl = Path(template).read_text(encoding="utf-8")
    for token in ("/*PLOTLYJS*/", "/*DATA*/"):
        if tpl.count(token) != 1:
            raise ValueError(f"template must contain {token} exactly once")
    data = json.dumps(payload, separators=(",", ":"), allow_nan=False).replace("</", "<\\/")
    page = tpl.replace("/*PLOTLYJS*/", get_plotlyjs().replace("</script", "<\\/script"), 1).replace(
        "/*DATA*/", data, 1)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".building")
    tmp.write_text(page, encoding="utf-8")
    os.replace(tmp, out)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--config", default=None)
    ap.add_argument("--template", default=str(TEMPLATE))
    ap.add_argument("--out", default=None, help="default: <published_dir>/SORT_CDYN_LATEST.html")
    a = ap.parse_args(argv)
    cfg = store.load_config(a.config)
    out = Path(a.out) if a.out else Path(cfg["paths"]["published_dir"]) / "SORT_CDYN_LATEST.html"
    payload = build_payload(cfg)
    if not payload["dies"]:
        print("Sort store is empty; run sort_cdyn_store.py ingest-class-store first", file=sys.stderr)
        return 2
    render(payload, Path(a.template), out)
    print(f"{out}  ({out.stat().st_size / 1e6:.1f} MB; "
          + ", ".join(f"{d}={v['n']}" for d, v in payload["dies"].items()) + " dies)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
