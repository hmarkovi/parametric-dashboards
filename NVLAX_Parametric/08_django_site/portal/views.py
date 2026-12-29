import json
import logging
import re

from django.conf import settings
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_http_methods, require_POST

from . import data, release
from .access import EMAIL_RE, USER_RE, classify_email, lookup_mail, normalize_email
from .models import AccessRequest, AllowedUser, Comment

logger = logging.getLogger(__name__)

TP_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")
SHORT_RE = re.compile(r"^[A-Za-z0-9_.\-]{0,64}$")


# ---- helpers -------------------------------------------------------------------------
def owner_only(view):
    def wrapper(request, *a, **kw):
        if request.nvlax_role != "owner":
            return JsonResponse({"error": "owner role required"}, status=403)
        return view(request, *a, **kw)

    wrapper.__name__ = view.__name__
    return wrapper


def owner_page(view):
    def wrapper(request, *a, **kw):
        if request.nvlax_role != "owner":
            return redirect("/")
        return view(request, *a, **kw)

    wrapper.__name__ = view.__name__
    return wrapper


def _tp(request):
    tp = request.GET.get("tp", "")
    if not TP_RE.match(tp) or tp not in data.list_tps():
        raise ValueError("unknown tp")
    return tp


def api(view):
    """Uniform JSON errors: 400 for bad input, no internals leaked."""

    def wrapper(request, *a, **kw):
        try:
            return view(request, *a, **kw)
        except (ValueError, KeyError, TypeError) as exc:
            return JsonResponse({"error": f"bad request: {exc}"}, status=400)
        except Exception:  # noqa: BLE001
            logger.exception("api error %s", request.path)
            return JsonResponse({"error": "server error"}, status=500)

    wrapper.__name__ = view.__name__
    return wrapper


# ---- pages ---------------------------------------------------------------------------
@ensure_csrf_cookie
def index(request):
    rel = release.current()
    owner = request.nvlax_role == "owner"
    return render(request, "portal/index.html", {
        "user": request.nvlax_user, "role": request.nvlax_role,
        "release_id": rel["id"], "published": rel["published"],
        "pending": AccessRequest.objects.filter(status=AccessRequest.PENDING).count() if owner else 0,
    })


def _report_file(ppt=False):
    rel = release.current()
    return rel["ppt_file"] if ppt else rel["report_file"]


def report_latest(request):
    f = _report_file(ppt=False)
    if not f.is_file():
        raise Http404("report not published")
    return FileResponse(open(f, "rb"), content_type="text/html; charset=utf-8")


def report_latest_ppt(request):
    if request.nvlax_role != "owner":
        return JsonResponse({"error": "owner role required"}, status=403)
    f = _report_file(ppt=True)
    if not f.is_file():
        raise Http404("report not published")
    return FileResponse(open(f, "rb"), content_type="text/html; charset=utf-8")


def report_pet_latest(request):
    f = release.current()["pet_file"]
    if not f.is_file():
        raise Http404("PET SICC report not published")
    return FileResponse(open(f, "rb"), content_type="text/html; charset=utf-8")


def report_sort_cdyn_latest(request):
    f = release.current()["sort_file"]
    if not f.is_file():
        raise Http404("Sort CDYN report not published")
    return FileResponse(open(f, "rb"), content_type="text/html; charset=utf-8")


# ---- APIs ----------------------------------------------------------------------------
@api
def api_tps(request):
    return JsonResponse({"tps": data.tp_overview()})


@api
def api_columns(request):
    return JsonResponse({"tp": _tp(request), "columns": data.columns(_tp(request))})


@api
def api_units(request):
    tp = _tp(request)
    lot = request.GET.get("lot", "")
    vid = request.GET.get("visual_id", "")
    if not (SHORT_RE.match(lot) and SHORT_RE.match(vid)):
        raise ValueError("bad filter")
    cols = [c for c in request.GET.get("columns", "").split(",") if c]
    res = data.units(
        tp, cols, lot or None, vid or None,
        page=request.GET.get("page", 1), page_size=request.GET.get("page_size", 100),
    )
    return JsonResponse(res)


@api
def api_summary(request):
    lot = request.GET.get("lot", "")
    if not SHORT_RE.match(lot):
        raise ValueError("bad filter")
    return JsonResponse(data.summary(_tp(request), request.GET.get("metric", ""), lot or None))


@api
def api_scatter(request):
    return JsonResponse(data.scatter(
        _tp(request), request.GET.get("metric", ""), request.GET.get("max_points"),
    ))


def _comment_dict(c):
    return {
        "id": c.id, "tp": c.tp, "ww": c.ww, "metric": c.metric, "lot": c.lot,
        "visual_id": c.visual_id, "text": c.text, "author": c.author,
        "created": c.created.isoformat(),
    }


@api
@require_http_methods(["GET", "POST"])
def api_comments(request):
    if request.method == "GET":
        qs = Comment.objects.all()
        tp = request.GET.get("tp", "")
        if tp:
            if not TP_RE.match(tp):
                raise ValueError("bad tp")
            qs = qs.filter(tp=tp)
        metric = request.GET.get("metric", "")
        if metric:
            qs = qs.filter(metric=metric[:200])
        return JsonResponse({"comments": [_comment_dict(c) for c in qs[:500]]})

    if request.nvlax_role != "owner":
        return JsonResponse({"error": "owner role required"}, status=403)
    try:
        body = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        raise ValueError("invalid JSON")
    tp = str(body.get("tp", ""))
    text = str(body.get("text", "")).strip()
    if not TP_RE.match(tp) or not text or len(text) > 4000:
        raise ValueError("tp and text (<=4000 chars) required")
    fields = {k: str(body.get(k, ""))[:64] for k in ("ww", "lot", "visual_id")}
    for v in fields.values():
        if not SHORT_RE.match(v):
            raise ValueError("bad field")
    c = Comment.objects.create(
        tp=tp, metric=str(body.get("metric", ""))[:200], text=text,
        author=request.nvlax_user, **fields,
    )
    logger.info("comment %s by %s on %s", c.id, request.nvlax_user, tp)
    return JsonResponse(_comment_dict(c), status=201)


@api
@owner_only
@require_http_methods(["DELETE"])
def api_comment_delete(request, pk):
    deleted, _ = Comment.objects.filter(pk=pk).delete()
    if not deleted:
        raise KeyError("no such comment")
    return JsonResponse({"deleted": pk})


@owner_only
def health(request):
    cfg = settings.NVLAX
    rel = release.current()
    checks = {}
    for name, probe in (
        ("parquet", lambda: len(data.list_tps())),
        ("published", lambda: _report_file().is_file()),
        ("pet_sicc", lambda: release.current()["pet_file"].is_file()),
    ):
        try:
            value = probe()
            checks[name] = {"ok": bool(value), "value": value}
        except OSError as exc:
            # The health endpoint is owner-only. Never expose exception messages,
            # file paths, credentials, or user information in the response.
            checks[name] = {
                "ok": False,
                "error": type(exc).__name__,
                "winerror": getattr(exc, "winerror", None),
            }
    return JsonResponse({
        "mode": "release" if cfg.get("DATA_ROOT") else "live",
        "release": rel["id"], "published": rel["published"], "built": rel["built"],
        "pointer_error": rel["error"], "tps": checks["parquet"].get("value"),
        "published_found": checks["published"].get("value"),
        "pet_sicc_found": checks["pet_sicc"].get("value"),
        "ags_enforce": cfg["ACCESS"]["AGS_ENFORCE"],
        "checks": checks,
    }, status=200 if all(check["ok"] for check in checks.values()) else 503)


# ---- access requests and allow-list management ---------------------------------------
@require_POST
def request_access(request):
    """A signed-in but unlisted user asks the owners for access (one request per IDSID)."""
    user = request.nvlax_user
    message = request.POST.get("message", "").strip()[:500]
    email = lookup_mail(user)
    obj, created = AccessRequest.objects.get_or_create(
        idsid=user, defaults={"email": email, "message": message}
    )
    if not created and obj.status != AccessRequest.APPROVED:
        obj.email, obj.message, obj.status = email or obj.email, message, AccessRequest.PENDING
        obj.save()
    logger.info("access request from %s", user)
    return render(request, "403.html", {
        "username": user, "requested": True,
        "contact": settings.NVLAX.get("CONTACT_EMAIL", ""),
    }, status=403)


@ensure_csrf_cookie
@owner_page
def access_page(request):
    return render(request, "portal/access.html", {"user": request.nvlax_user})


def _allowed_dict(a):
    return {"id": a.id, "email": a.email, "idsid": a.idsid, "role": a.role, "kind": a.kind,
            "added_by": a.added_by, "created": a.created.isoformat()}


def _request_dict(r):
    return {"id": r.id, "idsid": r.idsid, "email": r.email, "message": r.message,
            "status": r.status, "updated": r.updated.isoformat()}


def _json_body(request):
    try:
        body = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        raise ValueError("invalid JSON")
    if not isinstance(body, dict):
        raise ValueError("JSON object expected")
    return body


@api
@owner_only
@require_http_methods(["GET"])
def api_access(request):
    return JsonResponse({
        "allowed": [_allowed_dict(a) for a in AllowedUser.objects.all()[:1000]],
        "requests": [_request_dict(r) for r in AccessRequest.objects.all()[:200]],
        "owners": sorted(settings.NVLAX["ACCESS"]["OWNERS"]),
    })


@api
@owner_only
@require_POST
def api_access_add(request):
    """Add Intel emails and/or IDSIDs (comma, semicolon or whitespace separated) as viewers."""
    body = _json_body(request)
    raw = str(body.get("entries", ""))
    items = [s.lower() for s in re.split(r"[,;\s]+", raw) if s]
    if not items or len(items) > 200:
        raise ValueError("give 1-200 emails or IDSIDs")
    expected_kind = body.get("expected_kind")
    if expected_kind is not None:
        if expected_kind not in {"person", "group"}:
            raise ValueError("expected_kind must be person or group")
        if len(items) != 1 or "@" not in items[0] or not EMAIL_RE.match(items[0]):
            raise ValueError("typed access grants require exactly one valid email address")
        if expected_kind == "group" and body.get("confirm_group") is not True:
            raise ValueError("explicit group confirmation is required")

    added, listed, invalid, groups, unverified = [], [], [], [], []
    for it in items:
        kind = "person"
        exists = False
        if "@" in it:
            if not EMAIL_RE.match(it):
                invalid.append(it)
                continue
            existing = AllowedUser.objects.filter(email=it).first()
            fields = {"email": it}
            if existing:
                if expected_kind is not None and existing.kind != expected_kind:
                    raise ValueError("email is already listed with a different directory type")
                listed.append(it)
                continue
            classified_kind = classify_email(it)
            if expected_kind is not None and classified_kind != expected_kind:
                raise ValueError("email was not verified as the selected directory type; no access added")
            if classified_kind not in {"person", "group"}:
                unverified.append(it)
                continue
            if classified_kind == "group":
                if expected_kind != "group":
                    groups.append(it)
                    continue
                kind = "group"
        else:
            if expected_kind is not None:
                raise ValueError("typed access grants require an email address")
            if not USER_RE.match(it):
                invalid.append(it)
                continue
            exists, fields = AllowedUser.objects.filter(idsid=it).exists(), {"idsid": it}
        if exists:
            listed.append(it)
            continue
        AllowedUser.objects.create(role="viewer", kind=kind, added_by=request.nvlax_user, **fields)
        added.append(it)
        if kind == "group":
            groups.append(it)
    logger.info("access add by %s: %d added", request.nvlax_user, len(added))
    return JsonResponse({
        "added": added, "already_listed": listed, "invalid": invalid,
        "groups": groups, "unverified": unverified,
    })


@api
@owner_only
@require_POST
def api_access_remove(request):
    deleted, _ = AllowedUser.objects.filter(pk=int(_json_body(request).get("id", 0))).delete()
    if not deleted:
        raise KeyError("no such entry")
    return JsonResponse({"removed": True})


@api
@owner_only
@require_POST
def api_access_decide(request):
    body = _json_body(request)
    req = AccessRequest.objects.filter(pk=int(body.get("id", 0))).first()
    if not req:
        raise KeyError("no such request")
    decision = body.get("decision")
    if decision == "approve":
        if not AllowedUser.objects.filter(idsid=req.idsid).exists():
            AllowedUser.objects.create(
                idsid=req.idsid, email=normalize_email(req.email), role="viewer",
                added_by=request.nvlax_user,
            )
        req.status = AccessRequest.APPROVED
    elif decision == "deny":
        req.status = AccessRequest.DENIED
        AllowedUser.objects.filter(idsid=req.idsid).delete()
    else:
        raise ValueError("decision must be approve or deny")
    req.decided_by = request.nvlax_user
    req.save()
    logger.info("access %s for %s by %s", decision, req.idsid, request.nvlax_user)
    return JsonResponse(_request_dict(req))


# ---- error pages (DEBUG is off: never show the technical pages) ----------------------
def error_403(request, exception=None):
    return render(request, "403.html", {"username": getattr(request, "nvlax_user", "")}, status=403)


def error_404(request, exception=None):
    return render(request, "404.html", status=404)


def error_500(request):
    return render(request, "500.html", status=500)
