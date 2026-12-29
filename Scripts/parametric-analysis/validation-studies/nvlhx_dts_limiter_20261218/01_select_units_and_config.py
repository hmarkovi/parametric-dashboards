"""Select ~1000 NVLHX Classhot units with 5.4 GHz Core / 4.6 GHz Atom limiter Vmin and write the AQUA DTS pull config.

Source: the cross-product HX file already pulled under R:\\Products\\NVL\\NVL-AX\\Cross product comper.
Selection rule (deterministic): latest Classhot row per Visual ID; units with all 4 Core and all 4 Atom
F7 Vmin values first, then units complete for Core only, then Atom only; sorted by lot and Visual ID; first N.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

SRC = Path(r"R:\Products\NVL\NVL-AX\Cross product comper\HX_NVLHX66C0H13K00S647_UPS_ILAS_20261201.csv")
OUT = Path(r"R:\Products\NVL\NVL-AX\Analysis\2026_51_DTS Cores and Atom uniformity\NVLHX")
CORE_TESTS = ["*ATSPEED_CORE_VMIN_K_F5XCRLO_X_CR_F7_5400_ALLCORE*DTS*",
              "*SBFT_CORE_VMIN_K_F5XCRLO_X_CR_F7_5400_MLC_LS_M0M1*DTS*"]
ATOM_TESTS = ["*ATSPEED_ATOM_VMIN_K_F5XATLO_X_AT_F7_4600_OCC*DTS*"]


def names(kind: str, freq: str) -> dict[int, dict[str, str]]:
    return {n: {k: f"ILAS_{kind}{n}_F7_Flow1_Freq{freq}_C{n}_{k}" for k in ("Vmin", "Setter", "MaxDTS_C")} for n in range(4)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--units", type=int, default=1000)
    a = ap.parse_args()
    core, atom = names("CR", "5.400"), names("AT", "4.600")
    use = ["VISUAL_ID", "LOTFROMFS", "Program Name_CLASSHOT", "FUNCTIONAL_BIN_CLASSHOT", "LOTS End Date Time_CLASSHOT"] + \
          [c for m in (core, atom) for v in m.values() for c in v.values()]
    d = pd.read_csv(SRC, usecols=use, dtype=str, low_memory=False)
    d["end"] = pd.to_datetime(d["LOTS End Date Time_CLASSHOT"], errors="coerce")
    d = d.sort_values("end").drop_duplicates("VISUAL_ID", keep="last")

    def complete(m):
        ok = pd.Series(True, index=d.index)
        for v in m.values():
            ok &= pd.to_numeric(d[v["Vmin"]], errors="coerce").notna() & d[v["Setter"]].notna()
        return ok

    d["core_complete"], d["atom_complete"] = complete(core), complete(atom)
    d = d[d.core_complete | d.atom_complete].copy()
    d["priority"] = (~(d.core_complete & d.atom_complete)).astype(int) + (~d.core_complete).astype(int)
    d = d.sort_values(["priority", "LOTFROMFS", "VISUAL_ID"]).head(a.units).sort_values(["LOTFROMFS", "VISUAL_ID"])
    OUT.mkdir(parents=True, exist_ok=True)
    keep = ["VISUAL_ID", "LOTFROMFS", "Program Name_CLASSHOT", "FUNCTIONAL_BIN_CLASSHOT", "LOTS End Date Time_CLASSHOT",
            "core_complete", "atom_complete"] + [c for m in (core, atom) for v in m.values() for c in v.values()]
    d[keep].to_csv(OUT / "nvlhx_selected_units.csv", index=False)
    lots = sorted(d.LOTFROMFS.unique())
    lines = ["@ Report : NVLHX_CORE_ATOM_DTS_CLASSHOT", "", "####################", "@ FilterSet : NVLHX_CORE_ATOM_DTS_CLASSHOT",
             "####################", "", "@ Domain : PostAssembly", "@ Apply all to Parameter : NO", "@ Attributes : ",
             "\t@@ Operation :", "\t\t = 6248, = CLASSHOT", "\t;", "\t@@ Lot :"]
    lines += [f"\t\t = {lot}" + ("," if i < len(lots) - 1 else "") for i, lot in enumerate(lots)]
    lines += ["\t;", "", "####################", "@ Parameters : NVLHX_CORE_ATOM_DTS_CLASSHOT", "####################", "",
              "@ Operations :",
              "\t@@ 6248|CLASSHOT : Alias = CLASSHOT; Data Domain = CLASS; SubFlow Step = CLASSHOT; Show Latest = Yes; Lots From Filterset = Yes; Display Index = 1;",
              "", "@ Sorting Direction : NONE", "", "@ Parameters Group : String",
              "# Group Settings :  [ Data Type Position = None; Spm Option = False;  ]"]
    lines += [f'\t@@ "0|{t}" : Operations = 6248|CLASSHOT;' for t in CORE_TESTS + ATOM_TESTS]
    lines += ["", "####################", "@ Report Format", "####################", "", "@ Data Tracking Level : Units",
              "@ Format : Raw Data", "@ Report Output Format : Csv", "@ Naming Convention : Test Name, Operation",
              "@ Pivot SSID : NO", "@ Stack Session Data : NO", "@ Chunk Files : NO"]
    (OUT / "nvlhx_dts_config.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("units", len(d), "| core complete", int(d.core_complete.sum()), "| atom complete", int(d.atom_complete.sum()),
          "| both", int((d.core_complete & d.atom_complete).sum()), "| lots", len(lots))
    print(d.LOTFROMFS.value_counts().to_dict())
    print("out", OUT)


if __name__ == "__main__":
    main()
