from django.urls import path

from . import api, build_views, web, workspace_views

handler400 = "atlas_audit.middleware.invalid"
handler403 = "atlas_audit.middleware.forbidden"
handler404 = "atlas_audit.middleware.not_found"
handler500 = "atlas_audit.middleware.unavailable"

urlpatterns = [
    path("health/live", api.live, name="live"),
    path("health/ready", api.ready, name="ready"),
    path("api/v1/runs", api.submit, name="api-submit"),
    path("api/v1/gate", api.gate, name="api-gate"),
    path("api/v1/screenings", api.screen, name="api-screen"),
    path("api/v1/drafts", api.drafts, name="api-drafts"),
    path("api/v1/history", api.history, name="api-history"),
    path("api/v1/metrics", api.metrics, name="api-metrics"),
    path("", web.index, name="index"),
    path("login/", web.signin, name="login"),
    path("sso/", web.sso, name="sso"),
    path("sso/callback/", web.callback, name="callback"),
    path("logout/", web.signout, name="logout"),
    path("password/", web.password, name="password"),
    path("assets/<str:name>", web.asset, name="asset"),
    path("workspaces/", web.workspaces, name="workspaces"),
    path("verification-key.pem", web.public_key, name="public-key"),
    path("offline-verifier.html", web.verifier, name="offline-verifier"),
    path("openapi.json", web.api_schema, name="api-schema"),
    path("w/<slug:slug>/", build_views.overview, name="overview"),
    path("w/<slug:slug>/builds/", build_views.builds, name="builds"),
    path("w/<slug:slug>/builds/new/", build_views.submit, name="submit"),
    path("w/<slug:slug>/builds/<uuid:run_id>/", build_views.build, name="build"),
    path("w/<slug:slug>/suites/", build_views.suites, name="suites"),
    path("w/<slug:slug>/suites/<uuid:suite_id>/", build_views.suite, name="suite"),
    path("w/<slug:slug>/support/", workspace_views.support, name="support"),
    path("w/<slug:slug>/support/<uuid:screening_id>/", workspace_views.screening, name="screening"),
    path("w/<slug:slug>/controls/", workspace_views.control_panel, name="controls"),
    path("w/<slug:slug>/events/", workspace_views.log, name="log"),
    path("w/<slug:slug>/access/", workspace_views.team, name="team"),
    path("w/<slug:slug>/usage/", workspace_views.usage, name="usage"),
    path("w/<slug:slug>/integration/", web.integrate, name="connect"),
    path("w/<slug:slug>/examples/<str:name>", web.example, name="example"),
]
