import csv, json, re
from pathlib import Path
from collections import Counter

ROOT=Path(r"R:\Products\NVL\NVL-AX\Analysis\2026_51_DTS Cores and Atom uniformity")
OUT=ROOT
DTS=ROOT/"2026_52_NVLAX_Yaniv TF units dts data.csv"
FINAL=ROOT/"2026_52_final dataset DTS_ and HW.csv"

def norm(v):
    return re.sub(r"[^A-Z0-9]", "", str(v).upper())

def scan(path):
    pairs=set(); vids=set(); lots=set(); rows=0
    dims={"domains":set(),"domain_fwcfg":set(),"frequencies":set(),"cores":set(),"items":set(),"modules":set(),"contents":set(),"limiters":set(),"test_names":set()}
    pair_counts=Counter()
    with open(path,"r",encoding="utf-8-sig",newline="") as f:
        r=csv.DictReader(f); fields=r.fieldnames or []
        vid="VISUAL_ID" if "VISUAL_ID" in fields else None
        lot=next((c for c in fields if c.lower() in {"lot","lot_classhot","lotfromfs"}),None)
        if not vid or not lot:
            raise RuntimeError(f"Missing merge keys in {path}: VISUAL_ID={vid}, Lot={lot}")
        get=lambda row,name: row.get(name,"" ) if name in fields else ""
        for row in r:
            rows+=1
            v=norm(row.get(vid,"")); l=norm(row.get(lot,""))
            if v: vids.add(v)
            if l: lots.add(l)
            if v and l:
                pairs.add((v,l)); pair_counts[(v,l)]+=1
            dims["domains"].add(str(get(row,"Domain")).strip())
            dims["domain_fwcfg"].add(str(get(row,"Domain_fwcfg")).strip())
            dims["frequencies"].add(str(get(row,"freq")).strip())
            dims["cores"].add(str(get(row,"core_num")).strip())
            dims["items"].add(str(get(row,"item")).strip())
            dims["modules"].add(str(get(row,"Module")).strip())
            dims["contents"].add(str(get(row,"Content")).strip())
            dims["limiters"].add(str(get(row,"limiter type")).strip())
            for name in ("Test Name","TEST_NAME","TestName","LP","item"):
                val=get(row,name)
                if val: dims["test_names"].add(str(val).strip())
    dims={k:sorted(v for v in vals if v) for k,vals in dims.items()}
    return {"path":str(path),"rows":rows,"pairs":pairs,"vids":vids,"lots":lots,"dims":dims,"pair_counts":pair_counts,"fields":fields}

sa=scan(DTS); sb=scan(FINAL)
inter=sa["pairs"] & sb["pairs"]
manifest={
  "status":"BLOCKED_NO_KEY_OVERLAP" if not inter else "PASS_KEY_OVERLAP",
  "dts_source":sa["path"],"final_source":sb["path"],
  "dts_rows":sa["rows"],"final_rows":sb["rows"],
  "dts_unique_pairs":len(sa["pairs"]),"final_unique_pairs":len(sb["pairs"]),
  "dts_unique_vid":len(sa["vids"]),"final_unique_vid":len(sb["vids"]),
  "dts_unique_lots":len(sa["lots"]),"final_unique_lots":len(sb["lots"]),
  "overlap_pairs":len(inter),
  "dts_only_pairs":len(sa["pairs"]-sb["pairs"]),
  "final_only_pairs":len(sb["pairs"]-sa["pairs"]),
  "dts_pairs":[list(p) for p in sorted(sa["pairs"])],
  "dts_lots":sorted(sa["lots"]),"final_lots":sorted(sb["lots"]),
  "dts_dimensions":sa["dims"]
}
json_path=OUT/"2026_52_dts_merge_relevance_manifest.json"
json_path.write_text(json.dumps(manifest,indent=2),encoding="utf-8")

summary=OUT/"2026_52_dts_merge_relevance_pairs.csv"
with open(summary,"w",encoding="utf-8-sig",newline="") as f:
    w=csv.writer(f); w.writerow(["Source","VisualID","Lot","Rows"])
    for v,l in sorted(sa["pairs"]): w.writerow(["DTS",v,l,sa["pair_counts"][(v,l)]])
    for v,l in sorted(sb["pairs"]): w.writerow(["FINAL",v,l,sb["pair_counts"][(v,l)]])

print(json.dumps(manifest,indent=2))
print("MANIFEST",json_path)
print("PAIR_CSV",summary)
