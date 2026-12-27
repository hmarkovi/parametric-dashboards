"""Alert delivery for the NVLAX stale-report monitor.

Delivery order: SMTP relay (works with no user session) -> Outlook COM (needs a signed-in user) -> spool file.
The spool is always written when nothing could be delivered, so no alert is silently lost.
De-duplication: one email on first detection, a reminder every `reminder_hours`, one on recovery.
"""
from __future__ import annotations

import datetime as dt
import json
import smtplib
import subprocess
import time
from email.message import EmailMessage
from pathlib import Path

from stale_common import codes


def _smtp(cfg: dict, subject: str, body: str) -> str | None:
    n = cfg["notify"]
    if not (n.get("smtp_host") and n.get("mail_from") and n.get("mail_to")):
        return None
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, n["mail_from"], ", ".join(n["mail_to"])
    msg.set_content(body)
    with smtplib.SMTP(n["smtp_host"], int(n.get("smtp_port", 25)), timeout=30) as s:
        s.send_message(msg)
    return "smtp"


def _outlook(cfg: dict, subject: str, body: str) -> str | None:
    n = cfg["notify"]
    if not n.get("outlook_fallback", True):
        return None
    to = ";".join(n.get("mail_to") or [])
    ps = (
        "$o=New-Object -ComObject Outlook.Application;$m=$o.CreateItem(0);"
        f"$to='{to}';"
        "if(-not $to){$to=$o.Session.CurrentUser.AddressEntry.GetExchangeUser().PrimarySmtpAddress};"
        "$m.To=$to;$m.Subject=$env:NVLAX_SUBJ;$m.Body=$env:NVLAX_BODY;$m.Send()"
    )
    env = {**__import__("os").environ, "NVLAX_SUBJ": subject, "NVLAX_BODY": body}
    r = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=90, env=env)
    return "outlook" if r.returncode == 0 else None


def _spool(cfg: dict, subject: str, body: str) -> str:
    d = Path(cfg["state_dir"]) / "outbox"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"alert_{dt.datetime.now():%Y%m%d_%H%M%S}.json"
    p.write_text(json.dumps({"subject": subject, "body": body}, indent=2), encoding="utf-8")
    return f"spool:{p.name}"


def send_message(cfg: dict, subject: str, body: str, transports=None) -> str:
    """Return the channel used. `transports` (list of callables) is injectable for tests."""
    for fn in transports or (_smtp, _outlook):
        try:
            used = fn(cfg, subject, body)
            if used:
                return used
        except Exception:  # noqa: BLE001  - fall through to the next channel
            continue
    return _spool(cfg, subject, body)


def process(findings: list[dict], cfg: dict, extra_note: str = "", transports=None, now: float | None = None) -> dict:
    """Compare findings to the notification state and send ALERT / REMINDER / RECOVERED messages."""
    now = time.time() if now is None else now
    state_path = Path(cfg["state_dir"]) / "notify_state.json"
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        state = {}
    reminder_s = float(cfg["notify"].get("reminder_hours", 6)) * 3600
    active = {f["code"]: f for f in findings}
    lines, kind = [], None
    for code, f in active.items():
        prev = state.get(code)
        if prev is None:
            lines.append(f"NEW      {code} [{f['severity']}]: {f['detail']}")
            state[code] = {"first": now, "last_sent": now}
            kind = "ALERT"
        elif now - prev["last_sent"] >= reminder_s:
            hours = round((now - prev["first"]) / 3600, 1)
            lines.append(f"ONGOING  {code} ({hours} h): {f['detail']}")
            prev["last_sent"] = now
            kind = kind or "REMINDER"
    recovered = [c for c in list(state) if c not in active]
    for c in recovered:
        lines.append(f"RECOVERED {c}")
        del state[c]
    if recovered and not active:
        kind = "RECOVERED"
    result = {"sent": False, "kind": kind, "channel": None}
    if lines:
        subject = f"[NVLAX] {kind}: " + (", ".join(codes(findings)) if findings else "all clear")
        body = "\n".join(lines + ([""] + [extra_note] if extra_note else []))
        body += "\n\nSite: " + cfg.get("site_url", "") + "\nTriage: see NVLAX_Parametric/09_stale_report_monitoring/README.md"
        result.update(sent=True, channel=send_message(cfg, subject, body, transports), subject=subject)
    state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
    return result
