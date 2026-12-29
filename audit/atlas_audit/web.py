"""Common HTML views. Workspace membership is rechecked on each request and each write."""

from functools import wraps
from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import __version__, access, api, controls, examples, oidc, proofs
from .engine.canonical import canonical_bytes
from .engine.review import contract
from .middleware import budget
from .models import Identity, Member
from .rules import Refusal, require

SECTIONS = {
    "overview": "Overview",
    "builds": "Build reviews",
    "suites": "Test suites",
    "support": "Support checks",
    "log": "Event log",
    "controls": "Controls",
    "usage": "Usage",
    "team": "Access",
    "connect": "Integration",
}


def page(request, template, *, status=200, **context):
    return render(
        request,
        template + ".html",
        {
            "version": __version__,
            "origin": settings.ORIGIN,
            "login_mode": settings.LOGIN_MODE,
            "sso": bool(settings.OIDC),
            "today": timezone.now().date(),
            **getattr(request, "panel", {}),
            **context,
        },
        status=status,
    )


def download(data, name, content="application/octet-stream"):
    # Some web views render text/csv and application/json form responses as inline pages.
    if isinstance(data, dict):
        data = canonical_bytes(data) + b"\n"
    response = HttpResponse(data, content_type=content)
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    return response


def workspace(section, *, roles=access.ALL, methods=("GET",)):
    def decorate(fn):
        @login_required
        @require_http_methods(methods)
        @wraps(fn)
        def view(request, slug, *args, **kwargs):
            member = (
                Member.objects.select_related("workspace")
                .filter(user=request.user, workspace__slug=slug)
                .first()
            )
            if not member:
                raise Http404
            ws = member.workspace
            subject = access.authorize(ws, request.user, roles)
            request.panel = {
                "ws": ws,
                "limits": controls.counts(ws),
                "member": member,
                "role": member.role,
                "subject": subject.actor,
                "section": section,
                "section_name": SECTIONS[section],
                "is_owner": member.role == access.Role.OWNER,
                "is_reviewer": member.role == access.Role.REVIEWER,
                "can_submit": member.role in access.WRITE,
                "can_detail": member.role in access.DETAIL,
                "can_manage": member.role in {access.Role.OWNER, access.Role.AUDITOR},
            }
            if request.method == "POST":
                budget("browser", str(request.user.pk), 100, 60)
            if request.session.get("workspace") != slug:
                request.session["workspace"] = slug
            try:
                return fn(request, ws, *args, **kwargs)
            except Refusal as exc:
                if request.method == "GET":
                    raise
                messages.error(request, str(exc))
                return redirect(request.path)

        return view

    return decorate


def pagination(request, rows, size=25):
    query = request.GET.copy()
    query.pop("page", None)
    return {"listing": Paginator(rows, size).get_page(request.GET.get("page")), "params": query.urlencode()}


def field(request, name, limit=256):
    values = request.POST.getlist(name)
    require(
        len(values) <= 1 and all(len(v) <= limit for v in values),
        "Check the length and number of submitted fields.",
    )
    return values[0].strip() if values else ""


def number(request, name):
    value = field(request, name)
    require(
        bool(value) and len(value) <= 6 and value.isascii() and value.isdigit(),
        "Enter a whole number in each numeric field.",
    )
    return int(value)


def file(request, name, *, optional=False, as_json=False):
    rows = request.FILES.getlist(name)
    if optional and not rows:
        return None
    require(
        len(rows) == 1 and 0 < rows[0].size <= contract.MAX_FILE,
        "Select one nonempty file up to 2 MiB for each required input.",
    )
    raw = rows[0].read()
    if as_json:
        return api.parse_object(raw)
    try:
        return raw.decode("utf8")
    except UnicodeError as exc:
        raise Refusal("Use a UTF-8 encoded file.") from exc


@require_GET
def asset(request, name):
    types = {"app.css": "text/css", "app.js": "text/javascript", "mark.svg": "image/svg+xml"}
    if name not in types:
        raise Http404
    return FileResponse((Path(__file__).parent / "assets" / name).open("rb"), content_type=types[name])


@require_http_methods(["GET", "POST"])
def signin(request):
    if request.user.is_authenticated:
        return redirect("index")
    error = ""
    if request.method == "POST":
        if settings.LOGIN_MODE == "oidc":
            raise PermissionDenied
        username = field(request, "username", 150)
        password = request.POST.get("password", "")
        budget("signin_ip", request.META.get("REMOTE_ADDR", ""), 30, 60)
        budget("signin_name", username.casefold(), 8, 60)
        if len(password) <= 512:
            user = authenticate(request, username=username, password=password)
            if user:
                login(request, user)
                request.session["login_method"] = "local"
                return redirect("index")
        error = "Sign-in failed. Check your username and password."
    return page(request, "login", error=error, status=401 if error else 200)


@require_GET
def sso(request):
    if not settings.OIDC or request.user.is_authenticated:
        return redirect("index")
    budget("sso_ip", request.META.get("REMOTE_ADDR", ""), 30, 60)
    try:
        return redirect(oidc.begin(request.session, settings.OIDC))
    except oidc.ERRORS:
        return page(
            request, "login", error="Unable to start single sign-on. Contact your administrator.", status=503
        )


@require_GET
def callback(request):
    if not settings.OIDC or request.user.is_authenticated:
        return redirect("index")
    try:
        require(
            all(len(request.GET.getlist(k)) == 1 for k in ("state", "code"))
            and request.GET.get("iss", settings.OIDC.issuer) == settings.OIDC.issuer
            and "error" not in request.GET,
            "Invalid sign-in response.",
        )
        sub = oidc.finish(request.session, settings.OIDC, request.GET["state"], request.GET["code"])
        identity = (
            Identity.objects.select_related("user")
            .filter(issuer=settings.OIDC.issuer, subject=sub, user__is_active=True)
            .first()
        )
        if identity:
            login(request, identity.user, backend="django.contrib.auth.backends.ModelBackend")
            request.session.update({"login_method": "oidc", "oidc_policy": settings.OIDC.session_policy})
            return redirect("index")
    except oidc.ERRORS:
        pass
    return page(
        request,
        "login",
        error="Single sign-on failed. Ask your administrator to check the account binding.",
        status=403,
    )


@require_POST
def signout(request):
    logout(request)
    return redirect("login")


@login_required
@require_http_methods(["GET", "POST"])
def password(request):
    if request.session.get("login_method", "local") != "local" or settings.LOGIN_MODE == "oidc":
        raise PermissionDenied
    form = PasswordChangeForm(request.user, request.POST or None)
    if request.method == "POST":
        budget("password", str(request.user.pk), 8, 60)
        if form.is_valid():
            user = form.save()
            update_session_auth_hash(request, user)
            messages.success(request, "Password updated. Other sessions must sign in again.")
            return redirect("index")
    return page(request, "password", form=form)


@login_required
@require_GET
def index(request):
    items = (
        Member.objects.filter(user=request.user)
        .select_related("workspace")
        .order_by("workspace__demo", "workspace__name")
    )
    member = items.filter(workspace__slug=request.session.get("workspace")).first() or items.first()
    if member:
        return redirect("overview", slug=member.workspace.slug)
    return redirect("workspaces")


@login_required
@require_http_methods(["GET", "POST"])
def workspaces(request):
    if request.method == "POST":
        try:
            ws = access.create_workspace(request.user, field(request, "slug"), field(request, "name"))
            return redirect("overview", slug=ws.slug)
        except Refusal as exc:
            messages.error(request, str(exc))
    items = Member.objects.filter(user=request.user).select_related("workspace").order_by("workspace__name")
    return page(request, "workspaces", spaces=items)


@workspace("connect")
def integrate(request, ws):
    from .models import Suite

    return page(
        request,
        "connect",
        key_id=proofs.fingerprint(settings.PUBLIC_KEY),
        suites=Suite.objects.filter(workspace=ws, retired=None).select_related("event").order_by("-event_id"),
    )


@login_required
@require_GET
def public_key(request):
    return download(proofs.public_pem(settings.PUBLIC_KEY), "atlas-public.pem", "application/x-pem-file")


@login_required
@require_GET
def verifier(request):
    from .portable import verifier as html

    return download(html(), "ATLAS-Verify.html")


@login_required
@require_GET
def api_schema(request):
    from .openapi import export

    return download(export(), "openapi.json", "application/json")


@workspace("connect")
def example(request, ws, name):
    if not ws.demo:
        raise Http404
    content = examples.files(ws).get(name)
    if content is None:
        raise Http404
    return download(content, name, "text/csv; charset=utf-8" if name.endswith(".csv") else "application/json")


def request_id():
    return uuid4().hex
