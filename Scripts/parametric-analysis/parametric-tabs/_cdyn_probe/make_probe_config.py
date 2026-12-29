"""Build a minimal AQUA report config from the weekly-pull config that requests only the CDYN / SICC at-ref string tokens."""
import re
import sys
from pathlib import Path

SRC = Path(r"C:\Users\hmarkovi\Downloads\parametric-dashboards\Scripts\data-pulling\weekly-aqua-pull\config\NVLAX_6248only_AllBins_ReportConfig.txt")
OUT = Path(__file__).with_name("probe_cdyn_config.txt")
TOKENS = sys.argv[1:] or ["VA-NA-*-CDYN*", "VA-NA-*-SICC_SYSTEM_AT_REF"]

text = SRC.read_text(encoding="utf-8-sig")
lines = text.splitlines()
out: list[str] = []
skip = False
for line in lines:
    if line.startswith("@ Parameters Group :"):
        name = line.split(":", 1)[1].strip()
        if name in ("Parametric", "Raw Data"):
            skip = True
            continue
        if name == "String":
            skip = True
            out.append("@ Parameters Group : String")
            out.append("# Group Settings :  [ Data Type Position = None; Spm Option = False;  ]")
            for i, tok in enumerate(TOKENS):
                out.append(f'\t@@ "{i}|{tok}" : Operations = 6248|CLASSHOT;')
            out.append("")
            continue
        skip = False
    if skip and (line.startswith("####") or line.startswith("@ Report Format")):
        skip = False
    if skip:
        continue
    # drop post-processing parse definitions: the probe has no parsed tokens
    out.append(line)
text = "\n".join(out)
text = re.split(r"\n@ Post Processing Definition", text)[0] + "\n"
OUT.write_text(text, encoding="utf-8")
print(OUT, len(text.splitlines()), "lines")
print("\n".join(l for l in text.splitlines() if "@@" in l or "Parameters Group" in l)[-1500:])
