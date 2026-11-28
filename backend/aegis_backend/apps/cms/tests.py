"""
Phase 7 test suite for AEGIS CMS integration (Strapi).

Covers: webhook authentication/secret verification, event filtering,
canonical data validation/normalization, recipient resolution against
AEGIS Django users/roles, ANNOUNCEMENT_PUBLISHED dispatch through the
existing notification system, webhook idempotency, failure handling,
and the authenticated CMS read-through proxy endpoints.
"""

from datetime import date, timedelta
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from apps.accounts.models import (
    FacultyProfile,
    ParentProfile,
    ParentStudentLink,
    StudentProfile,
)
from apps.academics.models import AcademicYear, GradeLevel, Section
from apps.cms import content_cache, keepalive
from apps.cms.keepalive import refresh_cms_content, start_keepalive
from apps.cms.models import CmsContentSnapshot, CmsWebhookEvent
from apps.cms.services.recipients import resolve_announcement_recipients
from apps.cms.services.strapi_client import (
    StrapiClient,
    StrapiNotFoundError,
    StrapiUnavailableError,
    normalize_announcement,
    normalize_resource,
)
from apps.notifications.models import Notification

User = get_user_model()

WEBHOOK_URL = "/webhooks/strapi/announcements/"
SECRET = "phase7-test-webhook-secret"


def canonical_announcement(**overrides):
    """A valid normalized announcement as StrapiClient would return it."""
    data = {
        "document_id": "doc-abc123",
        "title": "Sports Fest",
        "content": "The annual sports fest is on Friday.",
        "announcement_type": "event",
        "priority": "normal",
        "target_roles": ["all"],
        "target_sections": [],
        "published_at": timezone.now(),
        "expires_at": None,
    }
    data.update(overrides)
    return data


def publish_payload(document_id="doc-abc123", published_at=None):
    """A Strapi entry.publish webhook payload."""
    return {
        "event": "entry.publish",
        "createdAt": (published_at or "2026-08-22T01:00:00.000Z"),
        "model": "announcement",
        "entry": {
            "id": 1,
            "documentId": document_id,
            "title": "Sports Fest",
            "publishedAt": (published_at or "2026-08-22T01:00:00.000Z"),
        },
    }


class CmsTestBase(TestCase):
    """Shared users/academic structure mirroring the other phase suites."""

    def tearDown(self):
        # The last-known-good content cache is process-wide, so a test that
        # populates it would otherwise decide the result of the next test's
        # "Strapi is down" case. Cleared here rather than in setUp so a
        # subclass that shadows setUp cannot skip it.
        cache.clear()

    @classmethod
    def setUpTestData(cls):
        cls.admin_user = User.objects.create_user(
            email="admin_cms@test.com", password="pass12345",
            first_name="Admin", last_name="User", role="admin",
        )
        cls.faculty_user = User.objects.create_user(
            email="faculty_cms@test.com", password="pass12345",
            first_name="Fac", last_name="ulty", role="faculty",
        )
        cls.guidance_user = User.objects.create_user(
            email="guidance_cms@test.com", password="pass12345",
            first_name="Guid", last_name="ance", role="guidance",
        )
        cls.student_user = User.objects.create_user(
            email="student_cms@test.com", password="pass12345",
            first_name="Stu", last_name="dent", role="student",
        )
        cls.student2_user = User.objects.create_user(
            email="student2_cms@test.com", password="pass12345",
            first_name="Stu2", last_name="dent2", role="student",
        )
        cls.parent_user = User.objects.create_user(
            email="parent_cms@test.com", password="pass12345",
            first_name="Par", last_name="ent", role="parent",
        )
        # Inactive user must never receive anything.
        cls.inactive_student = User.objects.create_user(
            email="inactive_cms@test.com", password="pass12345",
            first_name="In", last_name="active", role="student",
        )
        cls.inactive_student.is_active = False
        cls.inactive_student.save(update_fields=["is_active"])

        cls.faculty_profile = FacultyProfile.objects.create(
            user=cls.faculty_user, employee_id="EMP-CMS-001", department="Math",
        )

        cls.academic_year = AcademicYear.objects.create(
            name="2026-2027", start_date=date(2026, 6, 1),
            end_date=date(2027, 3, 31), is_current=True,
        )
        cls.grade_level = GradeLevel.objects.create(name="Grade 7", level_number=7)
        cls.section_a = Section.objects.create(
            name="Einstein", grade_level=cls.grade_level,
            academic_year=cls.academic_year, adviser=cls.faculty_profile,
        )
        cls.section_b = Section.objects.create(
            name="Newton", grade_level=cls.grade_level,
            academic_year=cls.academic_year,
        )

        cls.student_profile = StudentProfile.objects.create(
            user=cls.student_user, student_id="STU-CMS-001",
            section=cls.section_a, grade_level=cls.grade_level,
            enrollment_date=date(2026, 6, 1),
        )
        cls.student2_profile = StudentProfile.objects.create(
            user=cls.student2_user, student_id="STU-CMS-002",
            section=cls.section_b, grade_level=cls.grade_level,
            enrollment_date=date(2026, 6, 1),
        )

        cls.parent_profile = ParentProfile.objects.create(
            user=cls.parent_user, relationship_to_student="mother",
        )
        ParentStudentLink.objects.create(
            parent=cls.parent_profile, student=cls.student_profile, is_primary=True,
        )


# ---------------------------------------------------------------------------
# Model tests
# ---------------------------------------------------------------------------


class CmsWebhookEventModelTest(CmsTestBase):
    def test_defaults_and_str(self):
        event = CmsWebhookEvent.objects.create(event_id="announcement:x:1")
        self.assertEqual(event.source, "strapi")
        self.assertEqual(event.status, CmsWebhookEvent.Status.PENDING)
        self.assertEqual(event.detail, {})
        self.assertIn("pending", str(event))

    def test_event_id_unique(self):
        CmsWebhookEvent.objects.create(event_id="announcement:dup:1")
        with self.assertRaises(Exception):
            CmsWebhookEvent.objects.create(event_id="announcement:dup:1")


# ---------------------------------------------------------------------------
# Webhook authentication / secret verification
# ---------------------------------------------------------------------------


@override_settings(STRAPI_WEBHOOK_SECRET=SECRET)
class WebhookAuthenticationTest(CmsTestBase):
    def setUp(self):
        self.client = APIClient()

    def test_missing_secret_header_rejected(self):
        response = self.client.post(WEBHOOK_URL, publish_payload(), format="json")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(Notification.objects.count(), 0)

    def test_wrong_secret_header_rejected(self):
        response = self.client.post(
            WEBHOOK_URL, publish_payload(), format="json", HTTP_X_AEGIS_WEBHOOK_SECRET="nope"
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(Notification.objects.count(), 0)

    def test_unconfigured_webhook_secret_returns_503(self):
        with override_settings(STRAPI_WEBHOOK_SECRET=""):
            response = self.client.post(
                WEBHOOK_URL, publish_payload(), format="json",
                HTTP_X_AEGIS_WEBHOOK_SECRET=SECRET,
            )
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)

    def test_malformed_json_rejected(self):
        response = self.client.post(
            WEBHOOK_URL, data="{not json", content_type="application/json",
            HTTP_X_AEGIS_WEBHOOK_SECRET=SECRET,
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_non_dict_payload_rejected(self):
        response = self.client.post(
            WEBHOOK_URL, [1, 2, 3], format="json", HTTP_X_AEGIS_WEBHOOK_SECRET=SECRET
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_endpoint_requires_no_aegis_authentication(self):
        """Machine-to-machine: no JWT needed; secret header is the credential."""
        response = self.client.post(
            WEBHOOK_URL, publish_payload(), format="json",
            HTTP_X_AEGIS_WEBHOOK_SECRET=SECRET,
        )
        self.assertNotEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


# ---------------------------------------------------------------------------
# Event filtering (ignore non-announcement / non-publish events)
# ---------------------------------------------------------------------------


@override_settings(STRAPI_WEBHOOK_SECRET=SECRET)
class WebhookIgnoreTest(CmsTestBase):
    def setUp(self):
        self.client = APIClient()

    @mock.patch("apps.cms.services.webhook.StrapiClient")
    def _post(self, payload, mock_client_cls):
        return self.client.post(
            WEBHOOK_URL, payload, format="json", HTTP_X_AEGIS_WEBHOOK_SECRET=SECRET
        )

    def test_entry_create_ignored(self):
        payload = publish_payload()
        payload["event"] = "entry.create"
        response = self._post(payload)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "ignored")

    def test_other_content_type_publish_ignored(self):
        payload = publish_payload()
        payload["model"] = "resource"
        response = self._post(payload)
        self.assertEqual(response.data["status"], "ignored")

    def test_ignored_events_do_not_notify_or_log_processing(self):
        payload = publish_payload()
        payload["event"] = "entry.unpublish"
        self._post(payload)
        self.assertEqual(Notification.objects.count(), 0)
        self.assertEqual(CmsWebhookEvent.objects.count(), 0)


# ---------------------------------------------------------------------------
# Full publication flow -> ANNOUNCEMENT_PUBLISHED notifications
# ---------------------------------------------------------------------------


@override_settings(STRAPI_WEBHOOK_SECRET=SECRET)
class AnnouncementPublishFlowTest(CmsTestBase):
    def setUp(self):
        self.client = APIClient()

    def _post_publish(self, payload=None, canonical=None):
        with mock.patch("apps.cms.services.webhook.StrapiClient") as mock_client:
            mock_client.return_value.get_announcement.return_value = (
                canonical or canonical_announcement()
            )
            return self.client.post(
                WEBHOOK_URL, payload or publish_payload(), format="json",
                HTTP_X_AEGIS_WEBHOOK_SECRET=SECRET,
            )

    def test_publish_notifies_all_active_users(self):
        response = self._post_publish()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "processed")

        notified_ids = set(
            Notification.objects.values_list("recipient_id", flat=True)
        )
        expected = {
            self.admin_user.id, self.faculty_user.id, self.guidance_user.id,
            self.student_user.id, self.student2_user.id, self.parent_user.id,
        }
        self.assertEqual(notified_ids, expected)
        for n in Notification.objects.all():
            self.assertEqual(n.notification_type, "ANNOUNCEMENT_PUBLISHED")
            self.assertEqual(n.title, "Announcement: Sports Fest")

    def test_publish_to_specific_roles(self):
        canonical = canonical_announcement(target_roles=["student", "parent"])
        self._post_publish(canonical=canonical)
        notified_roles = set(
            Notification.objects.values_list("recipient__role", flat=True)
        )
        self.assertEqual(notified_roles, {"student", "parent"})

    def test_publish_to_specific_section_scopes_students_and_parents(self):
        canonical = canonical_announcement(target_sections=["Einstein"])
        self._post_publish(canonical=canonical)
        recipients = set(Notification.objects.values_list("recipient_id", flat=True))
        # Staff see everything; students/parents limited to Einstein members.
        expected = {
            self.admin_user.id,
            self.faculty_user.id,
            self.guidance_user.id,
            self.student_user.id,   # Einstein student
            self.parent_user.id,    # parent of Einstein student
        }
        self.assertEqual(recipients, expected)
        self.assertNotIn(self.student2_user.id, recipients)  # Newton student

    def test_inactive_users_never_notified(self):
        self._post_publish()
        self.assertFalse(
            Notification.objects.filter(recipient=self.inactive_student).exists()
        )

    def test_link_and_dedup_key_set_on_notifications(self):
        self._post_publish()
        notification = Notification.objects.first()
        self.assertEqual(notification.link, "/announcements/doc-abc123")
        self.assertTrue(notification.deduplication_key.startswith("announcement:doc-abc123:"))

    def test_webhook_event_logged_as_processed_with_recipient_count(self):
        self._post_publish()
        event = CmsWebhookEvent.objects.get()
        self.assertEqual(event.status, CmsWebhookEvent.Status.PROCESSED)
        self.assertEqual(event.detail["recipient_count"], 6)
        self.assertEqual(event.source, "strapi")
        self.assertEqual(event.event_type, "entry.publish:announcement")

    def test_canonical_data_fetched_from_strapi_api(self):
        """Django must fetch the announcement from the REST API, not trust the payload."""
        payload = publish_payload(document_id="doc-canonical")
        payload["entry"]["title"] = "TAMPERED TITLE"
        canonical = canonical_announcement(document_id="doc-canonical", title="Real Title")
        with mock.patch("apps.cms.services.webhook.StrapiClient") as mock_client:
            mock_client.return_value.get_announcement.return_value = canonical
            self.client.post(
                WEBHOOK_URL, payload, format="json", HTTP_X_AEGIS_WEBHOOK_SECRET=SECRET
            )
        mock_client.return_value.get_announcement.assert_called_once_with("doc-canonical")
        self.assertEqual(
            Notification.objects.values_list("title", flat=True).distinct().first(),
            "Announcement: Real Title",
        )


# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------


@override_settings(STRAPI_WEBHOOK_SECRET=SECRET)
class WebhookIdempotencyTest(CmsTestBase):
    def setUp(self):
        self.client = APIClient()

    def _deliver(self):
        with mock.patch("apps.cms.services.webhook.StrapiClient") as mock_client:
            mock_client.return_value.get_announcement.return_value = (
                canonical_announcement()
            )
            return self.client.post(
                WEBHOOK_URL, publish_payload(), format="json",
                HTTP_X_AEGIS_WEBHOOK_SECRET=SECRET,
            )

    def test_duplicate_delivery_does_not_duplicate_notifications(self):
        first = self._deliver()
        second = self._deliver()

        self.assertEqual(first.data["status"], "processed")
        self.assertEqual(second.status_code, status.HTTP_200_OK)
        self.assertEqual(second.data["status"], "duplicate")
        self.assertEqual(Notification.objects.count(), 6)

    def test_duplicate_delivery_marks_no_second_event_row(self):
        self._deliver()
        self._deliver()
        self.assertEqual(CmsWebhookEvent.objects.count(), 1)
        self.assertEqual(
            CmsWebhookEvent.objects.get().status, CmsWebhookEvent.Status.PROCESSED
        )

    def test_notification_dedup_backstop_blocks_second_publication_cycle(self):
        """Republishing the same document (new publishedAt) is deduped only if key exists."""
        self._deliver()
        republish_payload = publish_payload(published_at="2026-08-23T09:00:00.000Z")
        with mock.patch("apps.cms.services.webhook.StrapiClient") as mock_client:
            mock_client.return_value.get_announcement.return_value = (
                canonical_announcement(
                    published_at=timezone.now() + timedelta(days=1)
                )
            )
            response = self.client.post(
                WEBHOOK_URL, republish_payload, format="json",
                HTTP_X_AEGIS_WEBHOOK_SECRET=SECRET,
            )
        # Different publication cycle -> processed again; dedup key differs so
        # this documents the intended per-cycle semantics.
        self.assertEqual(response.data["status"], "processed")
        cycle_keys = set(
            Notification.objects.values_list("deduplication_key", flat=True)
        )
        self.assertEqual(len(cycle_keys), 2)


# ---------------------------------------------------------------------------
# Failure handling
# ---------------------------------------------------------------------------


@override_settings(STRAPI_WEBHOOK_SECRET=SECRET)
class WebhookFailureHandlingTest(CmsTestBase):
    def setUp(self):
        self.client = APIClient()

    def test_strapi_unavailable_returns_502_and_marks_failed(self):
        from apps.cms.services.strapi_client import StrapiUnavailableError

        with mock.patch("apps.cms.services.webhook.StrapiClient") as mock_client:
            mock_client.return_value.get_announcement.side_effect = StrapiUnavailableError(
                "down"
            )
            response = self.client.post(
                WEBHOOK_URL, publish_payload(), format="json",
                HTTP_X_AEGIS_WEBHOOK_SECRET=SECRET,
            )
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertEqual(CmsWebhookEvent.objects.get().status, CmsWebhookEvent.Status.FAILED)
        self.assertEqual(Notification.objects.count(), 0)

    def test_missing_announcement_is_rejected_without_notifications(self):
        from apps.cms.services.strapi_client import StrapiNotFoundError

        with mock.patch("apps.cms.services.webhook.StrapiClient") as mock_client:
            mock_client.return_value.get_announcement.side_effect = StrapiNotFoundError("404")
            response = self.client.post(
                WEBHOOK_URL, publish_payload(), format="json",
                HTTP_X_AEGIS_WEBHOOK_SECRET=SECRET,
            )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "rejected")
        self.assertEqual(CmsWebhookEvent.objects.get().status, CmsWebhookEvent.Status.REJECTED)
        self.assertEqual(Notification.objects.count(), 0)

    def test_invalid_canonical_data_is_rejected(self):
        """Invalid raw Strapi data must be caught by Django-side validation."""
        from apps.cms.services.strapi_client import StrapiClient

        raw_invalid = {
            "data": {"id": 1, "documentId": "doc-abc123", "title": "", "content": "C"}
        }
        # Patch only the transport layer so the real get_announcement()
        # (including normalization/validation) executes.
        with mock.patch.object(StrapiClient, "_get", return_value=raw_invalid):
            response = self.client.post(
                WEBHOOK_URL, publish_payload(), format="json",
                HTTP_X_AEGIS_WEBHOOK_SECRET=SECRET,
            )
        self.assertEqual(response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY)
        self.assertEqual(CmsWebhookEvent.objects.get().status, CmsWebhookEvent.Status.REJECTED)
        self.assertEqual(Notification.objects.count(), 0)

    def test_failed_delivery_can_be_retried_after_fix(self):
        """A pending/failed event row allows reprocessing on retry."""
        from apps.cms.services.strapi_client import StrapiUnavailableError

        with mock.patch("apps.cms.services.webhook.StrapiClient") as mock_client:
            mock_client.return_value.get_announcement.side_effect = StrapiUnavailableError(
                "down"
            )
            self.client.post(
                WEBHOOK_URL, publish_payload(), format="json",
                HTTP_X_AEGIS_WEBHOOK_SECRET=SECRET,
            )
        # Strapi retries once Strapi is healthy again.
        with mock.patch("apps.cms.services.webhook.StrapiClient") as mock_client:
            mock_client.return_value.get_announcement.return_value = (
                canonical_announcement()
            )
            response = self.client.post(
                WEBHOOK_URL, publish_payload(), format="json",
                HTTP_X_AEGIS_WEBHOOK_SECRET=SECRET,
            )
        self.assertEqual(response.data["status"], "processed")
        self.assertEqual(Notification.objects.count(), 6)


# ---------------------------------------------------------------------------
# Recipient resolution unit tests
# ---------------------------------------------------------------------------


class RecipientResolutionTest(CmsTestBase):
    def test_all_targets_all_active_users(self):
        qs = resolve_announcement_recipients(["all"], [])
        self.assertEqual(qs.count(), 6)  # everyone except the inactive user

    def test_role_filtering(self):
        qs = resolve_announcement_recipients(["student"], [])
        self.assertTrue(all(u.role == "student" for u in qs))
        self.assertEqual(qs.count(), 2)

    def test_unknown_roles_dropped_means_everyone_via_normalizer(self):
        from apps.cms.services.strapi_client import _normalize_roles

        self.assertEqual(_normalize_roles(["wizard", "", None]), ["all"])

    def test_section_filter_includes_staff_excludes_other_sections(self):
        qs = resolve_announcement_recipients(["all"], ["Einstein"])
        ids = set(u.id for u in qs)
        self.assertIn(self.student_user.id, ids)
        self.assertIn(self.parent_user.id, ids)
        self.assertIn(self.admin_user.id, ids)
        self.assertIn(self.faculty_user.id, ids)
        self.assertIn(self.guidance_user.id, ids)
        self.assertNotIn(self.student2_user.id, ids)


class StrapiMediaPopulationTest(TestCase):
    """
    Strapi only returns a media field when the request asks for it.

    Without `populate[cover_image]` the announcement payload carries no
    picture at all, and the landing page shows an announcement with no
    cover - which is what happened for every announcement the school
    published.
    """

    def _client(self):
        return StrapiClient(base_url="http://localhost:1337", api_token="t")

    def test_announcements_are_listed_with_the_cover_populated(self):
        payload = {
            "data": [
                {
                    "documentId": "doc1",
                    "title": "Welcome",
                    "content": "Body",
                    "announcement_type": "news",
                    "priority": "normal",
                    "target_roles": ["all"],
                    "target_sections": [],
                    "publishedAt": "2026-08-22T01:00:00.000Z",
                    "cover_image": {
                        "url": "https://cdn.example.com/cover.png",
                    },
                }
            ]
        }
        with mock.patch(
            "apps.cms.services.strapi_client.requests.request"
        ) as fake_get:
            fake_get.return_value = mock.Mock(
                status_code=200, json=lambda: payload
            )
            results = self._client().list_announcements()

        params = fake_get.call_args.kwargs["params"]
        self.assertEqual(params["populate"], "*")
        # A picture on a foreign host is an authored external link and is
        # passed through unchanged.
        self.assertEqual(results[0]["cover_image"], "https://cdn.example.com/cover.png")
        self.assertEqual(results[0]["cover_image_source"], "external")

    def test_resources_are_listed_with_the_file_populated(self):
        payload = {
            "data": [
                {
                    "documentId": "r1",
                    "title": "Handbook",
                    "resource_type": "document",
                    "file": {"url": "https://cdn.example.com/handbook.pdf"},
                    "target_audience": ["all"],
                    "is_active": True,
                }
            ]
        }
        with mock.patch(
            "apps.cms.services.strapi_client.requests.request"
        ) as fake_get:
            fake_get.return_value = mock.Mock(
                status_code=200, json=lambda: payload
            )
            results = self._client().list_resources()

        params = fake_get.call_args.kwargs["params"]
        self.assertEqual(params["populate"], "file")
        self.assertEqual(
            results[0]["file_or_url"], "https://cdn.example.com/handbook.pdf"
        )


class AnnouncementImageProxyTest(CmsTestBase):
    """
    SEC-007 for announcement cover images.

    The bytes are reachable only through Django, and only by a caller who may
    see the announcement itself. A direct Strapi media URL is never handed out.
    """

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.student_user)

    def test_anonymous_cannot_fetch_the_image(self):
        anon = APIClient()
        response = anon.get("/api/v1/cms/announcements/doc-abc123/image/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_image_is_hidden_from_a_non_target_role(self):
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.get_announcement.return_value = (
                canonical_announcement(target_roles=["parent"])
            )
            response = self.client.get(
                "/api/v1/cms/announcements/doc-abc123/image/"
            )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_announcement_without_an_image_answers_not_found(self):
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.get_announcement.return_value = (
                canonical_announcement()
            )
            response = self.client.get(
                "/api/v1/cms/announcements/doc-abc123/image/"
            )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


# ---------------------------------------------------------------------------
# Normalization unit tests
# ---------------------------------------------------------------------------


class NormalizationTest(TestCase):
    def test_valid_announcement_normalized(self):
        result = normalize_announcement(
            {
                "documentId": "doc1",
                "title": "Hello",
                "content": "Body",
                "announcement_type": "NEWS",
                "priority": "HIGH",
                "target_roles": ["Student", "PARENT"],
                "target_sections": ["Einstein"],
                "publishedAt": "2026-08-22T01:00:00.000Z",
                "expiresAt": "2026-08-30T01:00:00.000Z",
            }
        )
        self.assertEqual(result["announcement_type"], "news")
        self.assertEqual(result["priority"], "high")
        self.assertEqual(result["target_roles"], ["student", "parent"])
        self.assertEqual(result["target_sections"], ["Einstein"])
        self.assertIsNotNone(result["published_at"])
        self.assertIsNotNone(result["expires_at"])

    def test_default_targeting_when_unset(self):
        result = normalize_announcement(
            {"documentId": "doc2", "title": "T", "content": "C", "announcement_type": "news"}
        )
        self.assertEqual(result["target_roles"], ["all"])
        self.assertEqual(result["target_sections"], [])
        self.assertEqual(result["priority"], "normal")
        self.assertIsNone(result["published_at"])
        self.assertIsNone(result["cover_image"])

    def test_uploaded_cover_image_becomes_authorized_proxy_path(self):
        result = normalize_announcement(
            {
                "documentId": "doc-img",
                "title": "T",
                "content": "C",
                "announcement_type": "news",
                "cover_image": {"url": "/uploads/cover.jpg"},
            }
        )
        self.assertEqual(
            result["cover_image"], "/api/v1/cms/announcements/doc-img/image/"
        )
        self.assertEqual(result["cover_image_source"], "proxy")
        self.assertEqual(result["cover_image_path"], "/uploads/cover.jpg")

    def test_external_cover_image_passes_through(self):
        result = normalize_announcement(
            {
                "documentId": "doc-cdn",
                "title": "T",
                "content": "C",
                "announcement_type": "news",
                "cover_image": {"url": "https://cdn.example.com/cover.jpg"},
            }
        )
        self.assertEqual(result["cover_image"], "https://cdn.example.com/cover.jpg")
        self.assertEqual(result["cover_image_source"], "external")
        self.assertIsNone(result["cover_image_path"])

    def test_missing_required_enum_rejected(self):
        with self.assertRaises(ValueError):
            normalize_announcement({"documentId": "doc3", "title": "T", "content": "C"})

    def test_invalid_announcement_type_rejected(self):
        with self.assertRaises(ValueError):
            normalize_announcement(
                {"documentId": "d", "title": "T", "content": "C", "announcement_type": "spam"}
            )

    def test_missing_title_or_content_rejected(self):
        with self.assertRaises(ValueError):
            normalize_announcement({"documentId": "d", "title": " ", "content": "C"})
        with self.assertRaises(ValueError):
            normalize_announcement({"documentId": "d", "title": "T", "content": ""})

    def test_resource_normalized_with_url(self):
        result = normalize_resource(
            {
                "documentId": "r1",
                "title": "Handbook",
                "description": "PDF handbook",
                "resource_type": "document",
                "url": "/uploads/handbook.pdf",
                "target_audience": ["student"],
                "is_active": True,
            }
        )
        self.assertEqual(result["file_or_url"], "/uploads/handbook.pdf")
        self.assertEqual(result["target_audience"], ["student"])

    def test_resource_media_file_becomes_authorized_proxy_path(self):
        """SEC-007: uploaded media is exposed only via the Django proxy
        path — never as a direct, unrestricted Strapi URL."""
        result = normalize_resource(
            {
                "documentId": "r2",
                "title": "Video",
                "resource_type": "video",
                "file": {"url": "/uploads/video.mp4"},
            },
            base_url="http://localhost:1337",
        )
        self.assertEqual(result["file_or_url"], "/api/v1/cms/resources/r2/file/")
        self.assertEqual(result["file_source"], "proxy")
        self.assertEqual(result["strapi_file_path"], "/uploads/video.mp4")
        self.assertEqual(result["target_audience"], ["all"])
        self.assertNotIn("localhost:1337", result["file_or_url"])

    def test_resource_media_absolute_same_host_url_proxied(self):
        result = normalize_resource(
            {
                "documentId": "r2b",
                "title": "Deck",
                "resource_type": "document",
                "file": {"url": "http://localhost:1337/uploads/deck.pdf"},
            },
            base_url="http://localhost:1337",
        )
        self.assertEqual(result["file_source"], "proxy")
        self.assertEqual(result["strapi_file_path"], "/uploads/deck.pdf")

    def test_resource_media_foreign_host_treated_as_external(self):
        result = normalize_resource(
            {
                "documentId": "r2c",
                "title": "CDN file",
                "resource_type": "document",
                "file": {"url": "https://cdn.example.com/files/deck.pdf"},
            },
            base_url="http://localhost:1337",
        )
        self.assertEqual(result["file_source"], "external")
        self.assertIsNone(result["strapi_file_path"])
        self.assertEqual(
            result["file_or_url"], "https://cdn.example.com/files/deck.pdf"
        )

    def test_resource_media_traversal_path_rejected(self):
        with self.assertRaises(ValueError):
            normalize_resource(
                {
                    "documentId": "r2d",
                    "title": "Evil",
                    "resource_type": "document",
                    "file": {"url": "/uploads/../private/secrets.pdf"},
                },
                base_url="http://localhost:1337",
            )

    def test_resource_media_protocol_relative_url_rejected(self):
        with self.assertRaises(ValueError):
            normalize_resource(
                {
                    "documentId": "r2e",
                    "title": "Evil",
                    "resource_type": "document",
                    "file": {"url": "//evil.example.com/uploads/x.pdf"},
                },
                base_url="http://localhost:1337",
            )

    def test_resource_media_backslash_path_rejected(self):
        with self.assertRaises(ValueError):
            normalize_resource(
                {
                    "documentId": "r2f",
                    "title": "Evil",
                    "resource_type": "document",
                    "file": {"url": "\\\\fileserver\\share\\x.pdf"},
                },
                base_url="http://localhost:1337",
            )

    def test_resource_media_encoded_traversal_rejected(self):
        with self.assertRaises(ValueError):
            normalize_resource(
                {
                    "documentId": "r2g",
                    "title": "Evil",
                    "resource_type": "document",
                    "file": {"url": "/uploads/%2e%2e/secret.pem"},
                },
                base_url="http://localhost:1337",
            )

    def test_resource_invalid_type_rejected(self):
        with self.assertRaises(ValueError):
            normalize_resource({"documentId": "r3", "title": "X", "resource_type": "meme"})


# ---------------------------------------------------------------------------
# CMS read-through proxy endpoints
# ---------------------------------------------------------------------------


@override_settings(STRAPI_WEBHOOK_SECRET=SECRET)
class CmsProxyEndpointsTest(CmsTestBase):
    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.student_user)

    def test_authentication_required(self):
        anon = APIClient()
        response = anon.get("/api/v1/cms/announcements/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_student_sees_targeted_published_announcement(self):
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.return_value = [
                canonical_announcement(target_roles=["student"]),
                canonical_announcement(
                    document_id="doc-parent-only", title="Parents Only",
                    target_roles=["parent"],
                ),
            ]
            response = self.client.get("/api/v1/cms/announcements/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        titles = [item["title"] for item in response.data["results"]]
        self.assertIn("Sports Fest", titles)
        self.assertNotIn("Parents Only", titles)

    def test_expired_announcement_hidden_from_student_visible_to_admin(self):
        expired = canonical_announcement(expires_at=timezone.now() - timedelta(days=1))
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.return_value = [expired]
            student_response = self.client.get("/api/v1/cms/announcements/")
        self.assertEqual(student_response.data["results"], [])

        admin_client = APIClient()
        admin_client.force_authenticate(user=self.admin_user)
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.return_value = [expired]
            admin_response = admin_client.get("/api/v1/cms/announcements/")
        self.assertEqual(len(admin_response.data["results"]), 1)

    def test_announcement_detail_by_document_id(self):
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.get_announcement.return_value = canonical_announcement()
            response = self.client.get("/api/v1/cms/announcements/doc-abc123/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["document_id"], "doc-abc123")

    def test_announcement_detail_hidden_for_non_target_role(self):
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.get_announcement.return_value = canonical_announcement(
                target_roles=["parent"]
            )
            response = self.client.get("/api/v1/cms/announcements/doc-abc123/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_strapi_unavailable_returns_502_on_list(self):
        from apps.cms.services.strapi_client import StrapiUnavailableError

        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.side_effect = StrapiUnavailableError(
                "down"
            )
            response = self.client.get("/api/v1/cms/announcements/")
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)

    def test_resource_list_filters_by_audience_and_active(self):
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_resources.return_value = [
                {
                    "document_id": "res-1",
                    "title": "For Students",
                    "description": None,
                    "resource_type": "document",
                    "file_or_url": "/api/v1/cms/resources/res-1/file/",
                    "target_audience": ["student"],
                    "is_active": True,
                },
                {
                    "document_id": "res-2",
                    "title": "Faculty Only",
                    "description": None,
                    "resource_type": "link",
                    "file_or_url": "https://example.com",
                    "target_audience": ["faculty"],
                    "is_active": True,
                },
                {
                    "document_id": "res-3",
                    "title": "Retired",
                    "description": None,
                    "resource_type": "other",
                    "file_or_url": None,
                    "target_audience": ["all"],
                    "is_active": False,
                },
            ]
            response = self.client.get("/api/v1/cms/resources/")
        titles = [item["title"] for item in response.data["results"]]
        self.assertEqual(titles, ["For Students"])

    def test_resource_detail_retrieval(self):
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.get_resource.return_value = {
                "document_id": "res-9",
                "title": "Handbook",
                "description": "The student handbook.",
                "resource_type": "document",
                "file_or_url": "/api/v1/cms/resources/res-9/file/",
                "target_audience": ["all"],
                "is_active": True,
            }
            response = self.client.get("/api/v1/cms/resources/res-9/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["resource_type"], "document")
        self.assertEqual(response.data["title"], "Handbook")


class CmsAdminAuthoringTest(CmsTestBase):
    """Admin-only authoring through the Django proxy (5.1.1)."""

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin_user)

    def test_non_admin_cannot_create(self):
        student = APIClient()
        student.force_authenticate(user=self.student_user)
        response = student.post(
            "/api/v1/cms/announcements/manage/",
            {"title": "No", "content": "No"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_admin_creates_announcement(self):
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.create_announcement.return_value = (
                canonical_announcement(document_id="new-doc")
            )
            response = self.client.post(
                "/api/v1/cms/announcements/manage/",
                {
                    "title": "Sports Fest",
                    "content": "Friday",
                    "announcement_type": "event",
                    "priority": "high",
                    "target_roles": ["student"],
                },
                format="json",
            )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["document_id"], "new-doc")
        sent = mock_client.return_value.create_announcement.call_args.args[0]
        self.assertEqual(sent["target_roles"], ["student"])

    def test_strapi_error_returns_503_with_a_retry_hint(self):
        # A write that meets a sleeping CMS is a transient condition, not a
        # broken gateway: the copy a reader would fall back on does not help a
        # write, so the admin is told to try again once Strapi is awake.
        from apps.cms.services.strapi_client import StrapiError

        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.create_announcement.side_effect = StrapiError(
                "bad upstream response"
            )
            response = self.client.post(
                "/api/v1/cms/announcements/manage/",
                {"title": "Broken", "content": "Body"},
                format="json",
            )
        self.assertEqual(
            response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE
        )
        self.assertIn("try the action again", response.data["detail"])

    def test_admin_write_waits_longer_than_a_read(self):
        # The patient client, not the read default, is what lets the first save
        # after a quiet spell outlast Strapi's ~1 minute cold start.
        from django.conf import settings

        from apps.cms.views import _strapi_patient_client

        self.assertEqual(
            _strapi_patient_client().timeout,
            settings.STRAPI_WRITE_TIMEOUT_SECONDS,
        )

    def test_admin_updates_and_deletes_announcement(self):
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.update_announcement.return_value = (
                canonical_announcement()
            )
            patch_response = self.client.patch(
                "/api/v1/cms/announcements/manage/doc-abc123/",
                {"title": "Revised"},
                format="json",
            )
            delete_response = self.client.delete(
                "/api/v1/cms/announcements/manage/doc-abc123/"
            )
        self.assertEqual(patch_response.status_code, status.HTTP_200_OK)
        self.assertEqual(delete_response.status_code, status.HTTP_204_NO_CONTENT)
        mock_client.return_value.delete_announcement.assert_called_once_with(
            "doc-abc123"
        )

    def test_admin_creates_resource(self):
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.create_resource.return_value = {
                "document_id": "res-new",
                "title": "Handbook",
                "description": None,
                "resource_type": "link",
                "file_or_url": "https://example.com",
                "target_audience": ["all"],
                "is_active": True,
            }
            response = self.client.post(
                "/api/v1/cms/resources/manage/",
                {
                    "title": "Handbook",
                    "resource_type": "link",
                    "url": "https://example.com",
                },
                format="json",
            )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["document_id"], "res-new")


# ---------------------------------------------------------------------------
# Public (anonymous) landing-page feeds
# ---------------------------------------------------------------------------


@override_settings(STRAPI_WEBHOOK_SECRET=SECRET)
class PublicCmsEndpointsTest(CmsTestBase):
    def setUp(self):
        self.client = APIClient()

    def test_public_announcements_need_no_authentication(self):
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.return_value = [
                canonical_announcement(),
            ]
            response = self.client.get("/api/v1/cms/announcements/public/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [item["title"] for item in response.data["results"]], ["Sports Fest"]
        )

    def test_public_announcements_hide_role_targeted_and_expired(self):
        expired = canonical_announcement(
            document_id="doc-old",
            title="Old News",
            expires_at=timezone.now() - timedelta(days=1),
        )
        targeted = canonical_announcement(
            document_id="doc-faculty",
            title="Faculty Only",
            target_roles=["faculty"],
        )
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.return_value = [
                canonical_announcement(),
                expired,
                targeted,
            ]
            response = self.client.get("/api/v1/cms/announcements/public/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [item["title"] for item in response.data["results"]], ["Sports Fest"]
        )

    def test_public_resources_only_active_all_audience(self):
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_resources.return_value = [
                {
                    "document_id": "res-1",
                    "title": "Public Handbook",
                    "description": None,
                    "resource_type": "document",
                    "file_or_url": "/api/v1/cms/resources/res-1/file/",
                    "target_audience": ["all"],
                    "is_active": True,
                },
                {
                    "document_id": "res-2",
                    "title": "Faculty Only",
                    "description": None,
                    "resource_type": "link",
                    "file_or_url": "https://example.com",
                    "target_audience": ["faculty"],
                    "is_active": True,
                },
                {
                    "document_id": "res-3",
                    "title": "Retired",
                    "description": None,
                    "resource_type": "other",
                    "file_or_url": None,
                    "target_audience": ["all"],
                    "is_active": False,
                },
            ]
            response = self.client.get("/api/v1/cms/resources/public/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [item["title"] for item in response.data["results"]],
            ["Public Handbook"],
        )

    def test_public_feeds_return_502_when_strapi_is_down(self):
        from apps.cms.services.strapi_client import StrapiUnavailableError

        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.side_effect = (
                StrapiUnavailableError("down")
            )
            response = self.client.get("/api/v1/cms/announcements/public/")
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_resources.side_effect = (
                StrapiUnavailableError("down")
            )
            response = self.client.get("/api/v1/cms/resources/public/")
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)


# ---------------------------------------------------------------------------
# Last-known-good cache: a sleeping Strapi must not read as a broken one
# ---------------------------------------------------------------------------


class CmsContentCacheTest(CmsTestBase):
    """
    Strapi sleeps on the free Render plan and takes most of a minute to wake,
    while the proxy reads it with a five-second budget. The remembered copy is
    what turns that first request back into the announcements the school
    published instead of "the content service may be unavailable".
    """

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.student_user)

    def _list_then_outage(self):
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.return_value = [
                canonical_announcement()
            ]
            first = self.client.get("/api/v1/cms/announcements/")
        self.assertEqual(first.status_code, status.HTTP_200_OK)

        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.side_effect = (
                StrapiUnavailableError("asleep")
            )
            return self.client.get("/api/v1/cms/announcements/")

    def test_remembered_list_is_served_while_strapi_is_unreachable(self):
        response = self._list_then_outage()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [item["title"] for item in response.data["results"]], ["Sports Fest"]
        )

    def test_role_filtering_still_applies_to_the_remembered_list(self):
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.return_value = [
                canonical_announcement(),
                canonical_announcement(
                    document_id="doc-parent", title="Parents Only",
                    target_roles=["parent"],
                ),
            ]
            self.client.get("/api/v1/cms/announcements/")

        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.side_effect = (
                StrapiUnavailableError("asleep")
            )
            response = self.client.get("/api/v1/cms/announcements/")
        self.assertEqual(
            [item["title"] for item in response.data["results"]], ["Sports Fest"]
        )

    def test_outage_without_a_remembered_copy_still_answers_502(self):
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_resources.side_effect = (
                StrapiUnavailableError("asleep")
            )
            response = self.client.get("/api/v1/cms/resources/")
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)

    def test_public_feed_shares_the_remembered_copy(self):
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.return_value = [
                canonical_announcement()
            ]
            self.client.get("/api/v1/cms/announcements/public/")

        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.side_effect = (
                StrapiUnavailableError("asleep")
            )
            response = self.client.get("/api/v1/cms/announcements/public/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [item["title"] for item in response.data["results"]], ["Sports Fest"]
        )

    def test_deleted_announcement_is_not_restored_from_the_cache(self):
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.get_announcement.return_value = (
                canonical_announcement()
            )
            first = self.client.get("/api/v1/cms/announcements/doc-abc123/")
        self.assertEqual(first.status_code, status.HTTP_200_OK)

        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.get_announcement.side_effect = (
                StrapiNotFoundError("gone")
            )
            response = self.client.get("/api/v1/cms/announcements/doc-abc123/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_the_durable_copy_covers_a_lost_cache(self):
        # A free Redis instance loses everything when it restarts. The copy in
        # the database is what keeps the first read after that from being an
        # outage, cache empty and Strapi asleep at the same time.
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.return_value = [
                canonical_announcement()
            ]
            self.client.get("/api/v1/cms/announcements/")

        cache.clear()

        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.side_effect = (
                StrapiUnavailableError("asleep")
            )
            response = self.client.get("/api/v1/cms/announcements/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [item["title"] for item in response.data["results"]], ["Sports Fest"]
        )

    def test_the_durable_copy_keeps_an_expired_announcement_hidden(self):
        # The copy travels through a JSON column, which cannot hold a datetime.
        # If `expires_at` came back as a string, the comparison in
        # _visible_announcements would raise instead of hiding this one.
        stale = canonical_announcement(
            document_id="doc-old",
            title="Old News",
            expires_at=timezone.now() - timedelta(days=1),
        )
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.return_value = [
                stale,
                canonical_announcement(document_id="doc-new", title="New News"),
            ]
            self.client.get("/api/v1/cms/announcements/")

        cache.clear()

        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.side_effect = (
                StrapiUnavailableError("asleep")
            )
            response = self.client.get("/api/v1/cms/announcements/")
        self.assertEqual(
            [item["title"] for item in response.data["results"]], ["New News"]
        )

    def test_a_deleted_announcement_leaves_no_durable_copy_behind(self):
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.get_announcement.return_value = (
                canonical_announcement()
            )
            self.client.get("/api/v1/cms/announcements/doc-abc123/")
        self.assertTrue(
            CmsContentSnapshot.objects.filter(
                key="announcement:doc-abc123"
            ).exists()
        )

        admin = APIClient()
        admin.force_authenticate(user=self.admin_user)
        with mock.patch("apps.cms.views.StrapiClient"):
            deleted = admin.delete(
                "/api/v1/cms/announcements/manage/doc-abc123/"
            )
        self.assertEqual(deleted.status_code, status.HTTP_204_NO_CONTENT)

        # A write must forget the durable copy as well as the cached one, or a
        # deleted announcement comes back the next time Strapi is asleep.
        self.assertFalse(
            CmsContentSnapshot.objects.filter(
                key="announcement:doc-abc123"
            ).exists()
        )

    def test_an_edit_replaces_the_remembered_list(self):
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.return_value = [
                canonical_announcement(title="Before the edit")
            ]
            self.client.get("/api/v1/cms/announcements/")

        admin = APIClient()
        admin.force_authenticate(user=self.admin_user)
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.create_announcement.return_value = (
                canonical_announcement(document_id="new-doc", title="After")
            )
            created = admin.post(
                "/api/v1/cms/announcements/manage/",
                {"title": "After", "content": "Body"},
                format="json",
            )
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)

        # The write forgot the list, so the read goes back to Strapi and the
        # reader sees the new announcement rather than the one it replaced.
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.return_value = [
                canonical_announcement(title="After the edit")
            ]
            response = self.client.get("/api/v1/cms/announcements/")
        self.assertEqual(
            [item["title"] for item in response.data["results"]],
            ["After the edit"],
        )

    def test_a_recently_failed_read_serves_the_copy_without_contacting_strapi(self):
        # The outage marker is what keeps a sleeping CMS off the read path:
        # without it every reader pays the client's five-second budget for an
        # answer the copy already holds. It is set by the failure, so an awake
        # Strapi is still asked on every read.
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.return_value = [
                canonical_announcement()
            ]
            self.client.get("/api/v1/cms/announcements/")

        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.side_effect = (
                StrapiUnavailableError("asleep")
            )
            first = self.client.get("/api/v1/cms/announcements/")
        self.assertEqual(first.status_code, status.HTTP_200_OK)

        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            second = self.client.get("/api/v1/cms/announcements/")
        mock_client.return_value.list_announcements.assert_not_called()
        self.assertEqual(
            [item["title"] for item in second.data["results"]], ["Sports Fest"]
        )

    def test_an_expired_marker_retries_strapi_and_a_success_clears_it(self):
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.return_value = [
                canonical_announcement()
            ]
            self.client.get("/api/v1/cms/announcements/")

        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.side_effect = (
                StrapiUnavailableError("asleep")
            )
            self.client.get("/api/v1/cms/announcements/")

        # Past the interval the marker is gone, so the copy is no longer
        # trusted and Strapi is tried again.
        cache.delete(
            f"{content_cache.PREFIX}:{content_cache.ANNOUNCEMENTS}:outage"
        )

        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.return_value = [
                canonical_announcement(title="New News")
            ]
            refreshed = self.client.get("/api/v1/cms/announcements/")
        mock_client.return_value.list_announcements.assert_called_once()
        self.assertEqual(
            [item["title"] for item in refreshed.data["results"]], ["New News"]
        )

        # The success cleared the marker, so the next read asks Strapi again
        # instead of hiding a later edit behind the copy.
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.return_value = [
                canonical_announcement(title="Newest News")
            ]
            again = self.client.get("/api/v1/cms/announcements/")
        mock_client.return_value.list_announcements.assert_called_once()
        self.assertEqual(
            [item["title"] for item in again.data["results"]], ["Newest News"]
        )


# ---------------------------------------------------------------------------
# Keepalive: Strapi must not be allowed to fall asleep
# ---------------------------------------------------------------------------


class CmsKeepaliveTest(CmsTestBase):
    """
    Render sleeps a free web service after fifteen minutes without a request.
    The ticker reads both feeds from inside this service on a shorter interval
    than that, so the CMS is never the part of the chain that is asleep.
    """

    def setUp(self):
        keepalive._started.clear()

    def tearDown(self):
        keepalive._started.clear()
        super().tearDown()

    def test_a_tick_refreshes_both_feeds(self):
        with mock.patch("apps.cms.keepalive.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.return_value = [
                canonical_announcement()
            ]
            mock_client.return_value.list_resources.return_value = []
            refreshed = refresh_cms_content()

        self.assertEqual(refreshed, 2)

        # The tick is worth more than a liveness ping: the copies it leaves
        # behind are what a reader gets while Strapi sleeps.
        client = APIClient()
        client.force_authenticate(user=self.student_user)
        with mock.patch("apps.cms.views.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.side_effect = (
                StrapiUnavailableError("asleep")
            )
            response = client.get("/api/v1/cms/announcements/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [item["title"] for item in response.data["results"]], ["Sports Fest"]
        )

    def test_a_tick_reports_an_outage_instead_of_raising(self):
        with mock.patch("apps.cms.keepalive.StrapiClient") as mock_client:
            mock_client.return_value.list_announcements.side_effect = (
                StrapiUnavailableError("asleep")
            )
            mock_client.return_value.list_resources.side_effect = (
                StrapiUnavailableError("asleep")
            )
            refreshed = refresh_cms_content()

        self.assertEqual(refreshed, 0)

    def test_a_test_run_starts_no_thread(self):
        self.assertIsNone(start_keepalive())

    @override_settings(CMS_KEEPALIVE_ENABLED=True)
    def test_one_daemon_thread_when_the_deployment_asks_for_it(self):
        with mock.patch("apps.cms.keepalive.refresh_cms_content"):
            thread = start_keepalive()
            second = start_keepalive()

        self.assertIsNotNone(thread)
        self.assertTrue(thread.daemon)
        self.assertIsNone(second, "a second thread would double the CMS traffic")


# ---------------------------------------------------------------------------
# SEC-007 regression tests: authorized Resource file proxy
# ---------------------------------------------------------------------------


class _FakeUpstreamMedia:
    """Minimal stand-in for a requests streaming Response from Strapi."""

    def __init__(self, chunks=(b"%PDF-1.7 aegis-test-bytes",), content_type="application/pdf"):
        self.status_code = 200
        self.headers = {"Content-Type": content_type}
        self._chunks = list(chunks)
        self.closed = False

    def iter_content(self, chunk_size=None):
        for chunk in self._chunks:
            yield chunk

    def close(self):
        self.closed = True


def raw_resource(document_id="res-doc-1", **overrides):
    """A raw Strapi-shaped resource payload (transport-level fixture)."""
    entry = {
        "id": 9,
        "documentId": document_id,
        "title": "Faculty Handbook",
        "description": "Internal handbook",
        "resource_type": "document",
        "target_audience": ["faculty"],
        "is_active": True,
        "file": {"url": "/uploads/handbook.pdf"},
    }
    entry.update(overrides)
    return {"data": entry}


@override_settings(STRAPI_WEBHOOK_SECRET=SECRET)
class Sec007ResourceFileProxyTest(CmsTestBase):
    """
    SEC-007 regression: Strapi-hosted Resource files are reachable only
    through Django's authorized proxy — never via an unrestricted Strapi
    media URL, and only for viewers authorized on the Resource metadata.

    Transport is mocked at the Strapi REST boundary (_get) and the media
    HTTP boundary (requests.get) so the real normalizer, authorization,
    path validation, and streaming code all execute.
    """

    DOC_ID = "res-doc-1"
    PROXY_PATH = f"/api/v1/cms/resources/{DOC_ID}/file/"
    STRAPI_MEDIA_URL = f"{settings.STRAPI_BASE_URL}/uploads/handbook.pdf"

    def setUp(self):
        self.client = APIClient()

    def _get_detail(self, user, raw=None):
        self.client.force_authenticate(user=user)
        with mock.patch.object(StrapiClient, "_get", return_value=raw or raw_resource()):
            return self.client.get(f"/api/v1/cms/resources/{self.DOC_ID}/")

    def _get_file(self, user, raw=None):
        self.client.force_authenticate(user=user)
        with mock.patch.object(
            StrapiClient, "_get", return_value=raw or raw_resource()
        ), mock.patch(
            "apps.cms.services.strapi_client.requests.get",
            return_value=_FakeUpstreamMedia(),
        ) as fake_media_get:
            response = self.client.get(f"/api/v1/cms/resources/{self.DOC_ID}/file/")
        return response, fake_media_get

    # -- A: public/all-audience -------------------------------------------

    def test_all_audience_metadata_uses_proxy_path_not_strapi_url(self):
        raw = raw_resource(target_audience=["all"])
        response = self._get_detail(self.student_user, raw)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["file_or_url"], self.PROXY_PATH)
        self.assertNotIn("localhost:1337", response.content.decode())

    def test_all_audience_student_can_download_file(self):
        raw = raw_resource(target_audience=["all"])
        response, fake_media_get = self._get_file(self.student_user, raw)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(b"".join(response.streaming_content), b"%PDF-1.7 aegis-test-bytes")
        self.assertIn('attachment; filename="handbook.pdf"', response["Content-Disposition"])
        fake_media_get.assert_called_once()
        self.assertEqual(fake_media_get.call_args.args[0], self.STRAPI_MEDIA_URL)
        self.assertFalse(fake_media_get.call_args.kwargs["allow_redirects"])

    # -- B: faculty-only ---------------------------------------------------

    def test_faculty_can_retrieve_protected_metadata_and_file(self):
        response = self._get_detail(self.faculty_user)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["file_or_url"], self.PROXY_PATH)

        file_response, fake_media_get = self._get_file(self.faculty_user)
        self.assertEqual(file_response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            b"".join(file_response.streaming_content), b"%PDF-1.7 aegis-test-bytes"
        )
        fake_media_get.assert_called_once_with(
            self.STRAPI_MEDIA_URL,
            headers=mock.ANY,
            timeout=mock.ANY,
            stream=True,
            allow_redirects=False,
        )

    # -- C/D/E: unauthorized roles cannot reach metadata or bytes ---------

    def test_student_cannot_retrieve_protected_metadata(self):
        response = self._get_detail(self.student_user)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_student_cannot_download_protected_file_and_no_fetch_occurs(self):
        response, fake_media_get = self._get_file(self.student_user)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        fake_media_get.assert_not_called()

    def test_parent_cannot_bypass_via_direct_file_access(self):
        detail = self._get_detail(self.parent_user)
        self.assertEqual(detail.status_code, status.HTTP_404_NOT_FOUND)
        file_response, fake_media_get = self._get_file(self.parent_user)
        self.assertEqual(file_response.status_code, status.HTTP_404_NOT_FOUND)
        fake_media_get.assert_not_called()

    def test_inactive_user_cannot_download(self):
        file_response, _ = self._get_file(self.inactive_student)
        self.assertIn(
            file_response.status_code,
            {status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND},
        )

    def test_anonymous_access_to_metadata_and_file_rejected(self):
        anon = APIClient()
        self.assertEqual(
            anon.get(f"/api/v1/cms/resources/{self.DOC_ID}/").status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.assertEqual(
            anon.get(f"/api/v1/cms/resources/{self.DOC_ID}/file/").status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    def test_download_authorization_matches_metadata_visibility_for_every_role(self):
        """
        The file endpoint delegates to the exact same _visible_resources
        rule as metadata, per role (role-exact: no implicit staff bypass).
        Resources currently carry no section targeting in the CMS schema;
        if scope rules are added to that one shared function, this matrix
        keeps files bound to them.
        """
        allowed = {self.faculty_user}
        denied = {
            self.student_user,
            self.student2_user,
            self.parent_user,
            self.guidance_user,
            self.admin_user,
        }
        for user in allowed:
            self.assertEqual(self._get_detail(user).status_code, 200, user.role)
            file_response, _ = self._get_file(user)
            self.assertEqual(file_response.status_code, 200, user.role)
        for user in denied:
            self.assertEqual(self._get_detail(user).status_code, 404, user.role)
            file_response, fake_media_get = self._get_file(user)
            self.assertEqual(file_response.status_code, 404, user.role)
            fake_media_get.assert_not_called()

    # -- H: authored external URLs stay external --------------------------

    def test_external_url_returned_as_authored_and_never_proxied(self):
        raw = raw_resource(
            document_id=self.DOC_ID,
            target_audience=["all"],
            url="https://example.edu/handbook.pdf",
            file=None,
        )
        response = self._get_detail(self.student_user, raw)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["file_or_url"], "https://example.edu/handbook.pdf")

        file_response, fake_media_get = self._get_file(self.student_user, raw)
        self.assertEqual(file_response.status_code, status.HTTP_404_NOT_FOUND)
        fake_media_get.assert_not_called()

    # -- I: malformed media paths handled safely --------------------------

    def test_malformed_upload_paths_are_skipped_by_list_endpoint(self):
        self.client.force_authenticate(user=self.faculty_user)
        payload = {"data": [raw_resource()["data"], raw_resource(document_id="res-bad", **{"file": {"url": "/uploads/../etc/passwd"}})["data"]]}
        with mock.patch.object(
            StrapiClient,
            "_get",
            return_value=payload,
        ):
            response = self.client.get("/api/v1/cms/resources/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        titles = [item["title"] for item in response.data["results"]]
        self.assertEqual(titles, ["Faculty Handbook"])

    def test_download_refuses_unsafe_internal_path_even_if_normalized(self):
        """Belt-and-braces: get_media_stream re-validates; a hand-crafted
        traversal path can never become a fetch target."""
        from apps.cms.services.strapi_client import StrapiError

        client = StrapiClient()
        with mock.patch(
            "apps.cms.services.strapi_client.requests.get"
        ) as fake_get:
            with self.assertRaises(StrapiError):
                client.get_media_stream("/uploads/../../etc/passwd")
            fake_get.assert_not_called()

    # -- J: no unrestricted Strapi media URL leaks -------------------------

    def test_no_strapi_media_url_exposed_in_list_or_detail(self):
        resources = [
            raw_resource(document_id="res-doc-all", target_audience=["all"])["data"],
            raw_resource(document_id="res-doc-fac")["data"],
            {
                "id": 10,
                "documentId": "res-doc-link",
                "title": "External link",
                "resource_type": "link",
                "target_audience": ["all"],
                "is_active": True,
                "url": "https://example.edu/page",
            },
        ]
        self.client.force_authenticate(user=self.admin_user)
        with mock.patch.object(
            StrapiClient,
            "_get",
            return_value={"data": resources},
        ):
            response = self.client.get("/api/v1/cms/resources/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        body = response.content.decode()
        self.assertNotIn("localhost:1337/uploads", body)
        values = [item["file_or_url"] for item in response.data["results"]]
        for value in values:
            self.assertTrue(
                value is None or value.startswith("/api/v1/cms/") or value.startswith("https://"),
                value,
            )


# ---------------------------------------------------------------------------
# SEC-002 regression tests: webhook rate limiting
# ---------------------------------------------------------------------------


@override_settings(STRAPI_WEBHOOK_SECRET=SECRET)
@mock.patch.dict("core.throttling.WebhookRateThrottle.THROTTLE_RATES", {"webhook": "2/min"})
class WebhookRateLimitTest(CmsTestBase):
    """
    Regression tests for SEC-002 (webhook defense-in-depth cap).

    The per-source-IP cap applies before the secret check, so a flooded
    endpoint returns 429 without evaluating deliveries at all. Existing
    authentication behavior is verified under normal (unexhausted) load.
    DRF throttle classes bind rate dicts at import time, so the cap is
    tightened via mock.patch.dict on the class attribute.
    """

    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def tearDown(self):
        cache.clear()

    def _post_publish(self, document_id="doc-throttle-1", ip="198.51.100.7"):
        with mock.patch("apps.cms.services.webhook.StrapiClient") as mock_client:
            mock_client.return_value.get_announcement.return_value = (
                canonical_announcement(document_id=document_id)
            )
            return self.client.post(
                WEBHOOK_URL,
                publish_payload(document_id=document_id),
                format="json",
                HTTP_X_AEGIS_WEBHOOK_SECRET=SECRET,
                REMOTE_ADDR=ip,
            )

    def test_webhook_throttled_after_cap(self):
        first = self._post_publish()
        second = self._post_publish(document_id="doc-throttle-2")
        third = self._post_publish(document_id="doc-throttle-3")

        self.assertEqual(first.status_code, status.HTTP_200_OK)
        self.assertEqual(second.status_code, status.HTTP_200_OK)
        self.assertEqual(third.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_under_limit_deliveries_still_process(self):
        response = self._post_publish()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "processed")
        self.assertTrue(Notification.objects.exists())

    def test_wrong_secret_rejected_while_under_limit(self):
        response = self.client.post(
            WEBHOOK_URL,
            publish_payload(),
            format="json",
            HTTP_X_AEGIS_WEBHOOK_SECRET="not-the-secret",
            REMOTE_ADDR="198.51.100.8",
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_exhausted_bucket_blocks_even_valid_secret(self):
        """Once the IP bucket is full the cap wins regardless of header
        validity — bounding notification fan-out amplification."""
        for n in range(2):
            self._post_publish(document_id=f"doc-fill-{n}")

        blocked = self.client.post(
            WEBHOOK_URL,
            publish_payload(document_id="doc-blocked"),
            format="json",
            HTTP_X_AEGIS_WEBHOOK_SECRET=SECRET,
            REMOTE_ADDR="198.51.100.7",
        )
        self.assertEqual(blocked.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_other_source_ip_not_blocked_by_first_ip_traffic(self):
        for _ in range(2):
            self._post_publish(document_id="doc-ip-a")

        response = self._post_publish(document_id="doc-ip-b", ip="198.51.100.9")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
"""
TC-ADM-11 / FR-034: system-wide settings.

The properties worth pinning, in order of how much they would hurt to get
wrong:

1. Only an admin may read or write a setting.
2. Only `value` is writable - `key` and `description` are the code's.
3. A value the administrator cannot have meant is refused at the serializer,
   and cannot cost an attendance record its write.
4. The rows are seeded by migration, so a fresh deployment has them, and
   nothing needs a write on a read.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from apps.cms.models import SystemSetting
from apps.cms.settings_registry import (
    SETTING_DEFINITIONS,
    SettingTypeError,
    coerce,
    default_for,
    get_int_setting,
    get_setting,
)

User = get_user_model()

SETTINGS_URL = "/api/v1/cms/settings/"
ABSENCE_URL = "/api/v1/cms/settings/attendance.absence_threshold/"


class SystemSettingTestBase(TestCase):
    """Shared setUp. Mirrors what the seed migration leaves behind."""

    def setUp(self):
        self.client = APIClient()
        self.admin_user = User.objects.create_user(
            email="settings_admin@test.com",
            password="pass12345",
            first_name="Set",
            last_name="Tings",
            role="admin",
        )
        self.faculty_user = User.objects.create_user(
            email="settings_faculty@test.com",
            password="pass12345",
            first_name="Fac",
            last_name="Ultty",
            role="faculty",
        )
        self.student_user = User.objects.create_user(
            email="settings_student@test.com",
            password="pass12345",
            first_name="Stu",
            last_name="Dent",
            role="student",
        )
        for key, definition in SETTING_DEFINITIONS.items():
            SystemSetting.objects.get_or_create(
                key=key,
                value=str(definition["default"]),
                description=definition["description"],
            )


class SystemSettingAuthTest(SystemSettingTestBase):
    """FR-034: settings are an administrator surface."""

    def test_anonymous_is_rejected(self):
        response = self.client.get(SETTINGS_URL)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_non_admin_is_refused_on_read(self):
        for user in (self.faculty_user, self.student_user):
            self.client.force_authenticate(user=user)
            response = self.client.get(SETTINGS_URL)
            self.assertEqual(
                response.status_code,
                status.HTTP_403_FORBIDDEN,
                f"{user.role} must not read system settings",
            )

    def test_non_admin_is_refused_on_write(self):
        self.client.force_authenticate(user=self.faculty_user)
        response = self.client.patch(
            ABSENCE_URL, {"value": "99"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_admin_can_read_and_write(self):
        self.client.force_authenticate(user=self.admin_user)

        listing = self.client.get(SETTINGS_URL)
        self.assertEqual(listing.status_code, status.HTTP_200_OK)
        self.assertEqual(
            sorted(row["key"] for row in listing.data["results"]),
            sorted(SETTING_DEFINITIONS),
        )

        detail = self.client.patch(ABSENCE_URL, {"value": "5"}, format="json")
        self.assertEqual(detail.status_code, status.HTTP_200_OK)
        self.assertEqual(detail.data["value"], "5")
        self.assertEqual(
            SystemSetting.objects.get(
                key="attendance.absence_threshold"
            ).value,
            "5",
        )
        # Who saved it comes from the request, never from the payload.
        self.assertEqual(detail.data["updated_by_email"], self.admin_user.email)


class SystemSettingFieldLockTest(SystemSettingTestBase):
    """`key` and `description` belong to the code, not the administrator."""

    def test_key_is_not_writable(self):
        self.client.force_authenticate(user=self.admin_user)
        response = self.client.patch(
            ABSENCE_URL,
            {"key": "attendance.absence_threshold_alt", "value": "4"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["key"], "attendance.absence_threshold")
        self.assertFalse(
            SystemSetting.objects.filter(
                key="attendance.absence_threshold_alt"
            ).exists()
        )

    def test_description_is_not_writable(self):
        self.client.force_authenticate(user=self.admin_user)
        before = SystemSetting.objects.get(
            key="attendance.absence_threshold"
        ).description

        response = self.client.patch(
            ABSENCE_URL, {"description": "Relabelled.", "value": "4"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["description"], before)

    def test_updated_by_is_not_writable_from_the_payload(self):
        self.client.force_authenticate(user=self.admin_user)
        response = self.client.patch(
            ABSENCE_URL,
            {"value": "4", "updated_by": str(self.faculty_user.id)},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotIn(
            "updated_by",
            response.data,
            "the payload must not be able to name the author of a change",
        )

    def test_the_listing_uses_the_paginated_envelope(self):
        """
        `useSystemSettings` reads the list through `fetchAllPages`, which
        spreads `data.results`. A bare array (pagination disabled) throws
        there, so the page can never load - pin the envelope, not just the
        rows.
        """
        self.client.force_authenticate(user=self.admin_user)
        response = self.client.get(SETTINGS_URL)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("results", response.data)
        self.assertEqual(
            sorted(row["key"] for row in response.data["results"]),
            sorted(SETTING_DEFINITIONS),
        )

    def test_the_listing_describes_each_setting_without_model_code(self):
        self.client.force_authenticate(user=self.admin_user)
        response = self.client.get(SETTINGS_URL)

        by_key = {row["key"]: row for row in response.data["results"]}
        row = by_key["attendance.absence_threshold"]
        self.assertEqual(row["value_type"], "int")
        self.assertEqual(row["default"], 3)
        self.assertTrue(row["description"])


class SystemSettingValueValidationTest(SystemSettingTestBase):
    """A bad value is refused at the form, not caught at the call site."""

    def test_non_integer_is_rejected_for_an_int_setting(self):
        self.client.force_authenticate(user=self.admin_user)
        response = self.client.patch(
            ABSENCE_URL, {"value": "abc"}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        # The project's envelope keeps field errors in `error.details`.
        self.assertIn("value", response.data["error"]["details"])

    def test_a_rejected_value_never_reaches_the_row(self):
        self.client.force_authenticate(user=self.admin_user)
        self.client.patch(ABSENCE_URL, {"value": "not-a-number"},
                          format="json")
        self.assertEqual(
            SystemSetting.objects.get(
                key="attendance.absence_threshold"
            ).value,
            "3",
        )

    def test_a_negative_integer_is_rejected(self):
        """A negative threshold alerts on every absence - not a threshold."""
        self.client.force_authenticate(user=self.admin_user)
        response = self.client.patch(
            ABSENCE_URL, {"value": "-1"}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("value", response.data["error"]["details"])

    def test_zero_stays_legal(self):
        """Zero is coherent - "notify on every absence" - so it is allowed."""
        self.client.force_authenticate(user=self.admin_user)
        response = self.client.patch(
            ABSENCE_URL, {"value": "0"}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["value"], "0")

    def test_an_unregistered_key_raises_rather_than_guessing(self):
        with self.assertRaises(SettingTypeError):
            get_setting("not.a.setting")

    def test_an_orphan_row_is_not_silently_readable_as_text(self):
        """A row without a registry entry is a bug, not a valid value."""
        SystemSetting.objects.create(key="orphan", value="1")
        with self.assertRaises(SettingTypeError):
            coerce("orphan", "1")


class SystemSettingReadBehaviourTest(SystemSettingTestBase):
    """The runtime reader never raises and always has a defensible answer."""

    def test_missing_row_reads_as_the_registered_default(self):
        SystemSetting.objects.filter(
            key="attendance.absence_threshold"
        ).delete()
        self.assertEqual(get_int_setting("attendance.absence_threshold"), 3)

    def test_stored_value_overrides_the_default(self):
        SystemSetting.objects.filter(
            key="attendance.absence_threshold"
        ).update(value="8")
        self.assertEqual(get_int_setting("attendance.absence_threshold"), 8)

    def test_unparseable_value_falls_back_rather_than_raising(self):
        """A typo in the settings page must not lose an attendance write."""
        SystemSetting.objects.filter(
            key="attendance.absence_threshold"
        ).update(value="twelve")
        self.assertEqual(get_int_setting("attendance.absence_threshold"), 3)

    def test_default_for_is_the_registry(self):
        self.assertEqual(default_for("attendance.absence_threshold"), 3)
        with self.assertRaises(KeyError):
            default_for("no.such.key")


class SystemSettingSeedTest(TestCase):
    """The rows exist from the migration onward; no endpoint writes on a read."""

    def test_every_registered_setting_is_seeded_with_its_default(self):
        for key, definition in SETTING_DEFINITIONS.items():
            row = SystemSetting.objects.get(key=key)
            # `coerce` applies the type the registry declares, so an integer
            # setting is compared as an integer and a text setting — the chatbot
            # notice and its version — is compared as the text it is.
            self.assertEqual(coerce(key, row.value), definition["default"])
            self.assertTrue(row.description)

    def _seed(self):
        """The migration's forward function, with the real app registry."""
        import importlib

        from django.apps import apps as django_apps

        return lambda: importlib.import_module(
            "apps.cms.migrations.0004_seed_system_settings"
        ).seed_system_settings(django_apps, None)

    def test_the_seed_is_idempotent(self):
        seed = self._seed()

        before = SystemSetting.objects.count()
        seed()
        seed()

        self.assertEqual(SystemSetting.objects.count(), before)

    def test_the_reverse_only_removes_seeded_rows(self):
        import importlib

        from django.apps import apps as django_apps

        module = importlib.import_module(
            "apps.cms.migrations.0004_seed_system_settings"
        )

        # A row an administrator has actually saved is not a seed.
        saved = SystemSetting.objects.create(
            key="saved.by.an.admin", value="keep me"
        )
        saved.updated_by = User.objects.create_user(
            email="seed_saver@test.com",
            password="pass12345",
            first_name="Seed",
            last_name="Saver",
            role="admin",
        )
        saved.save()

        module.remove_system_settings(django_apps, None)

        self.assertTrue(SystemSetting.objects.filter(pk=saved.pk).exists())

        self.assertTrue(SystemSetting.objects.filter(pk=saved.pk).exists())

    def test_listing_does_not_insert_rows(self):
        client = APIClient()
        client.force_authenticate(
            user=User.objects.create_user(
                email="no_write_admin@test.com",
                password="pass12345",
                first_name="No",
                last_name="Write",
                role="admin",
            )
        )
        SystemSetting.objects.all().delete()

        client.get(SETTINGS_URL)

        # A GET that inserts is a side effect waiting to surprise someone; the
        # seed belongs to the migration.
        self.assertEqual(SystemSetting.objects.count(), 0)
