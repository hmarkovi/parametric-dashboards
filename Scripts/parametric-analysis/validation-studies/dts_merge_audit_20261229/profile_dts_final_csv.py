from pathlib import Path
import pandas as pd

p=Path(r"R:\Products\NVL\NVL-AX\Analysis\2026_51_DTS Cores and Atom uniformity\2026_52_final dataset DTS_ and HW.csv")
use=["VISUAL_ID","Lot","TP","Program Name","item","Module","Content","Domain","Domain_fwcfg","Corner","F","flow","freq","core_num","LP","limiter type","limiter flag","LP flag","N Rows","Max(DTS data)"]
df=pd.read_csv(p,usecols=lambda c:c in use,low_memory=False)
print("ROWS",len(df))
print("UNIQUE_VID",df["VISUAL_ID"].nunique(dropna=True))
print("UNIQUE_LOT",df["Lot"].nunique(dropna=True))
print("LOTS",sorted(df["Lot"].dropna().astype(str).unique().tolist()))
for c in ["TP","Program Name","item","Module","Content","Domain","Domain_fwcfg","Corner","F","flow","freq","core_num","LP","limiter type","limiter flag","LP flag"]:
    if c in df:
        vals=df[c].dropna().astype(str)
        print("\nCOL",c,"UNIQUE",vals.nunique())
        print("SAMPLE",sorted(vals.unique().tolist())[:100])
print("\nDOM_FREQ_CORE")
print(df.groupby([c for c in ["Domain","Domain_fwcfg","freq","core_num"] if c in df],dropna=False).size().head(200).to_string())
print("\nMAX_DTS_ITEM_STATS")
print(df.groupby(["item","Domain","Domain_fwcfg","freq","core_num"],dropna=False)["Max(DTS data)"].count().sort_values(ascending=False).head(30).to_string())
