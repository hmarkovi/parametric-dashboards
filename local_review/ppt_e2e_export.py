"""End-to-end check of the report's 'Export to PPT' button: loads the PPT-enabled page in headless Edge, runs the page's own
exportPpt() against the live service on 127.0.0.1:8765 and prints the status line the page shows."""
import html as _h
import os
import subprocess
import sys
import tempfile
from pathlib import Path

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
if not os.path.exists(EDGE):
    EDGE = r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"
PAGE = Path(sys.argv[1] if len(sys.argv) > 1 else
            r"R:\Products\NVL\NVL-AX\Parametric tools automation\Published\PPT-enabled\NVLAX_Parametric_Tracking_LATEST_PPT.html")

TAIL = """<script>
window.addEventListener('load', function () {
  const out = document.createElement('pre'); out.id = '__e2e'; document.body.appendChild(out);
  out.textContent = 'started; sels=' + (typeof SELS !== 'undefined' ? SELS.size : 'n/a') + ' TT_P=' + (typeof TT_P !== 'undefined' ? TT_P : 'n/a');
  try { exportPpt(); } catch (e) { out.textContent = 'EXC ' + e; return; }
  const t0 = Date.now();
  const iv = setInterval(function () {
    const m = document.querySelector('#ppt-msg'); const txt = m ? m.textContent : '';
    out.textContent = 'msg=' + txt;
    if (/^Saved/.test(txt) || /failed|not reachable|Select at least/.test(txt)) clearInterval(iv);
  }, 500);
});
</script>"""


def main():
    t = PAGE.read_text(encoding="utf-8").replace("</body>", TAIL + "</body>", 1)
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "page.html"
        f.write_text(t, encoding="utf-8")
        r = subprocess.run([EDGE, "--headless=new", "--disable-gpu", "--no-sandbox", "--virtual-time-budget=240000",
                            "--user-data-dir=" + str(Path(td) / "prof"), "--dump-dom", f.as_uri()],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
    dom = r.stdout
    i = dom.find('<pre id="__e2e">')
    if i < 0:
        print("no output; stderr tail:", r.stderr[-1200:])
        sys.exit(1)
    j = dom.index("</pre>", i)
    print(_h.unescape(dom[i + len('<pre id="__e2e">'):j]))


if __name__ == "__main__":
    main()
