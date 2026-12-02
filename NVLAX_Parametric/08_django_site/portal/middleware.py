"""Identify the user from IIS Windows Authentication and enforce deny-by-default access."""
import logging
import os

from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import render

from .access import USER_RE, resolve_role

logger = logging.getLogger(__name__)

SKIP_PREFIXES = ("/static/",)
# The only route an authenticated but unlisted user may POST to.
UNLISTED_ALLOWED = ("/request-access/",)


def _username(request):
    sso = (
        request.META.get("REMOTE_USER")
        or request.META.get("LOGON_USER")
        or request.META.get("AUTH_USER")
    )
    if not sso and settings.LOCAL_DEV:
        sso = os.environ.get("NVLAX_DEV_USER", "")
    # Domain prefix is not always INTEL (observed GER\user): take the last element.
    return (sso or "").split("\\")[-1].strip().lower()


class AccessMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith(SKIP_PREFIXES):
            return self.get_response(request)

        username = _username(request)
        if not username or not USER_RE.match(username):
            return HttpResponse(
                "Windows authentication required.", status=401, content_type="text/plain"
            )

        role = resolve_role(username)
        request.nvlax_user = username
        request.nvlax_role = role
        if role is None:
            if request.method == "POST" and request.path in UNLISTED_ALLOWED:
                return self.get_response(request)
            logger.warning("access denied: %s %s", username, request.path)
            return render(request, "403.html", {
                "username": username,
                "contact": settings.NVLAX.get("CONTACT_EMAIL", ""),
                "request": request,
            }, status=403)

        response = self.get_response(request)
        if request.path.startswith("/api/") or request.path.startswith("/report/"):
            response["Cache-Control"] = "private, no-store"
        return response
