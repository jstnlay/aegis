"""
CMS integration views.

1. StrapiAnnouncementWebhookView — machine-to-machine webhook receiver
   for Strapi entry.publish events. Authenticated via a shared secret
   header (constant-time comparison); never exposed to AEGIS end users.

2. Announcement/resource read-through proxies — authenticated AEGIS
   users consume CMS content through Django, which remains authoritative
   for role-based visibility. Privileged Strapi admin APIs are never
   exposed.

3. CmsResourceFileDownload — SEC-007 authorized streaming proxy for
   Strapi-hosted Resource files. The browser never receives an
   unrestricted Strapi media URL; bytes are fetched server-side from
   the trusted Strapi origin only after the same audience/role
   authorization that gates Resource metadata.

Reads go through `content_cache.read_through`: Strapi sleeps on the free
Render plan, and the last successful answer is served while it does, so a
sleeping CMS reads as a slightly stale school rather than a broken one.
"""

import hmac
import json
import logging
from urllib.parse import unquote

from django.conf import settings
from django.http import StreamingHttpResponse
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.exceptions import NotFound
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .content_cache import (
    ANNOUNCEMENTS,
    RESOURCES,
    announcement_key,
    forget,
    read_through,
    resource_key,
)
from .models import SystemSetting
from .serializers import (
    CmsAnnouncementSerializer,
    CmsAnnouncementWriteSerializer,
    CmsResourceSerializer,
    CmsResourceWriteSerializer,
    SystemSettingSerializer,
)
from .services.strapi_client import (
    StrapiClient,
    StrapiError,
    StrapiNotFoundError,
    StrapiUnavailableError,
)
from .services.webhook import process_announcement_webhook
from core.permissions import IsAdminUser
from core.throttling import WebhookRateThrottle

logger = logging.getLogger("apps.cms")

WEBHOOK_SECRET_HEADER = "X-AEGIS-Webhook-Secret"


class StrapiAnnouncementWebhookView(APIView):
    """
    POST /webhooks/strapi/announcements/

    Receiver for the Strapi "AEGIS Django" webhook (entry.publish).

    Defense layers (in order): per-IP request-rate cap (SEC-002),
    shared-secret verification, canonical refetch from Strapi.
    """

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [WebhookRateThrottle]

    def post(self, request):
        secret = settings.STRAPI_WEBHOOK_SECRET
        if not secret:
            logger.error("Strapi webhook received but STRAPI_WEBHOOK_SECRET is not configured")
            return Response(
                {"detail": "Webhook integration is not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        provided = request.headers.get(WEBHOOK_SECRET_HEADER, "")
        if not provided or not hmac.compare_digest(provided, secret):
            logger.warning("Rejected Strapi webhook with invalid or missing secret header")
            return Response(
                {"detail": "Invalid webhook authentication."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        try:
            payload = json.loads(request.body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return Response(
                {"detail": "Malformed JSON body."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not isinstance(payload, dict):
            return Response(
                {"detail": "Unexpected webhook payload."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        result_status, http_status = process_announcement_webhook(payload)
        return Response({"status": result_status}, status=http_status)


def _viewer_is_staff(user):
    return user.role in ("faculty", "guidance", "admin")


def _visible_announcements(announcement_list, user):
    """
    Filter normalized announcements by viewer role.

    - Role targeting: ["all"] or containing the viewer's role.
    - Expiry: expired announcements are hidden from students/parents;
      staff keep full operational visibility.
    """
    now = timezone.now()
    visible = []
    for item in announcement_list:
        roles = item["target_roles"]
        if "all" not in roles and user.role not in roles:
            continue
        expires_at = item.get("expires_at")
        if (
            not _viewer_is_staff(user)
            and expires_at is not None
            and expires_at <= now
        ):
            continue
        visible.append(item)
    return visible


def _visible_resources(resource_list, user):
    """Filter normalized resources by audience and active flag."""
    return [
        item
        for item in resource_list
        if item["is_active"]
        and ("all" in item["target_audience"] or user.role in item["target_audience"])
    ]


def _public_announcements(announcement_list):
    """
    Anonymous landing-page feed.

    Only announcements targeted at everyone (`target_roles=["all"]`) that
    have not expired. Role-targeted and expired items never leave the
    server for an unauthenticated viewer.
    """
    now = timezone.now()
    visible = []
    for item in announcement_list:
        if "all" not in item["target_roles"]:
            continue
        expires_at = item.get("expires_at")
        if expires_at is not None and expires_at <= now:
            continue
        visible.append(item)
    return visible


def _public_resources(resource_list):
    """Anonymous landing-page feed: active resources with `target_audience=["all"]`."""
    return [
        item
        for item in resource_list
        if item["is_active"] and "all" in item["target_audience"]
    ]


class CmsAnnouncementList(generics.ListAPIView):
    serializer_class = CmsAnnouncementSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        items = _cms_read(
            ANNOUNCEMENTS,
            lambda: StrapiClient().list_announcements(),
            lambda: _strapi_patient_client().list_announcements(),
        )
        return _visible_announcements(items, self.request.user)

    def list(self, request, *args, **kwargs):
        try:
            return super().list(request, *args, **kwargs)
        except StrapiError:
            return _cms_unavailable_response()


class CmsAnnouncementDetail(generics.RetrieveAPIView):
    serializer_class = CmsAnnouncementSerializer
    permission_classes = [IsAuthenticated]
    lookup_url_kwarg = "document_id"

    def get_object(self):
        document_id = self.kwargs[self.lookup_url_kwarg]
        announcement = _cms_read(
            announcement_key(document_id),
            lambda: StrapiClient().get_announcement(document_id),
            lambda: _strapi_patient_client().get_announcement(document_id),
        )
        visible = _visible_announcements([announcement], self.request.user)
        if not visible:
            raise NotFound("Announcement not found.")
        return visible[0]

    def retrieve(self, request, *args, **kwargs):
        try:
            return super().retrieve(request, *args, **kwargs)
        except StrapiNotFoundError:
            raise NotFound("Announcement not found.")
        except StrapiError:
            return _cms_unavailable_response()


class CmsResourceList(generics.ListAPIView):
    serializer_class = CmsResourceSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        items = _cms_read(
            RESOURCES,
            lambda: StrapiClient().list_resources(),
            lambda: _strapi_patient_client().list_resources(),
        )
        return _visible_resources(items, self.request.user)

    def list(self, request, *args, **kwargs):
        try:
            return super().list(request, *args, **kwargs)
        except StrapiError:
            return _cms_unavailable_response()


class PublicCmsAnnouncementList(generics.ListAPIView):
    """
    GET /api/v1/cms/announcements/public/

    Anonymous feed for the public landing page. No authentication, no user
    object — only `target_roles=["all"]`, unexpired announcements are
    returned. Strapi outages still answer 502 with the same honest body.
    """

    serializer_class = CmsAnnouncementSerializer
    permission_classes = [AllowAny]
    authentication_classes = []

    def get_queryset(self):
        return _public_announcements(
            _cms_read(
                ANNOUNCEMENTS,
                lambda: StrapiClient().list_announcements(),
                lambda: _strapi_patient_client().list_announcements(),
            )
        )

    def list(self, request, *args, **kwargs):
        try:
            return super().list(request, *args, **kwargs)
        except StrapiError:
            return _cms_unavailable_response()


class PublicCmsResourceList(generics.ListAPIView):
    """
    GET /api/v1/cms/resources/public/

    Anonymous feed for the public landing page: active resources with
    `target_audience=["all"]` only. File bytes stay behind the
    authenticated download proxy; only metadata listed here as public is
    reachable anonymously.
    """

    serializer_class = CmsResourceSerializer
    permission_classes = [AllowAny]
    authentication_classes = []

    def get_queryset(self):
        return _public_resources(
            _cms_read(
                RESOURCES,
                lambda: StrapiClient().list_resources(),
                lambda: _strapi_patient_client().list_resources(),
            )
        )

    def list(self, request, *args, **kwargs):
        try:
            return super().list(request, *args, **kwargs)
        except StrapiError:
            return _cms_unavailable_response()


class CmsResourceDetail(generics.RetrieveAPIView):
    serializer_class = CmsResourceSerializer
    permission_classes = [IsAuthenticated]
    lookup_url_kwarg = "document_id"

    def get_object(self):
        document_id = self.kwargs[self.lookup_url_kwarg]
        resource = _cms_read(
            resource_key(document_id),
            lambda: StrapiClient().get_resource(document_id),
            lambda: _strapi_patient_client().get_resource(document_id),
        )
        visible = _visible_resources([resource], self.request.user)
        if not visible:
            raise NotFound("Resource not found.")
        return visible[0]

    def retrieve(self, request, *args, **kwargs):
        try:
            return super().retrieve(request, *args, **kwargs)
        except StrapiNotFoundError:
            raise NotFound("Resource not found.")
        except StrapiError:
            return _cms_unavailable_response()


MEDIA_CHUNK_SIZE = 64 * 1024


def _stream_and_close(upstream_response):
    """Yield media chunks, always closing the upstream connection."""
    try:
        for chunk in upstream_response.iter_content(chunk_size=MEDIA_CHUNK_SIZE):
            if chunk:
                yield chunk
    finally:
        upstream_response.close()


class CmsResourceFileDownload(APIView):
    """
    GET /api/v1/cms/resources/<document_id>/file/

    SEC-007: authorized streaming proxy for Strapi-hosted Resource files.

    Authorization is identical to metadata visibility (_visible_resources),
    so any user who cannot see the Resource can never reach its bytes —
    the Strapi upload URL is never exposed and cannot be bypassed.

    Only uploads hosted by the trusted Strapi origin are fetched
    server-side (path re-validated inside get_media_stream; redirects
    disabled). Authored external URLs are never proxied: clients receive
    them directly in the Resource metadata payload.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, document_id):
        client = StrapiClient()
        try:
            resource = client.get_resource(document_id)
            visible = _visible_resources([resource], request.user)
        except StrapiNotFoundError:
            raise NotFound("Resource not found.")
        except StrapiError:
            return _cms_unavailable_response()

        if not visible:
            raise NotFound("Resource not found.")
        resource = visible[0]

        if (
            resource.get("file_source") != "proxy"
            or not resource.get("strapi_file_path")
        ):
            # External links / metadata-only resources have no proxied bytes.
            raise NotFound("Resource file not available.")

        try:
            upstream = client.get_media_stream(resource["strapi_file_path"])
        except StrapiNotFoundError:
            raise NotFound("Resource file not available.")
        except StrapiError:
            return _cms_unavailable_response()

        # Attachment filename derived from the validated path only.
        raw_name = unquote(resource["strapi_file_path"].rsplit("/", 1)[-1])
        safe_name = "".join(c for c in raw_name if c not in '"\\\r\n') or "download"
        upstream_type = (upstream.headers.get("Content-Type") or "").split(";")[0].strip()
        content_type = (
            upstream_type if upstream_type and "\r" not in upstream_type and "\n" not in upstream_type
            else "application/octet-stream"
        )

        response = StreamingHttpResponse(
            _stream_and_close(upstream), content_type=content_type
        )
        response["Content-Disposition"] = f'attachment; filename="{safe_name}"'
        return response


class CmsAnnouncementImageDownload(APIView):
    """
    GET /api/v1/cms/announcements/<document_id>/image/

    SEC-007: authorized proxy for an announcement cover image. Visibility is
    the same `_visible_announcements` check as the metadata, so a user who
    cannot see the announcement cannot reach its image bytes.
    """

    permission_classes = [IsAuthenticated]

    def get_visible(self, items):
        return _visible_announcements(items, self.request.user)

    def get(self, request, document_id):
        client = StrapiClient()
        try:
            announcement = client.get_announcement(document_id)
            visible = self.get_visible([announcement])
        except StrapiNotFoundError:
            raise NotFound("Announcement not found.")
        except StrapiError:
            return _cms_unavailable_response()

        if not visible:
            raise NotFound("Announcement not found.")
        announcement = visible[0]

        if (
            announcement.get("cover_image_source") != "proxy"
            or not announcement.get("cover_image_path")
        ):
            raise NotFound("Announcement image not available.")

        try:
            upstream = client.get_media_stream(announcement["cover_image_path"])
        except StrapiNotFoundError:
            raise NotFound("Announcement image not available.")
        except StrapiError:
            return _cms_unavailable_response()

        upstream_type = (upstream.headers.get("Content-Type") or "").split(";")[0].strip()
        # Only raster images render inline. Anything else is forced to a
        # download so an uploaded SVG can never execute in the API origin.
        inline_types = {
            "image/jpeg",
            "image/png",
            "image/webp",
            "image/gif",
            "image/avif",
        }
        if upstream_type in inline_types:
            content_type = upstream_type
            disposition = "inline"
        else:
            content_type = "application/octet-stream"
            disposition = 'attachment; filename="cover-image"'

        response = StreamingHttpResponse(
            _stream_and_close(upstream), content_type=content_type
        )
        response["Content-Disposition"] = disposition
        return response


class PublicCmsAnnouncementImageDownload(CmsAnnouncementImageDownload):
    """Anonymous cover image for a public (`target_roles=["all"]`) announcement."""

    permission_classes = [AllowAny]
    authentication_classes = []

    def get_visible(self, items):
        return _public_announcements(items)


def _cms_unavailable_response():
    return Response(
        {"detail": "Content service is temporarily unavailable."},
        status=status.HTTP_502_BAD_GATEWAY,
    )


def _strapi_patient_client():
    """
    A Strapi client that waits out a cold start instead of failing on it.

    Ordinary reads use the client's 5-second default and fall back to the
    remembered copy. Two things have nothing to fall back on and so need the
    longer budget: a *write* (TC-ADM-12 to TC-ADM-15), and a read made when
    nothing has ever been remembered - a brand-new deployment, or the moment
    after a write forgot a copy. Without the second use the very first reader
    after a cold cache met an outage for content the school does have.
    """
    return StrapiClient(timeout=settings.STRAPI_WRITE_TIMEOUT_SECONDS)


def _cms_read(key, fetch, patient_fetch):
    """
    Read through the remembered copy, then once more patiently.

    `fetch` is the ordinary read: it answers from the copy inside the check
    interval, and falls back to the copy when Strapi is unreachable. That
    fallback re-raises when *no* copy has ever been taken, and there is nothing
    to show; `patient_fetch` is the same call on a cold-start budget, which is
    what makes the copy exist in the first place.
    """
    try:
        return read_through(key, fetch)
    except StrapiUnavailableError:
        return read_through(key, patient_fetch)


def _cms_admin_error_response(exc):
    if isinstance(exc, StrapiNotFoundError):
        return Response(
            {"detail": "Content not found."}, status=status.HTTP_404_NOT_FOUND
        )
    logger.warning("Strapi admin request failed: %s", exc)
    return Response(
        {
            "detail": (
                "The content service did not answer. It may still be waking "
                "up; try the action again in about a minute."
            )
        },
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
    )


class CmsAnnouncementAdminList(APIView):
    """POST /api/v1/cms/announcements/manage/ — admin-only announcement create."""

    permission_classes = [IsAdminUser]

    def post(self, request):
        serializer = CmsAnnouncementWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        if not data.get("target_roles"):
            data["target_roles"] = ["all"]
        if data.get("expires_at") is not None:
            data["expires_at"] = data["expires_at"].isoformat()
        try:
            item = _strapi_patient_client().create_announcement(data)
        except StrapiError as exc:
            return _cms_admin_error_response(exc)
        forget(ANNOUNCEMENTS, announcement_key(item["document_id"]))
        return Response(item, status=status.HTTP_201_CREATED)


class CmsAnnouncementAdminDetail(APIView):
    """PATCH/DELETE /api/v1/cms/announcements/manage/<document_id>/."""

    permission_classes = [IsAdminUser]

    def patch(self, request, document_id):
        serializer = CmsAnnouncementWriteSerializer(
            data=request.data, partial=True
        )
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        if "target_roles" in data and not data["target_roles"]:
            data["target_roles"] = ["all"]
        if data.get("expires_at") is not None:
            data["expires_at"] = data["expires_at"].isoformat()
        try:
            item = _strapi_patient_client().update_announcement(document_id, data)
        except StrapiError as exc:
            return _cms_admin_error_response(exc)
        forget(ANNOUNCEMENTS, announcement_key(document_id))
        return Response(item)

    def delete(self, request, document_id):
        try:
            _strapi_patient_client().delete_announcement(document_id)
        except StrapiError as exc:
            return _cms_admin_error_response(exc)
        forget(ANNOUNCEMENTS, announcement_key(document_id))
        return Response(status=status.HTTP_204_NO_CONTENT)


class CmsResourceAdminList(APIView):
    """POST /api/v1/cms/resources/manage/ — admin-only resource create."""

    permission_classes = [IsAdminUser]

    def post(self, request):
        serializer = CmsResourceWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        if not data.get("target_audience"):
            data["target_audience"] = ["all"]
        try:
            item = _strapi_patient_client().create_resource(data)
        except StrapiError as exc:
            return _cms_admin_error_response(exc)
        forget(RESOURCES, resource_key(item["document_id"]))
        return Response(item, status=status.HTTP_201_CREATED)


class CmsResourceAdminDetail(APIView):
    """PATCH/DELETE /api/v1/cms/resources/manage/<document_id>/."""

    permission_classes = [IsAdminUser]

    def patch(self, request, document_id):
        serializer = CmsResourceWriteSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        if "target_audience" in data and not data["target_audience"]:
            data["target_audience"] = ["all"]
        try:
            item = _strapi_patient_client().update_resource(document_id, data)
        except StrapiError as exc:
            return _cms_admin_error_response(exc)
        forget(RESOURCES, resource_key(document_id))
        return Response(item)

    def delete(self, request, document_id):
        try:
            _strapi_patient_client().delete_resource(document_id)
        except StrapiError as exc:
            return _cms_admin_error_response(exc)
        forget(RESOURCES, resource_key(document_id))
        return Response(status=status.HTTP_204_NO_CONTENT)


__all__ = [
    "StrapiAnnouncementWebhookView",
    "CmsAnnouncementList",
    "CmsAnnouncementDetail",
    "CmsAnnouncementImageDownload",
    "CmsResourceList",
    "CmsResourceDetail",
    "CmsResourceFileDownload",
    "StrapiError",
]


class SystemSettingList(generics.ListAPIView):
    """
    Every system-wide setting, with its current value (FR-034, TC-ADM-11).

    Admin-only. Non-admin callers are not shown the settings at all rather
    than shown them without the values, because the keys themselves are a
    map of what the system can be made to do.
    """

    serializer_class = SystemSettingSerializer
    permission_classes = [IsAdminUser]

    def get_queryset(self):
        # The rows are seeded by the data migration, so a fresh deployment
        # presents them without this endpoint having to write anything - a
        # GET that inserts rows is a side effect waiting to surprise someone.
        return SystemSetting.objects.all()


class SystemSettingDetail(generics.RetrieveUpdateAPIView):
    """
    Read or update one system setting by key.

    Admin-only for both. `put` is deliberately allowed alongside `patch`:
    the only writable field is `value`, so a full replace and a partial one are
    the same operation, and refusing `put` would be refusing nothing.

    `updated_by` is taken from the request, never from the payload, so the
    audit trail records who actually saved.
    """

    serializer_class = SystemSettingSerializer
    permission_classes = [IsAdminUser]
    queryset = SystemSetting.objects.all()
    lookup_field = "key"

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)
