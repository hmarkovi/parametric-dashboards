"""DTS (IPC CPU_DTS_READ_MX, pipe-concatenated sensors) vs TDAU (GSDS PP_SICCPU5 Temperature).

Per print (domain x V1/V2): X = TDAU, Y = DTS Max / DTS Mean, one point per row.
Outputs (self-contained Plotly HTML + summary CSV + per-print CSV with Max/Mean columns).
"""
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

SRC = Path(r"R:\Products\NVL\NVL-AX\Analysis\SICC analysis\2026_47_SICC_TDAT_vs DTS.csv")
OUT_DIR = SRC.parent
TAG = "2026_47_DTS_vs_TDAU"
DTS_RE = re.compile(r"DLVR_PS7_(?P<tok>[A-Z0-9]+)_(?P<v>V[12])_CPU0\|CPU_DTS_READ_MX_CLASSHOT$")
TDAU_FMT = "VA-IN-NA-GSDS_D_S::PP_SICCPU5_CLASSHOT_{tok}-{v}_Temperature"
# DTS token -> TDAU token
TOKEN_MAP = {
    "AT0": "AT00", "AT1": "AT01", "AT2": "AT02", "AT3": "AT03",
    "BC0": "IA00", "BC1": "IA01", "BC2": "IA02", "BC3": "IA03",
    "CCF": "CCF",
}
ID_COLS = ["VISUAL_ID", "LOTFROMFS", "Program Name_CLASSHOT"]


def parse_stats(s):
    if not isinstance(s, str) or not s:
        return np.nan, np.nan
    vals = []
    for t in s.split("|"):
        try:
            vals.append(float(t))
        except ValueError:
            pass
    if not vals:
        return np.nan, np.nan
    return max(vals), float(np.mean(vals))


def stats(x, y):
    n = len(x)
    if n < 3:
        return dict(n=n)
    slope, icpt = np.polyfit(x, y, 1)
    r = float(np.corrcoef(x, y)[0, 1])
    d = y - x
    return dict(n=n, r=r, r2=r * r, slope=float(slope), intercept=float(icpt),
                shift_mean=float(d.mean()), shift_median=float(np.median(d)),
                shift_std=float(d.std(ddof=1)), rmse=float(np.sqrt((d ** 2).mean())),
                shift_std_after_fit=float(np.std(y - (slope * x + icpt), ddof=1)))


def main():
    hdr = list(pd.read_csv(SRC, nrows=0).columns)
    dts_cols = [c for c in hdr if "CPU_DTS_READ_MX" in c]
    id_cols = [c for c in ID_COLS if c in hdr]
    prints = []
    for c in dts_cols:
        m = DTS_RE.search(c)
        tok, v = m["tok"], m["v"]
        t = TDAU_FMT.format(tok=TOKEN_MAP[tok], v=v) if tok in TOKEN_MAP else None
        prints.append(dict(name=f"{tok}_{v}", dts=c, tdau=t if t in hdr else None))
    use = id_cols + dts_cols + [p["tdau"] for p in prints if p["tdau"]]
    df = pd.read_csv(SRC, usecols=use, low_memory=False)
    print("rows", len(df), "prints", len(prints))

    wide = df[id_cols].copy()
    payload, rows, unmatched = [], [], []
    for p in prints:
        mx_mn = df[p["dts"]].map(parse_stats)
        mx = mx_mn.map(lambda t: t[0])
        mn = mx_mn.map(lambda t: t[1])
        wide[p["dts"] + "_Max"] = mx
        wide[p["dts"] + "_Mean"] = mn
        if not p["tdau"]:
            unmatched.append(p["name"])
            continue
        x = pd.to_numeric(df[p["tdau"]], errors="coerce")
        ok = x.notna() & mx.notna()
        n_dropped = int(len(df) - ok.sum())
        entry = dict(name=p["name"], dts_col=p["dts"], tdau_col=p["tdau"], n_dropped=n_dropped,
                     x=x[ok].round(3).tolist(), vid=df.loc[ok, "VISUAL_ID"].astype(str).tolist(),
                     lot=df.loc[ok, "LOTFROMFS"].astype(str).tolist() if "LOTFROMFS" in df else [])
        for stat, y in (("Max", mx), ("Mean", mn)):
            yy = y[ok].to_numpy(float)
            xx = x[ok].to_numpy(float)
            s = stats(xx, yy)
            entry[stat] = dict(y=np.round(yy, 3).tolist(), stats=s)
            rows.append(dict(print=p["name"], dts_stat=stat, tdau_col=p["tdau"], dts_col=p["dts"],
                             n_dropped=n_dropped, **s))
        payload.append(entry)

    summ = pd.DataFrame(rows)
    summ_path = OUT_DIR / f"{TAG}_summary.csv"
    wide_path = OUT_DIR / f"{TAG}_with_Max_Mean.csv"
    html_path = OUT_DIR / f"{TAG}.html"
    summ.to_csv(summ_path, index=False)
    wide.to_csv(wide_path, index=False)

    from plotly.offline import get_plotlyjs
    html = (HTML.replace("/*DATA*/", json.dumps(dict(prints=payload, unmatched=unmatched), allow_nan=False))
            .replace("/*PLOTLYJS*/", get_plotlyjs()))
    html_path.write_text(html, encoding="utf-8")
    print(summ.round(3).to_string())
    print("unmatched (no TDAU column):", unmatched)
    for p in (html_path, summ_path, wide_path):
        print("file:///" + str(p).replace("\\", "/").replace(" ", "%20"))


HTML = r"""<!doctype html><html><head><meta charset="utf-8"><title>DTS vs TDAU</title>
<style>
body{font-family:Segoe UI,Arial,sans-serif;margin:12px;background:#fff;color:#222}
.top{display:flex;gap:16px;align-items:center;margin-bottom:8px}
select{font-size:14px;padding:3px}
.row{display:flex;gap:10px}
.col{flex:1;min-width:0}
table{border-collapse:collapse;font-size:12px}
td,th{border:1px solid #ccc;padding:2px 6px;text-align:right}
th{background:#f0f0f0}
.small{font-size:12px;color:#555}
</style><script>/*PLOTLYJS*/</script></head><body>
<h3>DTS (IPC CPU_DTS_READ_MX) vs TDAU (GSDS PP_SICCPU5 Temperature) - 2026 WW47</h3>
<div class="top"><label>Print: <select id="sel"></select></label><span id="cols" class="small"></span></div>
<div class="row"><div class="col" id="pMax"></div><div class="col" id="pMean"></div></div>
<div class="row"><div class="col"><b>Statistics - DTS Max vs TDAU</b> (shift = DTS - TDAU, [C])<div id="tMax"></div></div><div class="col"><b>Statistics - DTS Mean vs TDAU</b> (shift = DTS - TDAU, [C])<div id="tMean"></div></div></div>
<h4>All prints (shift = DTS - TDAU)</h4><div id="all"></div>
<div class="small" id="note"></div>
<script>
const D=/*DATA*/;
const f=(v,d=3)=>(v===undefined||v===null)?'':Number(v).toFixed(d);
const sel=document.getElementById('sel');
D.prints.forEach((p,i)=>{const o=document.createElement('option');o.value=i;o.text=p.name;sel.add(o)});
function statTable(s){
 if(s.n<3)return '<i>n='+s.n+'</i>';
 return '<table><tr><th>n</th><th>r</th><th>R2</th><th>slope</th><th>intercept</th><th>shift mean</th><th>shift median</th><th>shift std</th><th>RMSE</th><th>resid std (fit)</th></tr><tr>'+
 [s.n,f(s.r,4),f(s.r2,4),f(s.slope,4),f(s.intercept,3),f(s.shift_mean,3),f(s.shift_median,3),f(s.shift_std,3),f(s.rmse,3),f(s.shift_std_after_fit,3)].map(v=>'<td>'+v+'</td>').join('')+'</tr></table>';
}
const DOM={AT0:'Atom 0',AT1:'Atom 1',AT2:'Atom 2',AT3:'Atom 3',BC0:'Big Core 0',BC1:'Big Core 1',BC2:'Big Core 2',BC3:'Big Core 3',CCF:'CCF',BYP:'Bypass'};
const STATDESC={Max:'maximum over all DTS sensors',Mean:'mean over all DTS sensors'};
function draw(p,stat,div,tdiv){
 const y=p[stat].y,x=p.x,s=p[stat].stats;
 const tok=p.name.split('_')[0],volt=p.name.split('_')[1];
 const dom=(DOM[tok]||tok)+' ('+tok+'), '+volt;
 const tdauShort=p.tdau_col.split('::')[1].replace('_Temperature','');
 const text=p.vid.map((v,i)=>v+' | '+p.lot[i]);
 const lo=Math.min(...x,...y),hi=Math.max(...x,...y),pad=(hi-lo)*0.03;
 const tr=[{x:x,y:y,text:text,mode:'markers',type:'scattergl',name:'units',marker:{size:4,opacity:.5},
   hovertemplate:'%{text}<br>TDAU %{x}<br>DTS '+stat+' %{y}<extra></extra>'},
  {x:[lo-pad,hi+pad],y:[lo-pad,hi+pad],mode:'lines',name:'y = x',line:{color:'black',dash:'dash'}}];
 if(s.n>=3)tr.push({x:[lo-pad,hi+pad],y:[s.slope*(lo-pad)+s.intercept,s.slope*(hi+pad)+s.intercept],mode:'lines',name:'fit',line:{color:'red'}});
 Plotly.newPlot(div,tr,{title:{text:'<b>'+dom+': DTS '+stat+' vs TDAU</b><br><span style="font-size:11px">one point per unit; DTS '+stat+' = '+STATDESC[stat]+'; dashed = y = x, red = linear fit</span>',font:{size:14}},
  xaxis:{title:{text:'TDAU temperature [C]<br><span style="font-size:10px">GSDS: '+tdauShort+'_Temperature</span>'},range:[lo-pad,hi+pad]},
  yaxis:{title:{text:'DTS '+stat+' temperature [C]<br><span style="font-size:10px">IPC CPU_DTS_READ_MX, '+tok+' '+volt+'</span>'},range:[lo-pad,hi+pad],scaleanchor:'x'},height:600,margin:{t:80,b:90},legend:{orientation:'h',y:-0.22}});
 document.getElementById(tdiv).innerHTML=statTable(s);
}
function show(){
 const p=D.prints[sel.value];
 document.getElementById('cols').textContent='DTS: '+p.dts_col+'  |  TDAU: '+p.tdau_col+'  |  rows dropped (missing value): '+p.n_dropped;
 draw(p,'Max','pMax','tMax');draw(p,'Mean','pMean','tMean');
}
sel.onchange=show;show();
let h='<table><tr><th>print</th><th>DTS stat</th><th>n</th><th>r</th><th>slope</th><th>intercept</th><th>shift mean</th><th>shift median</th><th>shift std</th><th>RMSE</th></tr>';
D.prints.forEach(p=>['Max','Mean'].forEach(st=>{const s=p[st].stats;
 h+='<tr><td style="text-align:left">'+p.name+'</td><td>'+st+'</td><td>'+s.n+'</td><td>'+f(s.r,4)+'</td><td>'+f(s.slope,4)+'</td><td>'+f(s.intercept,3)+'</td><td>'+f(s.shift_mean,3)+'</td><td>'+f(s.shift_median,3)+'</td><td>'+f(s.shift_std,3)+'</td><td>'+f(s.rmse,3)+'</td></tr>'}));
document.getElementById('all').innerHTML=h+'</table>';
document.getElementById('note').textContent=D.unmatched.length?('No TDAU column for: '+D.unmatched.join(', ')):'';
</script></body></html>"""

if __name__ == "__main__":
    sys.exit(main())
