"""Request boundaries, privacy-preserving telemetry and shared throttles."""

import hashlib
import hmac
import json
import logging
import secrets
import sys
import time
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth import logout
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, RequestDataTooBig
from django.db import DatabaseError, transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.utils import timezone

from . import access, proofs, rules
from .models import Throttle

CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; "
    "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; object-src 'none'"
)


def event_log(**values):
    print(json.dumps(values, separators=(",", ":")), file=sys.stderr, flush=True)


def quiet_framework_logs():
    # Suppress framework diagnostics that may contain OIDC codes, tokens or request strings.
    for name in ("django", "waitress", "httpx", "httpcore"):
        logger = logging.getLogger(name)
        logger.handlers = [logging.NullHandler()]
        logger.propagate = False


class Limited(Exception):
    pass


def budget(group, value, count, seconds):
    """A fixed window per keyed subject, shared between workers."""
    key = hmac.new(settings.SECRET_KEY.encode(), f"{group}:{value}".encode(), hashlib.sha256).hexdigest()
    with transaction.atomic():
        now = timezone.now()
        slot, _ = Throttle.objects.select_for_update().get_or_create(
            key=key, defaults={"expires_at": now + timedelta(seconds=seconds), "attempts": 0}
        )
        if slot.expires_at <= now:
            slot.attempts = 0
            slot.expires_at = now + timedelta(seconds=seconds)
        if slot.attempts >= count:
            raise Limited
        slot.attempts += 1
        slot.save(update_fields=["expires_at", "attempts"])


def problem(request, status, error, detail):
    if status == 503 and request.path_info == "/health/ready":
        response = JsonResponse({"status": "unavailable"}, status=503)
    elif request.path_info.startswith("/api/"):
        response = JsonResponse(
            {"error": error, "message": detail, "request_id": getattr(request, "trace", "")}, status=status
        )
    else:
        response = HttpResponse(detail, status=status, content_type="text/plain; charset=utf-8")
    if status == 429:
        response["Retry-After"] = "60"
    return response


def csrf_failure(request, reason=""):
    return problem(request, 403, "csrf", "The session or form expired. Reload the page and try again.")


def not_found(request, exception=None):
    return problem(request, 404, "not_found", "Resource not found.")


def forbidden(request, exception=None):
    return problem(request, 403, "forbidden", "This operation is not permitted.")


def invalid(request, exception=None):
    return problem(request, 400, "bad_request", "Check the request format and size.")


def unavailable(request):
    return problem(
        request, 500, "unavailable", "The operation could not be completed. Check the server logs."
    )


class LoginPolicy:
    """Require a fresh session after an identity provider or assurance policy change."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (
            not request.path_info.startswith(("/api/", "/health/", "/assets/"))
            and request.user.is_authenticated
        ):
            method = request.session.get("login_method", "local")
            if settings.LOGIN_MODE not in (method, "both") or (
                method == "oidc"
                and (not settings.OIDC or request.session.get("oidc_policy") != settings.OIDC.session_policy)
            ):
                logout(request)
        return self.get_response(request)


class Boundary:
    def __init__(self, get_response):
        self.get_response = get_response
        self.authority = urlsplit(settings.ORIGIN).netloc.lower()
        quiet_framework_logs()

    def __call__(self, request):
        start = time.perf_counter()
        request.trace = secrets.token_hex(12)
        host = request.META.get("HTTP_HOST", "").lower()
        size = request.META.get("CONTENT_LENGTH", "") or "0"
        if host != self.authority:
            response = problem(request, 400, "host", "Use the configured installation origin.")
        elif not (
            size.isascii()
            and size.isdigit()
            and len(size) <= 10
            and int(size) <= settings.DATA_UPLOAD_MAX_MEMORY_SIZE
        ):
            response = problem(request, 413, "too_large", "The request is too large.")
        elif request.path_info.startswith("/api/") and "HTTP_ORIGIN" in request.META:
            response = forbidden(request)
        else:
            from .deployment import enforce

            try:
                if request.path_info != "/health/live":
                    enforce(startup=True)
            except Exception as exc:
                request.failure = type(exc).__name__
                response = problem(
                    request,
                    503,
                    "unavailable",
                    "Installation unavailable. Ask the operator to check recovery and configuration.",
                )
            else:
                response = self.get_response(request)
        response["Content-Security-Policy"] = CSP
        response["X-Content-Type-Options"] = "nosniff"
        response["X-Frame-Options"] = "DENY"
        # Sending Origin: null breaks same-site form CSRF checks in modern browsers.
        response["Referrer-Policy"] = (
            "no-referrer" if request.path_info == "/sso/callback/" else "same-origin"
        )
        response["Cache-Control"] = "no-store"
        response["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
        response["X-Request-Id"] = request.trace
        if response.status_code >= 400 or not request.path_info.startswith(("/assets/", "/health/")):
            event_log(
                request_id=request.trace,
                route=getattr(request.resolver_match, "url_name", None),
                status=response.status_code,
                duration_ms=round((time.perf_counter() - start) * 1000),
                **({"failure": request.failure} if hasattr(request, "failure") else {}),
            )
        return response

    def process_exception(self, request, exception):
        request.failure = type(exception).__name__
        if isinstance(exception, Limited):
            return problem(
                request, 429, "rate_limited", "Too many attempts. Retry after the current limit window."
            )
        if isinstance(exception, (Http404, ObjectDoesNotExist)):
            return not_found(request)
        if isinstance(exception, PermissionDenied):
            return forbidden(request)
        if isinstance(exception, RequestDataTooBig):
            return problem(request, 413, "too_large", "The request is too large.")
        if isinstance(exception, rules.Refusal):
            status, code = 400, "invalid_input"
            if isinstance(exception, access.Conflict):
                status, code = 409, "conflict"
            if isinstance(exception, access.Gone):
                status, code = 410, "gone"
            return problem(request, status, code, str(exception))
        if isinstance(exception, (proofs.IntegrityError, DatabaseError)):
            return problem(
                request, 503, "unavailable", "Verification or storage unavailable. Contact the operator."
            )
        return None
