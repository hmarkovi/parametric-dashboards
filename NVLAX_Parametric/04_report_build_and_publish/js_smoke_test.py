"""Headless-browser smoke test of a built parametric-tabs dashboard.

Loads the HTML in headless Edge/Chrome, clicks through every tab, records script errors and the text of the main
tables, and prints them as JSON. Used to check that the page runs and that the numbers the page computes from the
exact-stats blocks match the generator's CSVs.

    python js_smoke_test.py <dashboard.html> [--out result.json]
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
]

HEAD = """<script>
window.__errs = [];
window.addEventListener('error', function (e) { window.__errs.push('ERR ' + e.message + ' @' + e.lineno + ':' + e.colno); });
window.addEventListener('unhandledrejection', function (e) { window.__errs.push('REJ ' + e.reason); });
</script>"""

TAIL = """<script>
window.addEventListener('load', function () {
  const out = { errors: window.__errs, tabs: {} };
  const txt = s => { const e = document.querySelector(s); return e ? e.innerText : null; };
  const svgs = s => { const e = document.querySelector(s); return e ? e.querySelectorAll('svg').length : null; };
  const tabs = [...document.querySelectorAll('nav button[data-t]')].map(b => b.dataset.t);
  const run = (name, fn) => { try { fn(); } catch (e) { out.errors.push('EXC ' + name + ': ' + (e && e.stack || e)); } };
  tabs.forEach(t => run('tab ' + t, () => {
    document.querySelector('nav button[data-t="' + t + '"]').click();
    out.tabs[t] = {
      svg: document.querySelectorAll('#t-' + t + ' svg, section[data-t="' + t + '"] svg, #' + t + ' svg').length,
      text: (document.querySelector('#t-' + t) || document.querySelector('section[data-t="' + t + '"]') || document.getElementById(t) || {}).innerText
    };
  }));
  ['#v-tbl', '#v-info', '#s-tbl', '#s-info', '#d-tbl', '#d-info', '#o-upm', '#o-units', '#o-minfo'].forEach(s => { out[s] = txt(s); });
  ['#m-grid', '#v-dts', '#s-box', '#s-sc', '#o-cap'].forEach(s => { out['svg ' + s] = svgs(s); });
  const pre = document.createElement('pre'); pre.id = '__smoke'; pre.textContent = JSON.stringify(out);
  document.body.appendChild(pre);
});
</script>"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("html")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    exe = next((b for b in BROWSERS if os.path.exists(b)), None)
    if not exe:
        sys.exit("No Edge/Chrome found")
    t = Path(a.html).read_text(encoding="utf-8")
    t = t.replace("<head>", "<head>" + HEAD, 1).replace("</body>", TAIL + "</body>", 1)
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "page.html"
        f.write_text(t, encoding="utf-8")
        r = subprocess.run([exe, "--headless=new", "--disable-gpu", "--no-sandbox", "--virtual-time-budget=20000",
                            "--user-data-dir=" + str(Path(td) / "prof"), "--dump-dom", f.as_uri()],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    dom = r.stdout
    i = dom.find('<pre id="__smoke">')
    if i < 0:
        print("no smoke output; stderr tail:", r.stderr[-1500:])
        sys.exit(1)
    j = dom.index("</pre>", i)
    import html as _h
    res = json.loads(_h.unescape(dom[i + len('<pre id="__smoke">'):j]))
    if a.out:
        Path(a.out).write_text(json.dumps(res, indent=1), encoding="utf-8")
    print("errors:", res["errors"])
    for k, v in res.items():
        if k not in ("errors", "tabs"):
            print(k, "=>", (v if not isinstance(v, str) else v[:400].replace("\n", " | ")))
    for k, v in res["tabs"].items():
        print("tab", k, "svg", v.get("svg"), "chars", len(v.get("text") or ""))


if __name__ == "__main__":
    main()

