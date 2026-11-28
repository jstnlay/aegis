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

A copy that a failed attempt just fell back to is *trusted* for
CHECK_INTERVAL_SECONDS: Strapi is read with a five-second budget, so contacting
it on every request while it is asleep would make every reader wait those five
seconds for an answer the copy already holds. The marker is set on the failure,
not on the success, so an awake Strapi is still asked on every read — that costs
one fast round trip and is what keeps an entry deleted straight in Strapi from
hiding behind the copy until the interval lapses.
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

# How long a remembered copy answers on its own after a failed attempt.
# Long enough that a sleeping CMS costs readers no wait, short enough that a
# direct edit in Strapi shows up without an admin touching AEGIS.
CHECK_INTERVAL_SECONDS = 300

# Per-key marker, in the cache alone: the durable copy has no column for "when
# did this last fall back", and it does not need one - losing the cache only
# costs one real attempt after the next cold start.
_OUTAGE_SUFFIX = "outage"


def announcement_key(document_id):
    return f"announcement:{document_id}"


def resource_key(document_id):
    return f"resource:{document_id}"


def read_through(key, fetch):
    """
    Return `fetch()`'s value, remembered under `key`.

    A copy that a failed attempt just fell back to answers on its own for
    CHECK_INTERVAL_SECONDS, so a sleeping Strapi is not made to stall every
    reader for the client's five-second budget. A success leaves no marker:
    Strapi is awake then, so asking again costs a round trip and keeps an entry
    deleted straight in Strapi from hiding behind the copy.

    An outage with nothing remembered is re-raised, so a first-ever read during
    an outage still answers 502 rather than pretending the school is empty.
    """
    remembered = _remembered(key)
    if remembered is not None and _outage_recently(key):
        return remembered
    try:
        value = fetch()
    except StrapiUnavailableError:
        if remembered is None:
            raise
        _mark_outage(key)
        return remembered
    _remember(key, value)
    _clear_outage(key)
    return value


def forget(*keys):
    """Drop remembered copies after a write, so the next read refetches."""
    cache.delete_many(
        [f"{PREFIX}:{key}" for key in keys]
        + [f"{PREFIX}:{key}:{_OUTAGE_SUFFIX}" for key in keys]
    )
    CmsContentSnapshot.objects.filter(key__in=keys).delete()


def refresh(key, fetch):
    """
    Fetch regardless of the last check, remember the result, return it.

    This is the keepalive's path: its whole point is to make the request, so it
    must not be answered from the copy the way `read_through` may answer a
    reader. It raises the outage to its caller, which is a timer thread that
    logs it.
    """
    value = fetch()
    _remember(key, value)
    _clear_outage(key)
    return value


def _mark_outage(key):
    cache.set(f"{PREFIX}:{key}:{_OUTAGE_SUFFIX}", True, timeout=CHECK_INTERVAL_SECONDS)


def _clear_outage(key):
    cache.delete(f"{PREFIX}:{key}:{_OUTAGE_SUFFIX}")


def _outage_recently(key):
    return cache.get(f"{PREFIX}:{key}:{_OUTAGE_SUFFIX}") is not None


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
