"""
Keep the Strapi instance awake.

Render puts a free web service to sleep after fifteen minutes without a
request, and waking it takes most of a minute. The uptime workflow warms this
Django service every fifteen minutes; this ticker does the same job for Strapi
from inside that service, so the CMS never reaches the sleep threshold that a
reader experiences as "the content service may be unavailable" (TC-ADM-12 to
TC-ADM-15, TC-GUI-03).

Each tick fetches both feeds, so one pass both keeps Strapi awake and replaces
the copies a reader would fall back on. That keeps CMS reads correct even if
Strapi sleeps anyway - a throttled workflow, a redeploy, or an instance that
Render recycled.

Enabled by CMS_KEEPALIVE_ENABLED, which development leaves off. The free
deployment leaves it off too: a free Render workspace is granted 750 instance
hours per month, shared, and holding *both* the API and the CMS awake spends
about 1,460 of them, so Render would suspend both at mid-month. It is kept for
a deployment that can pay for the CMS instance; the free one keeps readers
served from the last-known-good copy instead (render.yaml, content_cache.py).
"""

import logging
import threading
import time

from django.conf import settings

from .content_cache import ANNOUNCEMENTS, RESOURCES, refresh
from .services.strapi_client import StrapiClient, StrapiError

logger = logging.getLogger("apps.cms")

_started = threading.Event()


def refresh_cms_content():
    """
    Read both feeds through the cache. Returns how many were refreshed.

    An outage is logged rather than raised: the caller is a timer thread with
    nobody to catch an exception, and the remembered copy is still being
    served to readers while Strapi is away.
    """
    feeds = (
        (ANNOUNCEMENTS, lambda: StrapiClient().list_announcements()),
        (RESOURCES, lambda: StrapiClient().list_resources()),
    )
    refreshed = 0
    for key, fetch in feeds:
        try:
            refresh(key, fetch)
        except StrapiError as exc:
            logger.warning("CMS keepalive could not refresh %s: %s", key, exc)
        else:
            refreshed += 1
    return refreshed


def start_keepalive():
    """
    Start the ticker once per process, or do nothing.

    A no-op unless the deployment asked for it, so a test run, a shell or one
    of the build's management commands never walks off with a live thread.
    """
    if not getattr(settings, "CMS_KEEPALIVE_ENABLED", False):
        return None
    if _started.is_set():
        return None
    _started.set()

    interval = getattr(settings, "CMS_KEEPALIVE_INTERVAL_SECONDS", 300)

    def tick():
        while True:
            refresh_cms_content()
            time.sleep(interval)

    thread = threading.Thread(target=tick, name="cms-keepalive", daemon=True)
    thread.start()
    logger.info("CMS keepalive started, interval %ss", interval)
    return thread
