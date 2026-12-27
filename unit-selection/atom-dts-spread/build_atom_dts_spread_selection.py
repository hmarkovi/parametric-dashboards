"""Select candidate units by Atom-vs-Atom DTS spread (sensor-level OCC_DTS test).

Input is the AQUA raw export of the test
IPC::SCN_ATOM_CX816::ATSPEED_ATOM_VMIN_K_F5XATLO_X_AT_F7_4600_OCC_DTS (Classhot, operation 6248).
TEST_RESULT is a pipe-separated string "A0S0:98.0|...|C0S3:..." with Atom cores A0-A3.

Per unit, T_a is the mean of all sensors of Atom a. Two metrics are derived:
  hot_excess = hottest Atom - median of the other three Atoms (one Atom clearly hotter)
  range      = hottest Atom - coolest Atom
Groups (candidates only, population = all other units in the raw files):
  HOT      5 units with the largest hot_excess (>= population P97.5 when enough qualify)
  UNIFORM  5 units with all four Atoms inside the population P25-P75 band of that Atom,
           ranked by the smallest range

Nothing outside --out-dir is written.
"""

from __future__ import annotations

import argparse
import html
import re
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

TEST = "IPC::SCN_ATOM_CX816::ATSPEED_ATOM_VMIN_K_F5XATLO_X_AT_F7_4600_OCC_DTS"
ATOMS = ["A0", "A1", "A2", "A3"]
SENSOR = re.compile(r"^(A[0-3])S(\d+)$")
ATOM_COLORS = {"A0": "#1261a0", "A1": "#008f85", "A2": "#bc6c25", "A3": "#7952b3"}
HOT_COLOR, UNI_COLOR = "#d6204b", "#1b9e4b"


def column(frame: pd.DataFrame, *names: str) -> str:
    norm = {re.sub(r"[^a-z0-9]", "", str(c).lower()): c for c in frame.columns}
    for name in names:
        key = re.sub(r"[^a-z0-9]", "", name.lower())
        if key in norm:
            return norm[key]
    raise ValueError(f"Missing column; expected one of {names}, found {list(frame.columns)}")


def load_raw(paths: list[Path]) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Return (per-unit Atom means, long sensor table, load stats). Ambiguous retests are dropped."""
    frames = []
    for path in paths:
        raw = pd.read_csv(path, dtype=str, keep_default_na=False, low_memory=False)
        vid, test = column(raw, "VISUAL_ID"), column(raw, "TEST_NAME")
        val, lot = column(raw, "TEST_RESULT"), column(raw, "LOTFROMFS")
        raw = raw.loc[raw[test].str.strip().eq(TEST), [vid, lot, val]].copy()
        raw.columns = ["unit", "lot", "raw"]
        raw["source"] = path.name
        frames.append(raw)
    raw = pd.concat(frames, ignore_index=True)
    for key in ("unit", "lot", "raw"):
        raw[key] = raw[key].str.strip()
    raw["unit"] = raw["unit"].str.upper()
    raw = raw[raw.raw.ne("")].drop_duplicates(["unit", "lot", "raw"])
    stats = {"unit_rows": int(raw[["unit", "lot"]].drop_duplicates().shape[0])}
    conflict = raw.groupby(["unit", "lot"]).raw.nunique()
    conflict = conflict[conflict.gt(1)].index
    stats["ambiguous_retests_dropped"] = len(conflict)
    raw = raw.set_index(["unit", "lot"])
    raw = raw.loc[~raw.index.isin(conflict)].reset_index().drop_duplicates(["unit", "lot"])
    records = []
    for r in raw.itertuples(index=False):
        for token in r.raw.split("|"):
            name, sep, text = token.partition(":")
            m = SENSOR.fullmatch(name.strip())
            if not sep or not m:
                continue
            try:
                v = float(text)
            except ValueError:
                continue
            if np.isfinite(v):
                records.append((r.unit, r.lot, r.source, m.group(1), int(m.group(2)), v))
    long = pd.DataFrame(records, columns=["unit", "lot", "source", "atom", "sensor", "dts"])
    wide = long.pivot_table(index=["unit", "lot", "source"], columns="atom", values="dts", aggfunc="mean")
    n = long.pivot_table(index=["unit", "lot", "source"], columns="atom", values="dts", aggfunc="size")
    mx = long.pivot_table(index=["unit", "lot", "source"], columns="atom", values="dts", aggfunc="max")
    wide.columns = [f"T_{a}" for a in wide.columns]
    n.columns = [f"n_{a}" for a in n.columns]
    mx.columns = [f"max_{a}" for a in mx.columns]
    units = wide.join(n).join(mx).reset_index()
    need = [f"T_{a}" for a in ATOMS]
    stats["units_parsed"] = len(units)
    stats["units_all_four_atoms"] = int(units[need].notna().all(axis=1).sum())
    units = units.dropna(subset=need).reset_index(drop=True)
    return units, long, stats


def add_metrics(units: pd.DataFrame) -> pd.DataFrame:
    t = units[[f"T_{a}" for a in ATOMS]].to_numpy()
    order = np.argsort(-t, axis=1)
    hot_idx = order[:, 0]
    rows = np.arange(len(t))
    others = np.take_along_axis(t, order[:, 1:], axis=1)
    units = units.copy()
    units["hot_atom"] = [ATOMS[i] for i in hot_idx]
    units["cool_atom"] = [ATOMS[i] for i in order[:, -1]]
    units["hot_excess"] = t[rows, hot_idx] - np.median(others, axis=1)
    units["range"] = t.max(axis=1) - t.min(axis=1)
    units["mean_T"] = t.mean(axis=1)
    units["pair_delta"] = (t[:, 0] + t[:, 2] - t[:, 1] - t[:, 3]) / 2
    return units


def pick_hot(cand: pd.DataFrame, pop: pd.DataFrame, k: int, per_atom: int) -> tuple[pd.DataFrame, float, str]:
    thr = float(np.percentile(pop.hot_excess, 97.5))
    ranked = cand.sort_values("hot_excess", ascending=False)
    pool = ranked[ranked.hot_excess >= thr]
    note = f"candidates at or above population P97.5 hot_excess ({thr:.2f} C): {len(pool)}"
    if len(pool) < k:
        pool = ranked
        note += "; fewer than requested, relaxed to the top candidates"
    chosen, atoms, lots, units = [], {}, set(), set()
    # pass 1: cap per hot Atom and one per lot; pass 2: cap only; pass 3: no limits
    for cap, one_lot in ((True, True), (True, False), (False, False)):
        for row in pool.itertuples():
            if len(chosen) == k:
                break
            if row.unit in units:
                continue
            if cap and atoms.get(row.hot_atom, 0) >= per_atom:
                continue
            if one_lot and row.lot in lots:
                continue
            chosen.append(row)
            units.add(row.unit)
            atoms[row.hot_atom] = atoms.get(row.hot_atom, 0) + 1
            lots.add(row.lot)
    note += f"; hot Atom mix of selected: {atoms}; hot Atom mix of pool: {pool.hot_atom.value_counts().to_dict()}"
    return cand.loc[[c.Index for c in chosen]], thr, note


def pick_uniform(cand: pd.DataFrame, pop: pd.DataFrame, k: int, exclude: set) -> tuple[pd.DataFrame, str]:
    q = {a: (np.percentile(pop[f"T_{a}"], 25), np.percentile(pop[f"T_{a}"], 75)) for a in ATOMS}
    ok = pd.Series(True, index=cand.index)
    for a in ATOMS:
        ok &= cand[f"T_{a}"].between(*q[a])
    pool = cand[ok & ~cand.unit.isin(cand.loc[list(exclude), "unit"])].copy()
    pool["_dist"] = sum((pool[f"T_{a}"] - pop[f"T_{a}"].median()).abs() for a in ATOMS)
    pool = pool.sort_values(["range", "_dist"])
    note = "candidates with every Atom inside the population P25-P75 band of that Atom: " + str(len(pool))
    chosen, lots, units = [], set(), set()
    for strict in (True, False):
        for idx, row in pool.iterrows():
            if len(chosen) == k:
                break
            if row.unit in units or (strict and row.lot in lots):
                continue
            chosen.append(idx)
            units.add(row.unit)
            lots.add(row.lot)
    return cand.loc[chosen], note


def make_figures(pop, cand, hot, uni, long) -> str:
    # 1) Atom means, population distribution plus selected units
    f1 = go.Figure()
    for a in ATOMS:
        f1.add_trace(go.Violin(x=[a] * len(pop), y=pop[f"T_{a}"], name="Population", legendgroup="pop",
                               showlegend=(a == "A0"), line_color="#8a8f98", fillcolor="rgba(160,165,175,0.30)",
                               meanline_visible=False, box_visible=True, points=False, width=0.9))
    for frame, color, label in ((hot, HOT_COLOR, "HOT spread"), (uni, UNI_COLOR, "UNIFORM")):
        for i, r in enumerate(frame.itertuples()):
            f1.add_trace(go.Scatter(
                x=ATOMS, y=[getattr(r, f"T_{a}") for a in ATOMS], mode="lines+markers", name=label,
                legendgroup=label, showlegend=(i == 0), line=dict(color=color, width=2.2),
                marker=dict(size=9, color=color, line=dict(color="#111", width=1)),
                hovertemplate=f"{r.unit}<br>Lot {r.lot}<br>Atom %{{x}}: %{{y:.2f}} C<br>"
                              f"hot atom {r.hot_atom}, hot_excess {r.hot_excess:.2f} C, range {r.range:.2f} C<extra></extra>"))
    f1.update_layout(template="plotly_white", height=620, violinmode="overlay",
                     title="Mean Atom DTS per unit (C): population distribution and the 10 selected units",
                     yaxis_title="Mean DTS of the Atom's sensors (C)", xaxis_title="Atom", legend=dict(orientation="h", y=1.06))

    # 2) Hot-excess vs range scatter
    f2 = go.Figure()
    f2.add_trace(go.Scattergl(x=pop["range"], y=pop["hot_excess"], mode="markers", name="Population",
                              marker=dict(size=4, color="rgba(150,155,165,0.45)"),
                              customdata=np.column_stack([pop.unit, pop.lot, pop.hot_atom]),
                              hovertemplate="%{customdata[0]}<br>Lot %{customdata[1]}<br>hot atom %{customdata[2]}"
                                            "<br>range %{x:.2f}<br>hot_excess %{y:.2f}<extra></extra>"))
    f2.add_trace(go.Scattergl(x=cand["range"], y=cand["hot_excess"], mode="markers", name="Candidates (766 list)",
                              marker=dict(size=5, color="rgba(18,97,160,0.55)"),
                              customdata=np.column_stack([cand.unit, cand.lot, cand.hot_atom]),
                              hovertemplate="%{customdata[0]}<br>Lot %{customdata[1]}<br>hot atom %{customdata[2]}"
                                            "<br>range %{x:.2f}<br>hot_excess %{y:.2f}<extra></extra>"))
    for frame, color, label, sym in ((hot, HOT_COLOR, "HOT spread", "diamond"), (uni, UNI_COLOR, "UNIFORM", "square")):
        f2.add_trace(go.Scatter(x=frame["range"], y=frame["hot_excess"], mode="markers+text", name=label,
                                text=frame.unit.str[-6:], textposition="top center",
                                marker=dict(size=13, color=color, symbol=sym, line=dict(color="#111", width=1.5)),
                                customdata=np.column_stack([frame.unit, frame.lot, frame.hot_atom]),
                                hovertemplate="%{customdata[0]}<br>Lot %{customdata[1]}<br>hot atom %{customdata[2]}"
                                              "<br>range %{x:.2f}<br>hot_excess %{y:.2f}<extra></extra>"))
    f2.update_layout(template="plotly_white", height=560, title="Atom spread metrics per unit",
                     xaxis_title="range: hottest - coolest Atom (C)",
                     yaxis_title="hot_excess: hottest Atom - median of the other three (C)", legend=dict(orientation="h", y=1.06))

    # 3) Per-sensor profile of the 10 selected units
    sel = pd.concat([hot.assign(group="HOT"), uni.assign(group="UNIFORM")])
    f3 = make_subplots(rows=2, cols=5, shared_yaxes=True, horizontal_spacing=0.02, vertical_spacing=0.14,
                       subplot_titles=[f"{r.group} {r.unit}" for r in sel.itertuples()])
    for i, r in enumerate(sel.itertuples()):
        d = long[(long.unit == r.unit) & (long.lot == r.lot)]
        for a in ATOMS:
            da = d[d.atom == a].sort_values("sensor")
            f3.add_trace(go.Scatter(x=da.sensor, y=da.dts, mode="lines+markers", name=a, legendgroup=a,
                                    showlegend=(i == 0), line=dict(color=ATOM_COLORS[a], width=1.6),
                                    marker=dict(size=5),
                                    hovertemplate=f"{r.unit} {a} sensor %{{x}}: %{{y:.1f}} C<extra></extra>"),
                         row=i // 5 + 1, col=i % 5 + 1)
    f3.update_layout(template="plotly_white", height=620, title="Sensor-level DTS of the selected units, one line per Atom",
                     legend=dict(orientation="h", y=1.1))
    f3.update_xaxes(title_text="sensor index", title_font_size=10)
    f3.update_yaxes(title_text="DTS (C)", col=1)

    parts = [f.to_html(full_html=False, include_plotlyjs=("cdn" if i == 0 else False)) for i, f in enumerate((f1, f2, f3))]
    return "\n".join(parts)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raw", nargs="+", required=True, type=Path, help="AQUA raw CSV export(s) of the OCC_DTS test")
    ap.add_argument("--candidates", required=True, type=Path, help="Text file, one candidate visual ID per line")
    ap.add_argument("--out-dir", required=True, type=Path)
    ap.add_argument("--stem", default="atom_dts_spread")
    ap.add_argument("--n-hot", type=int, default=5)
    ap.add_argument("--n-uniform", type=int, default=5)
    ap.add_argument("--max-per-hot-atom", type=int, default=2)
    a = ap.parse_args()

    cands = {l.strip().upper() for l in a.candidates.read_text().splitlines() if l.strip()}
    units, long, stats = load_raw(a.raw)
    units = add_metrics(units)
    units["is_candidate"] = units.unit.isin(cands)
    cand = units[units.is_candidate].reset_index(drop=True)
    pop = units[~units.is_candidate].reset_index(drop=True)
    long = long[long.unit.isin(units.unit)]
    print(f"parse stats: {stats}; candidates with 4 Atoms: {len(cand)} of {len(cands)}; population: {len(pop)}")
    print("population median per Atom:", {x: round(pop[f'T_{x}'].median(), 2) for x in ATOMS})
    print("population hot_excess/range percentiles (50/75/97.5):",
          [round(float(np.percentile(pop.hot_excess, p)), 2) for p in (50, 75, 97.5)],
          [round(float(np.percentile(pop['range'], p)), 2) for p in (50, 75, 97.5)])

    hot, thr, hot_note = pick_hot(cand, pop, a.n_hot, a.max_per_hot_atom)
    uni, uni_note = pick_uniform(cand, pop, a.n_uniform, set(hot.index))
    print(hot_note)
    print(uni_note)

    pop_sorted = pop.hot_excess.sort_values().to_numpy()
    pop_range = pop["range"].sort_values().to_numpy()
    cand = cand.copy()
    cand["hot_excess_pop_pct"] = np.searchsorted(pop_sorted, cand.hot_excess) / len(pop_sorted) * 100
    cand["range_pop_pct"] = np.searchsorted(pop_range, cand["range"]) / len(pop_range) * 100
    cand["group"] = ""
    cand.loc[hot.index, "group"] = "HOT"
    cand.loc[uni.index, "group"] = "UNIFORM"

    a.out_dir.mkdir(parents=True, exist_ok=True)
    keep = ["group", "unit", "lot", "hot_atom", "cool_atom", "hot_excess", "range", "mean_T", "pair_delta",
            *[f"T_{x}" for x in ATOMS], *[f"n_{x}" for x in ATOMS], "hot_excess_pop_pct", "range_pop_pct"]
    sel = cand[cand.group.ne("")][keep].sort_values(["group", "hot_excess"], ascending=[True, False])
    sel.round(3).to_csv(a.out_dir / f"{a.stem}_selected_units.csv", index=False)
    cand[keep].sort_values("hot_excess", ascending=False).round(3).to_csv(a.out_dir / f"{a.stem}_all_candidates.csv", index=False)
    pop_summary = pd.DataFrame({
        "metric": [f"T_{x}" for x in ATOMS] + ["hot_excess", "range"],
        "p2.5": [np.percentile(pop[c], 2.5) for c in [f"T_{x}" for x in ATOMS] + ["hot_excess", "range"]],
        "p25": [np.percentile(pop[c], 25) for c in [f"T_{x}" for x in ATOMS] + ["hot_excess", "range"]],
        "median": [pop[c].median() for c in [f"T_{x}" for x in ATOMS] + ["hot_excess", "range"]],
        "p75": [np.percentile(pop[c], 75) for c in [f"T_{x}" for x in ATOMS] + ["hot_excess", "range"]],
        "p97.5": [np.percentile(pop[c], 97.5) for c in [f"T_{x}" for x in ATOMS] + ["hot_excess", "range"]],
    })
    pop_summary.round(3).to_csv(a.out_dir / f"{a.stem}_population_summary.csv", index=False)

    figs = make_figures(pop, cand, hot, uni, long)
    table = sel.round(2).to_html(index=False, classes="t", border=0)
    page = f"""<!doctype html><html><head><meta charset="utf-8"><title>Atom DTS spread unit selection</title>
<style>body{{font-family:Segoe UI,Arial,sans-serif;margin:24px;max-width:1500px}}
.t{{border-collapse:collapse;font-size:12px}}.t td,.t th{{border:1px solid #ccd;padding:3px 7px;text-align:right}}
.t th{{background:#eef}}small{{color:#555}}</style></head><body>
<h2>Atom-vs-Atom DTS spread: unit selection</h2>
<p><small>Test {html.escape(TEST)}. Per-Atom value = mean of that Atom's sensors.
hot_excess = hottest Atom minus median of the other three; range = hottest minus coolest Atom.
Population: {len(pop)} units (all other units in the raw exports); candidates: {len(cand)} units with all four Atoms.
HOT: {html.escape(hot_note)}. UNIFORM: {html.escape(uni_note)}.</small></p>
{table}
{figs}
</body></html>"""
    out = a.out_dir / f"{a.stem}_selection.html"
    out.write_text(page, encoding="utf-8")
    print(sel.round(2).to_string(index=False))
    print("HTML:", out)


if __name__ == "__main__":
    main()
