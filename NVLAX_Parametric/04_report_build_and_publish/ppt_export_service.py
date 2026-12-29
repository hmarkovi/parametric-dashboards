"""Local helper service behind the "Export to PPT" button of the parametric tabs report.

Listens on 127.0.0.1 only. The report (opened from a file or a share) posts the filtered content as JSON to /export;
the service fills the rollup PowerPoint template and saves the deck to the output folder.

    python ppt_export_service.py [--port 8765] [--out-dir "R:\\Products\\NVL\\NVL-AX\\Automatic PPT"] [--template <rollup.pptx>]
        [--allow-group mpe.cdg.idc.pbs@intel.com]

Access: only members (nested membership included) of the --allow-group distribution list may export. /ping tells the report page whether the
signed-in Windows user is a member, and the page shows the "Export to PPT" button only then. Any failure of the directory lookup counts as
"not a member". --allow-group "" switches the check off.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ppt_builder import build_deck  # noqa: E402

DEFAULT_OUT = Path(r"R:\Products\NVL\NVL-AX\Automatic PPT")
DEFAULT_TEMPLATE = Path(r"R:\Products\NVL\NVL-AX\Parametric tools automation\Parametric dashboard\2026_46_NVL-AX_Parametric_rollup.pptx")
DEFAULT_GROUP = "mpe.cdg.idc.pbs@intel.com"
MAX_BODY = 400 * 1024 * 1024
LOCK = threading.Lock()
MEMBER_TTL = 600  # seconds a membership answer is reused
_MEMBER_CACHE: dict[tuple[str, str], tuple[float, bool]] = {}
_MAIL_RX = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+$")
_USER_RX = re.compile(r"^[A-Za-z0-9._\-]+$")
# The distribution list lives in another domain than the user, so it is searched in the global catalog: first the user's own
# memberOf (direct membership), then the list's members, expanding nested groups (capped).
_PS_CHECK = r"""
$ErrorActionPreference = 'Stop'
function Esc($s) { $s -replace '\\','\5c' -replace '\(','\28' -replace '\)','\29' -replace '\*','\2a' }
$gc = [adsi]('GC://' + ([adsi]'LDAP://RootDSE').rootDomainNamingContext[0])
function Q($f, $p) { $s = [adsisearcher]$f; $s.SearchRoot = $gc; [void]$s.PropertiesToLoad.AddRange($p); $s.FindOne() }
$g = Q "(&(objectClass=group)(mail=$env:PPT_GROUP_MAIL))" @('distinguishedname')
if (-not $g) { 'NOGROUP'; exit }
$gdn = $g.Properties['distinguishedname'][0]
$local = ([adsisearcher]"(&(objectCategory=person)(objectClass=user)(sAMAccountName=$env:PPT_USER))").FindOne()
if (-not $local) { 'NOUSER'; exit }
$udn = $local.Properties['distinguishedname'][0]
$u = Q "(distinguishedName=$(Esc $udn))" @('memberof')
if ((@($u.Properties['memberof']) + @($local.Properties['memberof'])) -contains $gdn) { 'MEMBER'; exit }
$seen = @{ $gdn = 1 }; $queue = New-Object System.Collections.Queue; $queue.Enqueue($gdn); $n = 0
while ($queue.Count -gt 0 -and $n -lt 60) {
  $n++; $r = Q "(distinguishedName=$(Esc $queue.Dequeue()))" @('member')
  foreach ($m in @($r.Properties['member'])) {
    if ($m -eq $udn) { 'MEMBER'; exit }
    if (-not $seen.ContainsKey($m) -and $m -match 'OU=(Distribution|Groups|Security)') { $seen[$m] = 1; $queue.Enqueue($m) }
  }
}
'NOTMEMBER'
"""


def is_member(group_mail: str, user: str | None = None) -> bool:
    """True when the Windows user belongs (directly or nested) to the group with this mail address. Fails closed."""
    if not group_mail:
        return True
    user = user or getpass.getuser()
    if not _MAIL_RX.match(group_mail) or not _USER_RX.match(user):
        return False
    key = (group_mail.lower(), user.lower())
    hit = _MEMBER_CACHE.get(key)
    if hit and time.time() - hit[0] < MEMBER_TTL:
        return hit[1]
    try:
        env = {**os.environ, "PPT_GROUP_MAIL": group_mail, "PPT_USER": user}
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _PS_CHECK],
                           capture_output=True, text=True, timeout=45, env=env)
        ok = r.stdout.strip().splitlines()[-1:] == ["MEMBER"]
    except Exception as exc:  # noqa: BLE001 - any lookup failure means no access
        print(f"membership lookup failed: {exc}", flush=True)
        return False
    _MEMBER_CACHE[key] = (time.time(), ok)
    return ok


def _origin_ok(origin: str | None) -> bool:
    """a report opened from a file has the origin 'null'; also allow pages served from this machine"""
    if not origin or origin == "null":
        return True
    u = urlparse(origin)
    if u.scheme == "file":  # some browsers send 'file://' for local files
        return True
    host = u.hostname
    return host in ("127.0.0.1", "localhost")


def make_handler(template: Path, out_dir: Path, group: str = DEFAULT_GROUP):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, obj: dict):
            body = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin") or "*")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin") or "*")
            self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.end_headers()

        def do_GET(self):
            if self.path == "/ping":
                self._send(200, {"ok": True, "out_dir": str(out_dir), "template": str(template), "member": is_member(group)})
            else:
                self._send(404, {"ok": False, "error": "not found"})

        def do_POST(self):
            if self.path != "/export":
                self._send(404, {"ok": False, "error": "not found"})
                return
            if not _origin_ok(self.headers.get("Origin")):
                self._send(403, {"ok": False, "error": "origin not allowed"})
                return
            if not is_member(group):
                self._send(403, {"ok": False, "error": f"Export to PPT is limited to the members of {group}."})
                return
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > MAX_BODY:
                    raise ValueError("empty or oversized request")
                payload = json.loads(self.rfile.read(n).decode("utf-8"))
                if not template.is_file():
                    raise FileNotFoundError(f"template not found: {template}")
                with LOCK:
                    out = build_deck(payload, template, out_dir)
                print(f"saved {out}", flush=True)
                self._send(200, {"ok": True, "path": str(out)})
            except Exception as e:  # noqa: BLE001 - reported to the report page
                traceback.print_exc()
                self._send(500, {"ok": False, "error": f"{type(e).__name__}: {e}"})

        def log_message(self, fmt, *args):  # quiet
            pass

    return Handler


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--template", type=Path, default=DEFAULT_TEMPLATE)
    ap.add_argument("--allow-group", default=DEFAULT_GROUP, help="Mail address of the distribution list allowed to export ('' = no check).")
    a = ap.parse_args()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(a.template, a.out_dir, a.allow_group))
    print(f"PPT export service on http://127.0.0.1:{a.port}  ->  {a.out_dir}\n  template: {a.template}\n"
          f"  allowed group: {a.allow_group or '(no check)'}; user {getpass.getuser()} member: {is_member(a.allow_group)}\n  (Ctrl+C to stop)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
