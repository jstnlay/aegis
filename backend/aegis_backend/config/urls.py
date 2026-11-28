"""
AEGIS Backend URL Configuration.
"""

from urllib.parse import urlsplit

from django.contrib import admin
from django.urls import path, re_path, include
from django.conf import settings
from django.views.static import serve as media_serve

from apps.cms.views import StrapiAnnouncementWebhookView
from core.health import health, ready

urlpatterns = [
    # Probes are also mounted at the root, because that is where a
    # load balancer or an uptime monitor looks for them by default. Both the
    # slashed and the unslashed form answer, so a monitor that probes
    # "/health" does not get a redirect it may not follow.
    path("health", health, name="health-root-noslash"),
    path("ready", ready, name="ready-root-noslash"),
    path("health/", health, name="health-root"),
    path("ready/", ready, name="ready-root"),
    path("api/v1/", include("config.api_v1")),
    # Machine-to-machine webhook receiver for the Strapi CMS (Phase 7).
    # Authenticated via shared-secret header, not AEGIS JWT.
    path("webhooks/strapi/announcements/", StrapiAnnouncementWebhookView.as_view()),
]

# The Django admin site is a second, separate authority: it authenticates on
# `is_staff` and knows nothing about the five role model this API enforces.
# It stays on in development, where it is the fastest way to inspect a
# record, and it is off by default in production (see
# config/settings/production.py) so a deployment does not publish a second
# login surface it does not manage. A deployment that wants it sets
# DJANGO_ENABLE_ADMIN_SITE=true.
if getattr(settings, "ENABLE_ADMIN_SITE", True):
    urlpatterns.insert(0, path("admin/", admin.site.urls))

# Uploaded files (profile photos) are served from the service's own disk when
# no object storage is configured. `django.conf.urls.static.static()` refuses
# to do this with DEBUG=False, so production returned 404 for every photo even
# though the file existed. `serve` itself has no DEBUG gate; it uses
# `safe_join`, so traversal is still refused. An absolute MEDIA_URL means an
# object store already serves the files and nothing is mounted here.
_media_url = urlsplit(settings.MEDIA_URL)
if not _media_url.scheme and not _media_url.netloc:
    urlpatterns += [
        re_path(
            r"^%s(?P<path>.*)$" % settings.MEDIA_URL.lstrip("/"),
            media_serve,
            {"document_root": settings.MEDIA_ROOT},
        )
    ]
