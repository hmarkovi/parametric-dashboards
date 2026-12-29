"""Step 1: pull every Atom DTS sensor string (CLASSHOT 6248) for the candidate unit list from AQUA.

Input : candidate_units.txt  (one VISUAL_ID per line)
Output: candidate_atom_dts_config.txt, candidate_atom_dts_raw.csv, candidate_atom_dts_log.txt
Same report layout as atom_dts_core_delta_20261223/subset_atom_dts_config.txt (Show Latest = Yes).
"""
from __future__ import annotations

import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
AQUA = Path(r"\\HASAPP3301.ger.corp.intel.com\Installer\AquaHbase\AquaCMDClient\Client\AquaCmdLine.exe")
UNITS = [x.strip() for x in (HERE / "candidate_units.txt").read_text().split() if x.strip()]
NAME = "CANDIDATE_ATOM_DTS_CLASSHOT"


def config() -> str:
    ids = ",\n".join(f"                 = {u}" for u in UNITS)
    return f"""@ Report : {NAME}

####################
@ FilterSet : {NAME}
####################

@ Domain : PostAssembly
@ Apply all to Parameter : NO
@ Attributes : 
        @@ Operation :
                 = 6248, = CLASSHOT
        ;
        @@ VisualId :
{ids}
        ;

####################
@ Parameters : {NAME}
####################

@ Operations :
        @@ 6248|CLASSHOT : Alias = CLASSHOT; Data Domain = CLASS; SubFlow Step = CLASSHOT; Show Latest = Yes; Lots From Filterset = No; Display Index = 1;

@ Sorting Direction : NONE

@ Parameters Group : String
# Group Settings :  [ Data Type Position = None; Spm Option = False;  ]
        @@ "0|*ATOM*DTS*" : Operations = 6248|CLASSHOT;

####################
@ Report Format
####################

@ Data Tracking Level : Units
@ Format : Raw Data
@ Report Output Format : Csv
@ Naming Convention : Test Name, Operation
@ Pivot SSID : NO
@ Stack Session Data : NO
@ Chunk Files : NO
"""


def main() -> None:
    cfg = HERE / "candidate_atom_dts_config.txt"
    out = HERE / "candidate_atom_dts_raw.csv"
    cfg.write_text(config(), encoding="ascii")
    args = [str(AQUA), "-aquaserver", "GER", "-ReportConfig", str(cfg), "-outputfilename", str(out)]
    p = subprocess.run(args, capture_output=True, text=True, timeout=5400)
    (HERE / "candidate_atom_dts_log.txt").write_text(f"EXIT {p.returncode}\nSTDOUT\n{p.stdout}\nSTDERR\n{p.stderr}\n", encoding="utf-8")
    print("exit", p.returncode, "| units", len(UNITS), "| output", out, out.stat().st_size if out.exists() else "missing")


if __name__ == "__main__":
    main()
