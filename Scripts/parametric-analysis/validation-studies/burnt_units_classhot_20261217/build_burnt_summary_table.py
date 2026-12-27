"""Simple per-unit table for the NVL-AX burnt-unit task force: Classhot functional bin, group, max Atom/Core
DTS temperature, hottest Atom/Core, and the spread between the hottest and coolest Core / Atom.

Inputs: burnt_classhot_dts_raw.csv (sensor strings) and a DEVICE_TRACKING pull of the same units (operation 6248).
Spread = (highest per-core maximum) - (lowest per-core maximum), each per-core maximum taken over all
Classhot tests and sensors of that unit.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

import burnt_units_overlay as burnt


def final_bins(tracking: pd.DataFrame) -> pd.DataFrame:
    c = tracking[tracking.SubFlowStep.eq("CLASSHOT")].copy()
    c["end"] = pd.to_datetime(c.LOTS_End_Date_Time, utc=True, errors="coerce")
    rows = []
    for unit, g in c.groupby("Visual_ID"):
        # last Classhot run first (latest end time over all Classhot rows), then its final-flagged bin
        run = g[g.end.eq(g.end.max())]
        last = run[run.Operation_Final_Latest_Flag.eq("Y")]
        last = last if not last.empty else run
        fbin = ",".join(sorted(set(last.Functional_Bin.dropna())))
        run_end = run.end.max().strftime("%Y-%m-%d %H:%M UTC")
        run_op = ",".join(sorted(set(run.Operation.dropna())))
        order = []
        for (_, lot), lg in g.groupby(["end", "Lot"]):
            bins = sorted(set(lg.Functional_Bin.dropna()))
            if bins:
                order.append(f"{lot}:{'/'.join(bins)}")
        rows.append({"Visual_ID": unit, "Classhot functional bin (final)": fbin, "Final lot": ",".join(sorted(set(last.Lot))),
                     "Last Classhot run operation": run_op, "Last Classhot run end": run_end,
                     "Classhot bin history (lot:bins, oldest first)": " > ".join(order)})
    return pd.DataFrame(rows)


def spreads(raw: pd.DataFrame) -> pd.DataFrame:
    long = burnt.sensor_long(raw)
    rows = []
    for unit, u in long.groupby("unit"):
        rec = {"Visual_ID": unit}
        for kind in ("Core", "Atom"):
            k = u[u.kind.eq(kind)]
            if k.empty:
                continue
            per = k.groupby("core").dts.max()
            rec[f"Hottest {kind}"] = per.idxmax()
            rec[f"Coolest {kind}"] = per.idxmin()
            rec[f"Delta {kind} hottest-coolest C"] = per.max() - per.min()
            rec[f"{kind} per-core max C"] = ", ".join(f"{i}:{v:.1f}" for i, v in per.items())
        rows.append(rec)
    return pd.DataFrame(rows)


def main() -> None:
    ap = argparse.ArgumentParser()
    here = Path(__file__).parent
    ap.add_argument("--raw", type=Path, default=here / "burnt_classhot_dts_raw.csv")
    ap.add_argument("--tracking", type=Path, required=True)
    ap.add_argument("--output", type=Path, default=here / "burnt_units_simple_table.csv")
    ap.add_argument("--bins", type=Path, default=here / "burnt_units_bin_setters.csv",
                    help="Output of build_bin_setters.py (bin description and bin setter per unit)")
    a = ap.parse_args()

    raw = burnt.load_strings(a.raw)
    tracking = pd.read_csv(a.tracking, dtype=str, low_memory=False)
    base = burnt.summary_table(raw, "")[["Visual_ID", "Group", "CSAM result", "Max Atom C", "Atom at max", "Max Core C", "Core at max"]]
    table = base.merge(final_bins(tracking), on="Visual_ID", how="left")
    if a.bins.exists():
        setters = pd.read_csv(a.bins, dtype=str).drop(columns=["Final job (TRACE)", "Full bin (functional+interface)"])
        table = table.merge(setters, on="Visual_ID", how="left")
    table = table.merge(spreads(raw), on="Visual_ID", how="left")
    table.to_csv(a.output, index=False)
    print(f"Wrote {a.output} ({len(table)} units)")


if __name__ == "__main__":
    main()
