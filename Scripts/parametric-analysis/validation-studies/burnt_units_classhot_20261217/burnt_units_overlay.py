"""Overlay of the NVL-AX burnt-unit task-force units on the Classhot Atom/Core DTS reports.

Source of the unit list: task-force mail (CSAM results of 16 Dec, 17 Nov and 3 Dec, 2026).
Input: an AQUA Classhot raw export (VISUAL_ID, LOTFROMFS, TEST_NAME, TEST_RESULT, ...) for these units,
pulled with every ``*DTS*`` test.  Nothing here modifies the population data used by the main reports.
"""

from __future__ import annotations

import html
import re
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go

ATOM = re.compile(r"^A(\d+)S(\d+)$")
CORE = re.compile(r"^C(\d+)S(\d+)$")
STRING = re.compile(r"^[A-Za-z0-9_]+:-?\d")

# unit -> (group, CSAM result, description from the mail)
BURNT = {
    "D6EK776700528": ("1. Bin 1902 Classhot", "ATOM burn", "DRV_RESET fail; dead on ATOM2"),
    "D6EK776700529": ("1. Bin 1902 Classhot", "ATOM burn", "Same burn location"),
    "D6EK776700638": ("1. Bin 1902 Classhot", "ATOM burn", "Same burn location"),
    "D6EK776701136": ("1. Bin 1902 Classhot", "ATOM burn", "Same burn location"),
    "D67Y1M9600189": ("1. Bin 1902 Classhot", "ATOM burn", "Same burn location"),
    "D6FV249100461": ("1. Bin 1902 Classhot", "ATOM + 2 core burns", "Image in mail"),
    "D6FV249100509": ("1. Bin 1902 Classhot", "ATOM burn", "Representative of the other six"),
    "D6GR881200063": ("2. LU stress", "Burn spot", "Signal LU; DLVR screen fail; burn at SFC_ATOMSLICE1/ATOML"),
    "D6GR881200223": ("2. LU stress", "Burn spot", "Signal LU; DLVR screen fail; burn at SFC_ATOMSLICE1/ATOML"),
    "D6GR881200289": ("2. LU stress", "Burn spot", "Supply LU; DLVR screen fail; burn at SFC_ATOMSLICE1/ATOML"),
    "D6GR881200291": ("2. LU stress", "Burn spot", "Supply LU; DLVR ANAMEAS fail; burn at SFC_ATOMSLICE1/ATOML"),
    "D6H0J17500517": ("2. LU stress", "Burn spot", "Supply LU; FUN_ATOM fail then VCCIA continuity fail; burn at SFC_ATOMSLICE1/ATOML"),
    "D6GS936400156": ("3. High-TDP (MRS 1367373)", "Burn spot", "Burn on ATOMSLICE1/ATOML"),
    "D6GR881200089": ("Listed, no description in mail", "not stated", "Listed as damaged; no CSAM result given"),
    "D6GR881200048": ("Listed, no description in mail", "not stated", "Listed as damaged; no CSAM result given"),
}
CLEAN = {
    "D6H0J17500707": ("2. LU stress", "Clean", "Supply LU; BGREF TEMPCOEFF10 fail (reference, not burnt)"),
    "D6H0J17500505": ("2. LU stress", "Clean", "UNIT_INFO_DECODE fuse fail (reference, not burnt)"),
}
RED = "#e00000"


def _short(test: str) -> str:
    name = test.split("::")[-1]
    return re.sub(r"_?DTS$", "", name)


def load_strings(raw_path: Path) -> pd.DataFrame:
    raw = pd.read_csv(raw_path, dtype=str, keep_default_na=False, low_memory=False)
    raw["VISUAL_ID"] = raw.VISUAL_ID.str.strip().str.upper()
    raw["TEST_RESULT"] = raw.TEST_RESULT.str.strip()
    return raw


def sensor_long(raw: pd.DataFrame, test: str | None = None) -> pd.DataFrame:
    """One row per unit/test/sensor token; identical strings of the same unit/test are counted once."""
    sel = raw[raw.TEST_RESULT.str.match(STRING)]
    if test is not None:
        sel = sel[sel.TEST_NAME.str.strip().eq(test)]
    sel = sel[["VISUAL_ID", "LOTFROMFS", "TEST_NAME", "TEST_RESULT"]].drop_duplicates()
    rows = []
    for r in sel.itertuples(index=False):
        for token in r.TEST_RESULT.split("|"):
            name, sep, text = token.partition(":")
            if not sep:
                continue
            try:
                value = float(text)
            except ValueError:
                continue
            rows.append((r.VISUAL_ID, r.LOTFROMFS, r.TEST_NAME, name.strip(), value))
    long = pd.DataFrame(rows, columns=["unit", "lot", "test", "token", "dts"])
    long = long.drop_duplicates(["unit", "test", "token", "dts"])
    atom = long.token.str.extract(ATOM)
    core = long.token.str.extract(CORE)
    long["kind"] = np.where(atom[0].notna(), "Atom", np.where(core[0].notna(), "Core", "other"))
    long["core"] = np.where(atom[0].notna(), "A" + atom[0].fillna(""), np.where(core[0].notna(), "C" + core[0].fillna(""), ""))
    long["sensor"] = np.where(atom[1].notna(), atom[1], core[1]).astype(float)
    return long


def _max_row(frame: pd.DataFrame) -> pd.Series | None:
    frame = frame[frame.dts.notna()]
    return None if frame.empty else frame.loc[frame.dts.idxmax()]


def summary_table(raw: pd.DataFrame, graph_test: str) -> pd.DataFrame:
    long = sensor_long(raw)
    start = raw[raw.TEST_NAME.str.contains("DTSTEMP_MAX_PASS") & ~raw.TEST_NAME.str.startswith("TESTTIME")]
    start_max = {}
    for r in start.itertuples(index=False):
        vals = [float(v) for v in r.TEST_RESULT.split("|") if re.fullmatch(r"-?\d+(\.\d+)?", v.strip())]
        if vals:
            start_max[r.VISUAL_ID] = max(start_max.get(r.VISUAL_ID, -np.inf), max(vals))
    lots = raw.groupby("VISUAL_ID").LOTFROMFS.agg(lambda s: ", ".join(sorted(set(s))))
    meta = {**BURNT, **CLEAN}
    out = []
    for unit, (group, result, desc) in meta.items():
        u = long[long.unit.eq(unit)]
        rec = {"Visual_ID": unit, "Group": group, "CSAM result": result, "Description": desc,
               "Classhot lots": lots.get(unit, ""), "Sensor-string tests": u.test.nunique(),
               "Start-of-flow DTS max (PCD/HUB/CPU DTSTEMP_MAX) C": start_max.get(unit, np.nan)}
        for kind in ("Atom", "Core"):
            m = _max_row(u[u.kind.eq(kind)])
            rec[f"Max {kind} C"] = np.nan if m is None else m.dts
            rec[f"{kind} at max"] = "" if m is None else m.core
            rec[f"{kind} sensor"] = "" if m is None else f"S{int(m.sensor)}"
            rec[f"{kind} test"] = "" if m is None else _short(m.test)
        for kind in ("Atom", "Core"):
            m = _max_row(u[u.kind.eq(kind) & u.test.eq(graph_test)])
            rec[f"Max {kind} in graphed test C"] = np.nan if m is None else m.dts
            rec[f"{kind} at max in graphed test"] = "" if m is None else f"{m.core} S{int(m.sensor)}"
        atom_t, core_t = rec["Max Atom C"], rec["Max Core C"]
        both = [(t, k) for t, k in ((atom_t, "Atom"), (core_t, "Core")) if pd.notna(t)]
        if both:
            top = max(both)
            rec["Overall max C"] = top[0]
            rec["Overall max is"] = f"{top[1]} {rec[top[1] + ' at max']}"
        else:
            rec["Overall max C"], rec["Overall max is"] = np.nan, "no per-core/atom reading"
        out.append(rec)
    return pd.DataFrame(out)


def add_population_percentile(table: pd.DataFrame, pop: pd.DataFrame) -> pd.DataFrame:
    """Percentile of each unit's graphed-test maximum among the per-unit maxima of the population (long: unit, core, dts)."""
    table = table.copy()
    for kind, prefix in (("Atom", "A"), ("Core", "C")):
        peak = pop[pop.core.str.startswith(prefix)].groupby(["lot", "unit"]).dts.max().to_numpy()
        col = f"{kind} graphed-test max: percentile of population units (%)"
        vals = table[f"Max {kind} in graphed test C"]
        table[col] = [np.nan if pd.isna(v) or len(peak) == 0 else 100.0 * float((peak <= v).mean()) for v in vals]
    return table


def overlay_points(raw: pd.DataFrame, test: str, kinds: tuple[str, ...]) -> pd.DataFrame:
    long = sensor_long(raw, test)
    long = long[long.kind.isin(kinds)].copy()
    long["group"] = long.unit.map(lambda u: (BURNT.get(u) or CLEAN.get(u) or ("", "", ""))[0])
    long["result"] = long.unit.map(lambda u: (BURNT.get(u) or CLEAN.get(u) or ("", "", ""))[1])
    long["is_burnt"] = long.unit.isin(BURNT)
    return long[long.unit.isin(set(BURNT) | set(CLEAN))]


def add_overlay(fig: go.Figure, points: pd.DataFrame, sensors: list[int], cores: list[str], ncols: int,
                test_label: str) -> None:
    """Red asterisks for burnt units; small green crosses for clean reference units."""
    if points.empty:
        return
    units = sorted(points.unit.unique())
    offsets = dict(zip(units, np.linspace(-0.32, 0.32, max(len(units), 2))[: len(units)]))
    pos = {c: i for i, c in enumerate(cores)}
    shown: set[str] = set()
    for idx, sensor in enumerate(sensors):
        row, col = divmod(idx, ncols)
        d = points[(points.sensor == sensor) & points.core.isin(pos)]
        for burnt in (True, False):
            dd = d[d.is_burnt == burnt]
            if dd.empty:
                continue
            label = ("Burnt units (task force) — " if burnt else "Clean LU units (reference) — ") + test_label
            style = (dict(symbol="asterisk", size=13, color=RED, line=dict(color=RED, width=2.2)) if burnt
                     else dict(symbol="x", size=8, color="#1b7f3b", line=dict(color="#1b7f3b", width=1.6)))
            fig.add_trace(go.Scatter(
                x=dd.core.map(pos).to_numpy(float) + dd.unit.map(offsets).to_numpy(float), y=dd.dts, mode="markers",
                name=label, legendgroup=label, showlegend=label not in shown, marker=style,
                customdata=np.column_stack([dd.unit, dd.core, dd.group, dd.result, dd.lot]),
                hovertemplate="<b>%{customdata[0]}</b><br>%{customdata[2]} — %{customdata[3]}"
                              "<br>Lot %{customdata[4]}<br>Core %{customdata[1]}"
                              f"<br>Sensor S{sensor}<br>DTS %{{y:.2f}} °C<extra></extra>"), row=row + 1, col=col + 1)
            shown.add(label)


def summary_html(table: pd.DataFrame, graph_test: str, graph_label: str) -> str:
    """Summary section: per-unit maximum Classhot temperature and the Atom/Core it belongs to."""
    t = table.copy()
    burnt = t[t.Visual_ID.isin(BURNT)]
    with_data = burnt[burnt["Overall max C"].notna()]
    no_data = burnt[burnt["Overall max C"].isna()]
    cols = ["Visual_ID", "Group", "CSAM result", "Classhot lots", "Overall max C", "Overall max is",
            "Max Atom C", "Atom at max", "Atom sensor", "Atom test",
            "Max Core C", "Core at max", "Core sensor", "Core test",
            "Max Atom in graphed test C", "Atom at max in graphed test",
            "Max Core in graphed test C", "Core at max in graphed test",
            "Atom graphed-test max: percentile of population units (%)",
            "Core graphed-test max: percentile of population units (%)",
            "Start-of-flow DTS max (PCD/HUB/CPU DTSTEMP_MAX) C"]
    show = t[cols].copy()
    show.insert(0, "Set", np.where(show.Visual_ID.isin(BURNT), "burnt", "clean reference"))
    show = show.sort_values(["Set", "Group", "Visual_ID"])
    rows = []
    for r in show.itertuples(index=False):
        cls = "burntrow" if r[0] == "burnt" else ""
        cells = []
        for v in r:
            if isinstance(v, (float, np.floating)):
                cells.append("<td>—</td>" if pd.isna(v) else f"<td>{v:.1f}</td>")
            else:
                cells.append(f"<td>{html.escape(str(v)) if str(v) else '—'}</td>")
        rows.append(f"<tr class='{cls}'>" + "".join(cells) + "</tr>")
    head = "".join(f"<th>{html.escape(c)}</th>" for c in ["Set"] + cols)
    n_atom = int((with_data["Atom at max"].ne("") & with_data["Overall max is"].str.startswith("Atom")).sum())
    n_core = int(with_data["Overall max is"].str.startswith("Core").sum())
    text = (
        "<style>.burntrow td{background:#fff0f0}.burnt-note{border-left:6px solid #e00000;background:#fff6f6;padding:10px 12px}"
        "</style><h2>Burnt-unit task force — Classhot temperature exposure</h2>"
        f"<p class='burnt-note'><b>Red asterisks</b> mark the {len(BURNT)} units on the task-force list; small green crosses "
        f"mark the {len(CLEAN)} clean LU units of the same mail (reference). "
        f"Per-sensor readings exist for {len(with_data)} of {len(burnt)} burnt units; the other {len(no_data)} "
        f"({', '.join(no_data.Visual_ID)}) have no per-core/atom DTS string in Classhot, so they are in the table but cannot be plotted; "
        "their only available temperature is the start-of-flow DTS reading (last column) and the 100 °C Classhot recipe set point.</p>"
        f"<p>Maximum temperature = highest value over every Classhot sensor-string DTS test of the unit (all frequencies and test types, "
        f"latest record per test). 'Atom at max' / 'Core at max' is the core whose sensor gave that value. "
        f"Among units with data, the overall hottest reading belongs to an Atom in {n_atom} and to a Core in {n_core}. "
        f"Graphed test: {html.escape(graph_label)} ({html.escape(graph_test.split('::')[-1])}); "
        "the 'in graphed test' columns are the maxima within it. "
        "These are the DTS sensor temperatures logged during test, not the junction temperature at the burn location; "
        "the mail gives the burn as SFC_ATOMSLICE1/ATOML without an A0–A3 numbering, so a core-to-burn-site match is indicative only.</p>"
        f"<table><tr>{head}</tr>{''.join(rows)}</table>")
    return text

