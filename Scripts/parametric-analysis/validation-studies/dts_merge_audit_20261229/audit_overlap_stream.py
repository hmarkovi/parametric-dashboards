import csv, re
from pathlib import Path

root=Path(r"R:\Products\NVL\NVL-AX\Analysis\2026_51_DTS Cores and Atom uniformity")
a=root/"2026_52_NVLAX_Yaniv TF units dts data.csv"
b=root/"2026_52_final dataset DTS_ and HW.csv"

def norm(v):
    return re.sub(r"[^A-Z0-9]", "", str(v).upper())

def scan(path):
    pairs=set(); vids=set(); lots=set(); rows=0
    with open(path,"r",encoding="utf-8-sig",newline="") as f:
        r=csv.DictReader(f)
        vid="VISUAL_ID" if "VISUAL_ID" in r.fieldnames else None
        lot=next((c for c in r.fieldnames if c.lower() in {"lot","lot_classhot","lotfromfs"}),None)
        if not vid or not lot:
            raise RuntimeError(f"Missing keys in {path}: vid={vid}, lot={lot}, fields={r.fieldnames[:20]}")
        for row in r:
            rows+=1
            v=norm(row[vid]); l=norm(row[lot])
            if v: vids.add(v)
            if l: lots.add(l)
            if v and l: pairs.add((v,l))
    return {"rows":rows,"pairs":pairs,"vids":vids,"lots":lots,"vid_col":vid,"lot_col":lot}

sa=scan(a); sb=scan(b)
inter=sa["pairs"] & sb["pairs"]
print("DTS_CSV",a,"ROWS",sa["rows"],"PAIRS",len(sa["pairs"]),"VIDS",len(sa["vids"]),"LOTS",len(sa["lots"]),"LOTS_LIST",sorted(sa["lots"]))
print("HW_CSV",b,"ROWS",sb["rows"],"PAIRS",len(sb["pairs"]),"VIDS",len(sb["vids"]),"LOTS",len(sb["lots"]),"LOTS_LIST",sorted(sb["lots"]))
print("OVERLAP",len(inter),"PCT_DTS",round(100*len(inter)/len(sa["pairs"]),4),"PCT_HW",round(100*len(inter)/len(sb["pairs"]),4))
print("DTS_ONLY",len(sa["pairs"]-sb["pairs"]),"HW_ONLY",len(sb["pairs"]-sa["pairs"]))
