"""
Last-known-good copies of CMS reads.

Strapi runs on a free Render instance that sleeps after a quiet period and can
take most of a minute to answer again. The Django proxy reads it with a
five-second budget, so the first request after that sleep used to end as
"Content service is temporarily unavailable": the announcement page and the
admin Content screen reported a broken content service when the CMS was merely
asleep (TC-ADM-12 to TC-ADM-15, TC-GUI-03).

Every successful read is therefore remembered, and a read that fails *because
Strapi is unreachable* falls back to the last copy instead of to an error. A
missing entry is not an outage, so `StrapiNotFoundError` still propagates and a
deleted announcement still 404s rather than coming back from the cache.

The copy is stored with no expiry on purpose: showing the announcements the
school published yesterday is a smaller lie than claiming it has no content
service, and every successful read replaces it. Writes forget the affected
keys, so an edit never serves the version it replaced.
"""

from django.core.cache import cache

from .services.strapi_client import StrapiUnavailableError

# Versioned so a later deploy that changes the normalized shape starts from an
# empty cache instead of serving payloads the new serializers cannot read. Bump
# with any change to normalize_announcement / normalize_resource.
PREFIX = "cms:last-good:v1"

# Keys are endpoint-shaped, not user-shaped: the cache holds the normalized
# Strapi payload before role filtering, so every viewer still passes through
# _visible_announcements / _visible_resources and sees only what they may see.
ANNOUNCEMENTS = "announcements"
RESOURCES = "resources"


def announcement_key(document_id):
    return f"announcement:{document_id}"


def resource_key(document_id):
    return f"resource:{document_id}"


def read_through(key, fetch):
    """
    Return `fetch()`'s value, remembered under `key`.

    On a Strapi outage the remembered copy is returned instead. The outage is
    re-raised when nothing has been remembered yet, so a first-ever read during
    an outage still answers 502 rather than pretending the school is empty.
    """
    cache_key = f"{PREFIX}:{key}"
    try:
        value = fetch()
    except StrapiUnavailableError:
        remembered = cache.get(cache_key)
        if remembered is None:
            raise
        return remembered
    cache.set(cache_key, value, timeout=None)
    return value


def forget(*keys):
    """Drop remembered copies after a write, so the next read refetches."""
    cache.delete_many([f"{PREFIX}:{key}" for key in keys])
