"""Retake the screenshots embedded in the Documentation tab of the PET SICC HTML.

    python doc_shots.py --html "R:\\...\\PET_SICC_<date>.html"

Each scenario opens a temporary copy of the built HTML with a small script injected, drives the page into a state
(tab, ticks, selections), highlights the controls the screenshot is about, and takes a headless-Edge screenshot.
PNGs go to doc_images/ (palette-quantised to stay small). Rebuild the HTML afterwards to embed them.
"""
from __future__ import annotations

import argparse
import subprocess
import tempfile
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
SIZE = (1500, 1060)

PRE = r"""
const $=id=>document.getElementById(id);
const fire=(e,t)=>e.dispatchEvent(new Event(t,{bubbles:true}));
const tick=(id,v)=>{const e=$(id);e.checked=v;fire(e,'change');};
const radio=v=>{const e=document.querySelector('input[name=meas][value='+v+']');e.checked=true;fire(e,'change');};
const onlyAx=()=>{document.querySelectorAll('#prods input[data-p]').forEach(e=>{if(e.checked){e.checked=false;fire(e,'change');}});};
const hl=(...els)=>els.forEach(e=>{if(e){e.style.outline='3px solid #d32f2f';e.style.outlineOffset='1px';e.style.background='#fff3f3';}});
const par=id=>$(id).parentElement;
const badge=(n,x,y)=>{const d=document.createElement('div');d.textContent=n;
 d.style.cssText='position:fixed;left:'+x+'px;top:'+y+'px;width:20px;height:20px;border-radius:10px;background:#d32f2f;color:#fff;font:bold 12px Arial;text-align:center;line-height:20px;z-index:9999;box-shadow:0 0 2px #000';
 document.body.appendChild(d);};
const sideBadge=(n,el)=>{const r=el.getBoundingClientRect();badge(n,252,r.top+Math.min(r.height,24)/2-10);};
"""

OVERVIEW = r"""
const firstRadio=document.querySelector('input[name=meas]').parentElement;
const items=[[1,$('prods').firstElementChild],[2,par('axon')],[3,par('axagg')],[4,$('axtp')],[5,$('dom')],[6,firstRadio],
 [7,par('norm')],[8,par('s2t')],[9,par('axprint')],[10,$('fem')],[11,$('sortv')],[12,$('sortagg')],[13,par('logy')],
 [14,par('logx')],[15,par('fit')],[16,par('ell')],[17,$('ellp')],[18,par('pts')]];
items.forEach(([n,e])=>{if(e)sideBadge(n,e);});
const tb=document.querySelectorAll('#tabs button');const r=tb[tb.length-1].getBoundingClientRect();badge(19,r.right+6,r.top+8);
"""

SCENARIOS = {
    "ui_overview": OVERVIEW,
    "m_tester": "radio('tester');hl(document.querySelector('input[name=meas][value=tester]').parentElement,par('s2t'));",
    "m_raw": "radio('raw');hl(document.querySelector('input[name=meas][value=raw]').parentElement,par('norm'));",
    "ax_printed": "onlyAx();hl(par('axprint'));",
    "ax_calc": "onlyAx();tick('axprint',false);hl(par('axprint'));",
    "ax_agg": ("onlyAx();[...$('axtp').options].forEach(o=>{o.selected=true;});fire($('axtp'),'change');"
               "tick('axagg',true);hl(par('axagg'),$('axtp'));"),
    "dom_gt": "$('dom').value='GT';fire($('dom'),'change');hl($('dom'),$('fem'));",
    "disp_points": "tick('fit',false);tick('ell',false);hl(par('fit'),par('ell'));",
    "disp_fit": "tick('pts',false);tick('ell',false);hl(par('pts'),par('ell'));",
    "disp_linear": "tick('logy',false);hl(par('logy'));",
    "sort_tab": "show('sort');hl($('sortv'),$('sortagg'),par('logx'));",
    "fit_tab": "show('fit');",
    "dies_tab": "show('dies');",
    "pet_tab": "show('pet');",
    "s2t_tab": "show('s2t');",
}


def shoot(html_text: str, name: str, js: str, out_dir: Path) -> Path:
    head, sep, tail = html_text.rpartition("</body>")
    page = head + "<script>(function(){" + PRE + js + "})();</script>" + sep + tail
    tmp = Path(tempfile.mkdtemp(prefix="petshot_"))
    src = tmp / f"{name}.html"
    src.write_text(page, encoding="utf-8")
    raw = tmp / f"{name}_raw.png"
    cmd = [EDGE, "--headless=new", "--disable-gpu", "--use-angle=swiftshader", "--enable-unsafe-swiftshader",
           f"--user-data-dir={tmp / 'profile'}", "--hide-scrollbars", f"--window-size={SIZE[0]},{SIZE[1]}",
           "--virtual-time-budget=40000", f"--screenshot={raw}", src.as_uri()]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
    if not raw.exists():
        raise RuntimeError(f"no screenshot for {name}")
    out = out_dir / f"{name}.png"
    Image.open(raw).convert("RGB").quantize(colors=256, method=Image.Quantize.MEDIANCUT).save(out, optimize=True)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--html", required=True, help="built PET SICC HTML")
    ap.add_argument("--only", default="", help="comma-separated scenario names")
    a = ap.parse_args()
    out_dir = HERE / "doc_images"
    out_dir.mkdir(exist_ok=True)
    text = Path(a.html).read_text(encoding="utf-8")
    names = [n for n in a.only.split(",") if n] or list(SCENARIOS)
    for n in names:
        p = shoot(text, n, SCENARIOS[n], out_dir)
        print(f"{n}: {p.stat().st_size // 1024} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

