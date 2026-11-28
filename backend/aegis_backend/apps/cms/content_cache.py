"""
Last-known-good copies of CMS reads.

Strapi sleeps after a quiet period and can take most of a minute to answer
again. The Django proxy reads it with a five-second budget, so the first request
after that sleep used to end as "Content service is temporarily unavailable":
the announcement page, the landing page and the admin Content screen reported a
broken content service when the CMS was merely asleep (TC-ADM-12 to TC-ADM-15,
TC-GUI-03).

Every successful read is therefore remembered, and a read that fails *because
Strapi is unreachable* falls back to the last copy instead of to an error. A
missing entry is not an outage, so `StrapiNotFoundError` still propagates and a
deleted announcement still 404s rather than coming back from the copy.

Two stores, on purpose:

- the shared cache, which is the fast path, and
- `CmsContentSnapshot`, a row in Django's own database.

The database copy is what makes "visible every time" true rather than likely.
The free Redis instance loses everything whenever it restarts, so a redeploy
followed by a sleeping Strapi would otherwise show a reader an outage with the
cache empty and nothing else to fall back on.

Copies are stored with no expiry: showing the announcements the school
published yesterday is a smaller lie than claiming it has no content service,
and every successful read replaces them. Writes forget the affected keys, so an
edit never serves the version it replaced.
"""

from datetime import datetime

from django.core.cache import cache

from .models import CmsContentSnapshot
from .services.strapi_client import StrapiUnavailableError

# Versioned so a later deploy that changes the normalized shape starts from
# empty copies instead of serving payloads the new serializers cannot read.
# Bump with any change to normalize_announcement / normalize_resource.
PREFIX = "cms:last-good:v1"

# Keys are endpoint-shaped, not user-shaped: the copies hold the normalized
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
    try:
        value = fetch()
    except StrapiUnavailableError:
        remembered = _remembered(key)
        if remembered is None:
            raise
        return remembered
    _remember(key, value)
    return value


def forget(*keys):
    """Drop remembered copies after a write, so the next read refetches."""
    cache.delete_many([f"{PREFIX}:{key}" for key in keys])
    CmsContentSnapshot.objects.filter(key__in=keys).delete()


def _remember(key, value):
    cache.set(f"{PREFIX}:{key}", value, timeout=None)
    CmsContentSnapshot.objects.update_or_create(
        key=key, defaults={"payload": _to_json(value)}
    )


def _remembered(key):
    """The cached copy if there is one, else the durable one, else None."""
    cached = cache.get(f"{PREFIX}:{key}")
    if cached is not None:
        return cached
    snapshot = CmsContentSnapshot.objects.filter(key=key).first()
    return _from_json(snapshot.payload) if snapshot is not None else None


# A JSON column cannot hold a `datetime`, and two fields of the normalized
# announcement are datetimes: `_visible_announcements` compares `expires_at`
# against `timezone.now()`, so a copy that came back as a string would raise
# instead of hiding an expired announcement. The two helpers below round-trip
# them through the column, tagged so the shape is unambiguous.
_DATETIME_TAG = "__datetime__"


def _to_json(value):
    if isinstance(value, datetime):
        return {_DATETIME_TAG: value.isoformat()}
    if isinstance(value, dict):
        return {key: _to_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_json(item) for item in value]
    return value


def _from_json(value):
    if isinstance(value, dict):
        if set(value) == {_DATETIME_TAG}:
            return datetime.fromisoformat(value[_DATETIME_TAG])
        return {key: _from_json(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_from_json(item) for item in value]
    return value
