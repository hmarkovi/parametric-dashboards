"""Role resolution: deny by default.

Phase 1: IDSID allow-list (OWNERS / VIEWERS).
Phase 2: AD group membership (AGS_ENFORCE=True, AGS_GROUPS=[AD group CNs]); the lookup runs
ADSI under the IIS app pool identity and honours nested groups. Results are cached,
including negative ones, so a refresh storm cannot spawn a powershell per request.
"""
import logging
import re
import subprocess
import threading
import time

from django.conf import settings

logger = logging.getLogger(__name__)

USER_RE = re.compile(r"^[a-z0-9_.\-]{1,32}$")
GROUP_RE = re.compile(r"^[A-Za-z0-9 _.|&,\-]{1,200}$")

_cache = {}
_lock = threading.Lock()

_PS = r"""
$ErrorActionPreference = 'Stop'
function Esc($s) { $s.Replace('\','\5c').Replace('(','\28').Replace(')','\29').Replace('*','\2a') }
$u = $env:NVLAX_AD_USER
$r = ([adsisearcher]"(&(objectCategory=person)(objectClass=user)(sAMAccountName=$u))").FindOne()
if (-not $r) { 'STATUS=NOT_FOUND'; exit 0 }
'STATUS=FOUND'
$dn = Esc ($r.Properties['distinguishedname'][0])
foreach ($g in ($env:NVLAX_AD_GROUPS -split ';;')) {
  if (-not $g) { continue }
  $q = [adsisearcher]"(&(objectCategory=group)(cn=$(Esc $g))(member:1.2.840.113556.1.4.1941:=$dn))"
  if ($q.FindOne()) { "MEMBER=$g" }
}
"""


def _query_ad_groups(username, groups):
    """Return the subset of `groups` the user belongs to (transitively), or None on error."""
    import os

    env = dict(os.environ, NVLAX_AD_USER=username, NVLAX_AD_GROUPS=";;".join(groups))
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", _PS],
            capture_output=True, text=True, timeout=20, env=env,
        )
    except Exception:  # noqa: BLE001
        logger.exception("AD group lookup failed for %s", username)
        return None
    lines = [ln.strip() for ln in res.stdout.splitlines()]
    if res.returncode != 0 or "STATUS=FOUND" not in lines:
        return None
    return {ln[len("MEMBER="):] for ln in lines if ln.startswith("MEMBER=")}


def is_ags_member(username, groups, ttl):
    if not groups or not USER_RE.match(username):
        return False
    groups = [g for g in groups if GROUP_RE.match(g)]
    key = username
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    found = _query_ad_groups(username, groups)
    allowed = bool(found)
    with _lock:
        _cache[key] = (now, allowed)
    if found is None:
        logger.warning("AD lookup returned no result for %s; denied", username)
    return allowed


EMAIL_RE = re.compile(r"^[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}$")

# Intel has several domains in one forest (amr/gar/ger/ccr...): search the Global Catalog, not just the local domain.
_PS_GC = r"""
$ErrorActionPreference = 'Stop'
function Esc($s) { $s.Replace('\','\5c').Replace('(','\28').Replace(')','\29').Replace('*','\2a') }
$gc = [ADSI]"GC://$([System.DirectoryServices.ActiveDirectory.Forest]::GetCurrentForest().Name)"
function GcFind($f) { [adsisearcher]::new($gc, $f).FindOne() }
"""

_PS_MAIL = _PS_GC + r"""
$r = GcFind "(&(objectCategory=person)(objectClass=user)(sAMAccountName=$(Esc $env:NVLAX_AD_USER)))"
if ($r -and $r.Properties['mail'].Count -gt 0) { 'MAIL=' + $r.Properties['mail'][0] }
"""
_mail_cache = {}


def normalize_email(value):
    value = (value or "").strip().lower()
    return value if EMAIL_RE.match(value) else ""


def lookup_mail(username, ttl=3600):
    """Intel email of the Windows identity (read from AD under the app pool identity), cached."""
    import os

    if not USER_RE.match(username):
        return ""
    now = time.monotonic()
    with _lock:
        hit = _mail_cache.get(username)
        if hit and now - hit[0] < ttl:
            return hit[1]
    mail = ""
    dev = os.environ.get("NVLAX_DEV_EMAIL", "") if settings.LOCAL_DEV else ""
    if dev:
        mail = normalize_email(dev)
    else:
        try:
            res = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", _PS_MAIL],
                capture_output=True, text=True, timeout=20, env=dict(os.environ, NVLAX_AD_USER=username),
            )
            for ln in res.stdout.splitlines():
                if ln.startswith("MAIL="):
                    mail = normalize_email(ln[5:])
        except Exception:  # noqa: BLE001
            logger.exception("AD mail lookup failed for %s", username)
    with _lock:
        _mail_cache[username] = (now, mail)
    return mail


_PS_LISTS = _PS_GC + r"""
$r = GcFind "(&(objectCategory=person)(objectClass=user)(sAMAccountName=$(Esc $env:NVLAX_AD_USER)))"
if (-not $r) { 'STATUS=NOT_FOUND'; exit 0 }
'STATUS=FOUND'
$udn = $r.Properties['distinguishedname'][0]
foreach ($m in ($env:NVLAX_AD_LISTS -split ';;')) {
  if (-not $m) { continue }
  $e = Esc $m
  $g = GcFind "(&(objectCategory=group)(|(mail=$e)(proxyAddresses=smtp:$e)))"
  if (-not $g) { continue }
  $gdn = $g.Properties['distinguishedname'][0]
  # transitive membership is evaluated by a DC of the group's own domain
  $root = 'LDAP://' + (($gdn -split ',' | Where-Object { $_ -like 'DC=*' }) -join ',')
  # the in-chain matching rule takes the DN with its own backslash escapes intact (only filter metachars escaped)
  $uv = $udn.Replace('(','\28').Replace(')','\29').Replace('*','\2a')
  $q = [adsisearcher]::new([ADSI]$root, "(&(objectCategory=group)(distinguishedName=$(Esc $gdn))(member:1.2.840.113556.1.4.1941:=$uv))")
  if ($q.FindOne()) { "MEMBER=$m" }
}
"""

_PS_KIND = _PS_GC + r"""
$e = Esc $env:NVLAX_AD_EMAIL
$r = GcFind "(&(|(objectCategory=group)(objectCategory=person))(|(mail=$e)(proxyAddresses=smtp:$e)))"
if (-not $r) { 'KIND=unknown'; exit 0 }
if ($r.Properties['objectcategory'][0] -match '^CN=Group,') { 'KIND=group' } else { 'KIND=person' }
"""
_list_cache = {}


def _run_ps(script, **env_vars):
    import os

    res = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True, text=True, timeout=30, env=dict(os.environ, **env_vars),
    )
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip()[:200] or f"exit {res.returncode}")
    return [ln.strip() for ln in res.stdout.splitlines()]


def classify_email(email):
    """'group' (distribution list / group), 'person', 'unknown' (not in AD) or None on error."""
    email = normalize_email(email)
    if not email:
        return None
    try:
        for ln in _run_ps(_PS_KIND, NVLAX_AD_EMAIL=email):
            if ln.startswith("KIND="):
                return ln[5:]
    except Exception:  # noqa: BLE001
        logger.exception("AD classify failed for %s", email)
    return None


def member_of_lists(username, list_emails, ttl):
    """True when the user belongs (transitively) to any distribution list / group in `list_emails`.

    Checked live against AD under the app pool identity; results are cached per user and list set,
    negatives included. AD errors deny and are not cached.
    """
    import os

    lists = sorted({e for e in (normalize_email(x) for x in list_emails) if e})
    if not lists or not USER_RE.match(username):
        return False
    if settings.LOCAL_DEV and os.environ.get("NVLAX_DEV_GROUPS"):
        dev = {normalize_email(x) for x in os.environ["NVLAX_DEV_GROUPS"].split(",")}
        return bool(dev & set(lists))
    key = (username, tuple(lists))
    now = time.monotonic()
    with _lock:
        hit = _list_cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    try:
        lines = _run_ps(_PS_LISTS, NVLAX_AD_USER=username, NVLAX_AD_LISTS=";;".join(lists))
    except Exception:  # noqa: BLE001
        logger.exception("AD list lookup failed for %s", username)
        return False
    if "STATUS=FOUND" not in lines:
        logger.warning("AD user %s not found; denied", username)
        return False
    ok = any(ln.startswith("MEMBER=") for ln in lines)
    with _lock:
        _list_cache[key] = (now, ok)
    return ok


def resolve_role(username):
    """'owner', 'viewer' or None (deny).

    Order: settings owners/viewers (bootstrap, cannot be locked out) -> allow-list by IDSID ->
    allow-list by email (email-only entries are bound to the IDSID on first sign-in) ->
    allow-listed distribution lists / groups (live AD membership) -> AGS groups.
    """
    from .models import AllowedUser

    cfg = settings.NVLAX["ACCESS"]
    if username in {u.lower() for u in cfg["OWNERS"]}:
        return "owner"
    if username in {u.lower() for u in cfg["VIEWERS"]}:
        return "viewer"
    owner_lists = cfg.get("OWNER_LISTS", [])
    if owner_lists and member_of_lists(username, owner_lists, cfg.get("AGS_CACHE_SECONDS", 900)):
        return "owner"
    row = AllowedUser.objects.filter(idsid=username).first()
    if row:
        return row.role
    unbound = AllowedUser.objects.filter(idsid="", kind="person").exclude(email="")
    if unbound.exists():
        mail = lookup_mail(username)
        row = unbound.filter(email=mail).first() if mail else None
        if row:
            row.idsid = username
            row.save(update_fields=["idsid"])
            logger.info("bound %s to %s", row.email, username)
            return row.role
    group_emails = list(AllowedUser.objects.filter(kind="group").values_list("email", flat=True))
    if group_emails and member_of_lists(username, group_emails, cfg.get("AGS_CACHE_SECONDS", 900)):
        return "viewer"
    if cfg.get("AGS_ENFORCE") and is_ags_member(
        username, cfg.get("AGS_GROUPS", []), cfg.get("AGS_CACHE_SECONDS", 900)
    ):
        return "viewer"
    return None
