"""Step 2: parse the candidate Atom DTS strings and compute per unit-session temperature and Atom-to-Atom shift.

Input : candidate_atom_dts_raw.csv
Output: cand_sensor_values.csv.gz, cand_unit_test_summary.csv, cand_unit_summary.csv
Definitions (same as atom_dts_core_delta_20261223/build_atom_all_tests_report.py):
  per test instance: per-core peak = max over that core's sensors; Atom-to-Atom delta = max core peak - min core peak.
  max_dts_C = hottest sensor over all test instances of the session; delta_at_hot_C = delta in that same test instance;
  delta_median_C / delta_max_C = median / max of the delta over all test instances of the session.
A unit with several sessions (lots) is represented by its hottest session.
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
CORES = ["A0", "A1", "A2", "A3"]
SENSOR = re.compile(r"^(A[0-3])S(\d+)$")
UNITS = [x.strip() for x in (HERE / "candidate_units.txt").read_text().split() if x.strip()]


def short(t: str) -> str:
    return t.split("::")[-1]


def main() -> None:
    raw = pd.read_csv(HERE / "candidate_atom_dts_raw.csv", dtype=str, keep_default_na=False, low_memory=False)
    meta = raw[["VISUAL_ID", "LOTFROMFS", "SORT_LOT", "SORT_WAFER", "SORT_X", "SORT_Y"]].drop_duplicates()
    d = raw[raw.TEST_RESULT.str.contains(r"(?:^|\|)A[0-3]S\d+:")]
    d = d.drop_duplicates(["VISUAL_ID", "TEST_NAME", "LOTFROMFS", "TEST_RESULT"])
    rec = []
    for r in d.itertuples(index=False):
        for tok in r.TEST_RESULT.split("|"):
            name, _, val = tok.partition(":")
            m = SENSOR.fullmatch(name.strip())
            if m:
                try:
                    rec.append((r.VISUAL_ID, r.LOTFROMFS, short(r.TEST_NAME), m.group(1), int(m.group(2)), float(val)))
                except ValueError:
                    pass
    long = pd.DataFrame(rec, columns=["unit", "lot", "test", "core", "sensor", "dts"])
    n0 = len(long)
    long = long[(long.dts > 0) & (long.dts < 200)]
    print("sensor values", n0, "kept", len(long))
    long.to_csv(HERE / "cand_sensor_values.csv.gz", index=False)

    keys = ["unit", "lot", "test"]
    peak = long.groupby(keys + ["core"]).dts.max().unstack("core").reindex(columns=CORES)
    st = peak.copy()
    st["n_cores"] = peak.notna().sum(axis=1)
    st = st[st.n_cores == 4].copy()  # only test instances where all four atom cores report
    st["max_dts_C"] = peak.loc[st.index].max(axis=1)
    st["delta_peak_C"] = st.max_dts_C - peak.loc[st.index].min(axis=1)
    st["hottest_core"] = peak.loc[st.index].idxmax(axis=1)
    st["coolest_core"] = peak.loc[st.index].idxmin(axis=1)
    hs = long.loc[long.groupby(keys).dts.idxmax()].set_index(keys)
    st["hottest_sensor"] = (hs.core + "S" + hs.sensor.astype(str)).reindex(st.index)
    st = st.reset_index()
    st.to_csv(HERE / "cand_unit_test_summary.csv", index=False)

    g = st.groupby(["unit", "lot"])
    worst = st.loc[g.max_dts_C.idxmax()].set_index(["unit", "lot"])
    u = pd.DataFrame({
        "n_tests": g.size(),
        "max_dts_C": worst.max_dts_C, "hot_test": worst.test, "hottest_core": worst.hottest_core, "hottest_sensor": worst.hottest_sensor,
        "delta_at_hot_C": worst.delta_peak_C,
        "delta_median_C": g.delta_peak_C.median(), "delta_max_C": g.delta_peak_C.max(),
        "median_test_max_C": g.max_dts_C.median(),
        "n_tests_over_120": g.max_dts_C.apply(lambda s: int((s > 120).sum())),
    })
    for c in CORES:
        u[f"peak_{c}"] = worst[c]
    u = u.reset_index().merge(meta.rename(columns={"VISUAL_ID": "unit", "LOTFROMFS": "lot"}).drop_duplicates(["unit", "lot"]), on=["unit", "lot"], how="left")
    u.to_csv(HERE / "cand_session_summary.csv", index=False)
    print("sessions", len(u), "units", u.unit.nunique(), "| units without any 4-core test:", sorted(set(UNITS) - set(u.unit)))
    print(u.n_tests.describe())
    print(u[["max_dts_C", "delta_at_hot_C", "delta_median_C", "delta_max_C"]].describe().round(1))


if __name__ == "__main__":
    main()
