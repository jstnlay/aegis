"""
Phase 5 test suite for AEGIS Guidance.

Covers: model validation, API endpoints, scoped querysets,
role-based permissions, notification dispatch, status transitions,
risk alert workflow, intervention workflow, and guidance report.
"""

from datetime import date, datetime, time, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from apps.accounts.models import (
    FacultyProfile,
    GuidanceProfile,
    ParentProfile,
    ParentStudentLink,
    StudentProfile,
)
from apps.academics.models import (
    AcademicTerm,
    AcademicYear,
    Enrollment,
    Grade,
    GradeLevel,
    GradingPeriod,
    Section,
    Subject,
    SubjectAssignment,
)
from apps.attendance.models import AttendanceRecord
from apps.guidance.models import (
    BehavioralNote,
    ConsultationRecord,
    Intervention,
    InterventionStep,
    ProgressNote,
    RiskAlert,
)
from apps.notifications.models import Notification

User = get_user_model()


# ---------------------------------------------------------------------------
# Test fixtures
# ---------------------------------------------------------------------------


class GuidanceTestBase(TestCase):
    """Shared setUp for guidance tests."""

    def setUp(self):
        # --- Users ---
        self.admin_user = User.objects.create_user(
            email="admin_guid@test.com", password="pass12345",
            first_name="Admin", last_name="User", role="admin",
        )
        self.faculty_user = User.objects.create_user(
            email="faculty_guid@test.com", password="pass12345",
            first_name="Fac", last_name="ulty", role="faculty",
        )
        self.faculty2_user = User.objects.create_user(
            email="faculty2_guid@test.com", password="pass12345",
            first_name="Fac2", last_name="ulty2", role="faculty",
        )
        self.student_user = User.objects.create_user(
            email="student_guid@test.com", password="pass12345",
            first_name="Stu", last_name="Dent", role="student",
        )
        self.student2_user = User.objects.create_user(
            email="student2_guid@test.com", password="pass12345",
            first_name="Stu2", last_name="Dent2", role="student",
        )
        self.parent_user = User.objects.create_user(
            email="parent_guid@test.com", password="pass12345",
            first_name="Par", last_name="Ent", role="parent",
        )
        self.guidance_user = User.objects.create_user(
            email="guidance_guid@test.com", password="pass12345",
            first_name="Guid", last_name="Ance", role="guidance",
        )
        self.guidance2_user = User.objects.create_user(
            email="guidance2_guid@test.com", password="pass12345",
            first_name="Guid2", last_name="Ance2", role="guidance",
        )

        # --- Profiles ---
        self.faculty_profile = FacultyProfile.objects.create(
            user=self.faculty_user, employee_id="EMP-GR-001", department="Math",
            is_adviser=True,
        )
        self.faculty2_profile = FacultyProfile.objects.create(
            user=self.faculty2_user, employee_id="EMP-GR-002", department="Science",
        )
        self.student_profile = StudentProfile.objects.create(
            user=self.student_user, student_id="STU-GR-001",
            enrollment_date="2025-06-01",
        )
        self.student2_profile = StudentProfile.objects.create(
            user=self.student2_user, student_id="STU-GR-002",
            enrollment_date="2025-06-01",
        )
        self.parent_profile = ParentProfile.objects.create(
            user=self.parent_user, relationship_to_student="mother",
        )
        ParentStudentLink.objects.create(
            parent=self.parent_profile, student=self.student_profile,
            is_primary=True,
        )
        self.guidance_profile = GuidanceProfile.objects.create(
            user=self.guidance_user, employee_id="GDE-GR-001",
            specialization="Student Counseling",
        )
        self.guidance2_profile = GuidanceProfile.objects.create(
            user=self.guidance2_user, employee_id="GDE-GR-002",
            specialization="Behavioral",
        )

        # --- Academic structure ---
        self.ay = AcademicYear.objects.create(
            name="2025-2026", start_date="2025-06-01",
            end_date="2026-03-31", is_current=True,
        )
        self.g7 = GradeLevel.objects.create(name="Grade 7", level_number=7)

        self.section_a = Section.objects.create(
            name="Einstein", grade_level=self.g7, academic_year=self.ay,
            adviser=self.faculty_profile,
        )
        self.section_b = Section.objects.create(
            name="Newton", grade_level=self.g7, academic_year=self.ay,
        )

        self.math = Subject.objects.create(
            name="Mathematics", code="MATH-GR-7", grade_level=self.g7,
        )
        self.sa_math = SubjectAssignment.objects.create(
            subject=self.math, faculty=self.faculty_profile,
            section=self.section_a, academic_year=self.ay,
        )

        self.enrollment1 = Enrollment.objects.create(
            student=self.student_profile, section=self.section_a,
            academic_year=self.ay, date_enrolled="2025-06-01",
        )
        self.enrollment2 = Enrollment.objects.create(
            student=self.student2_profile, section=self.section_b,
            academic_year=self.ay, date_enrolled="2025-06-01",
        )

        self.student_profile.section = self.section_a
        self.student_profile.grade_level = self.g7
        self.student_profile.save()
        self.student2_profile.section = self.section_b
        self.student2_profile.grade_level = self.g7
        self.student2_profile.save()

        # --- Dates ---
        self.today = timezone.localdate()
        self.yesterday = self.today - timedelta(days=1)

        # --- Seed data ---
        self.behavioral_note1 = BehavioralNote.objects.create(
            student=self.student_profile,
            recorded_by=self.faculty_profile,
            note_type="warning",
            note_text="Disruptive behavior in class.",
            date_recorded=self.yesterday,
        )
        self.behavioral_note2 = BehavioralNote.objects.create(
            student=self.student_profile,
            recorded_by=self.faculty_profile,
            note_type="positive",
            note_text="Excellent participation.",
            date_recorded=self.yesterday,
        )
        self.behavioral_note3 = BehavioralNote.objects.create(
            student=self.student2_profile,
            recorded_by=self.faculty2_profile,
            note_type="incident",
            note_text="Fighting with another student.",
            date_recorded=self.yesterday,
        )

        self.risk_alert1 = RiskAlert.objects.create(
            student=self.student_profile,
            risk_level="moderate",
            risk_factors=["Multiple behavioral warnings", "Declining grades"],
            source="manual",
            status="active",
            generated_at=timezone.now(),
        )

        self.intervention1 = Intervention.objects.create(
            student=self.student_profile,
            risk_alert=self.risk_alert1,
            assigned_counselor=self.guidance_profile,
            plan_start_date=self.today,
            status="active",
        )

        self.client = APIClient()

    @staticmethod
    def _get_token(user):
        from rest_framework_simplejwt.tokens import RefreshToken

        return str(RefreshToken.for_user(user).access_token)


# ===========================================================================
# Model tests
# ===========================================================================


class BehavioralNoteModelTest(GuidanceTestBase):
    def test_str(self):
        s = str(self.behavioral_note1)
        self.assertIn("Dent", s)
        self.assertIn("Warning", s)

    def test_note_type_choices(self):
        expected = {"positive", "warning", "incident"}
        actual = {choice[0] for choice in BehavioralNote.NoteType.choices}
        self.assertEqual(actual, expected)

    def test_future_date_accepted(self):
        """A note may be dated ahead; the date is not what bounds a term."""
        note = BehavioralNote(
            student=self.student_profile,
            recorded_by=self.faculty_profile,
            note_type="positive",
            note_text="Great work.",
            date_recorded=self.today + timedelta(days=1),
        )
        note.full_clean()

    def test_empty_note_text_rejected(self):
        note = BehavioralNote(
            student=self.student_profile,
            recorded_by=self.faculty_profile,
            note_type="positive",
            note_text="   ",
            date_recorded=self.today,
        )
        with self.assertRaises(ValidationError):
            note.full_clean()


class ConsultationRecordModelTest(GuidanceTestBase):
    def test_str(self):
        rec = ConsultationRecord.objects.create(
            student=self.student_profile,
            counselor=self.guidance_profile,
            session_date=self.today,
            session_time=time(10, 0),
            session_type="individual_counseling",
            concern_categories=["academic"],
            session_notes="Discussed academic performance.",
            priority_level="medium",
        )
        s = str(rec)
        self.assertIn("Dent", s)
        self.assertIn("Ance", s)

    def test_invalid_concern_category_rejected(self):
        rec = ConsultationRecord(
            student=self.student_profile,
            counselor=self.guidance_profile,
            session_date=self.today,
            session_time=time(10, 0),
            session_type="individual_counseling",
            concern_categories=["invalid_category"],
            session_notes="Test notes.",
            priority_level="medium",
        )
        with self.assertRaises(ValidationError):
            rec.full_clean()


class RiskAlertModelTest(GuidanceTestBase):
    def test_str(self):
        s = str(self.risk_alert1)
        self.assertIn("Dent", s)
        self.assertIn("Moderate", s)

    def test_risk_level_choices(self):
        expected = {"low", "moderate", "high"}
        actual = {choice[0] for choice in RiskAlert.RiskLevel.choices}
        self.assertEqual(actual, expected)

    def test_source_manual_default(self):
        self.assertEqual(self.risk_alert1.source, "manual")


class InterventionModelTest(GuidanceTestBase):
    def test_str(self):
        s = str(self.intervention1)
        self.assertIn("Dent", s)
        self.assertIn("Active", s)

    def test_status_choices(self):
        expected = {"active", "completed", "cancelled"}
        actual = {choice[0] for choice in Intervention.Status.choices}
        self.assertEqual(actual, expected)


class InterventionStepModelTest(GuidanceTestBase):
    def test_step_creation(self):
        step = InterventionStep.objects.create(
            intervention=self.intervention1,
            title="Initial Assessment",
            description="Conduct initial assessment.",
            status="pending",
            order=1,
        )
        self.assertEqual(step.intervention, self.intervention1)
        self.assertEqual(step.order, 1)

    def test_step_str(self):
        step = InterventionStep.objects.create(
            intervention=self.intervention1,
            title="Parent Meeting",
            description="Meet with parents.",
            status="scheduled",
            order=2,
        )
        s = str(step)
        self.assertIn("Parent Meeting", s)
        self.assertIn("Scheduled", s)


class ProgressNoteModelTest(GuidanceTestBase):
    def test_note_creation(self):
        note = ProgressNote.objects.create(
            intervention=self.intervention1,
            note_text="Student showed improvement.",
            recorded_by=self.guidance_profile,
        )
        self.assertEqual(note.intervention, self.intervention1)
        self.assertEqual(note.recorded_by, self.guidance_profile)

    def test_empty_note_text_rejected(self):
        note = ProgressNote(
            intervention=self.intervention1,
            note_text="  ",
            recorded_by=self.guidance_profile,
        )
        with self.assertRaises(ValidationError):
            note.full_clean()


# ===========================================================================
# API tests — Authentication required
# ===========================================================================


class GuidanceUnauthenticatedTest(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_behavioral_notes_unauthenticated(self):
        response = self.client.get("/api/v1/guidance/behavioral-notes/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_consultations_unauthenticated(self):
        response = self.client.get("/api/v1/guidance/consultations/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_risk_alerts_unauthenticated(self):
        response = self.client.get("/api/v1/guidance/risk-alerts/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_interventions_unauthenticated(self):
        response = self.client.get("/api/v1/guidance/interventions/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


# ===========================================================================
# BehavioralNote API tests
# ===========================================================================


class BehavioralNoteCreateTest(GuidanceTestBase):
    def setUp(self):
        super().setUp()
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.faculty_user)}"
        )

    def test_faculty_creates_positive_note(self):
        response = self.client.post(
            "/api/v1/guidance/behavioral-notes/",
            {
                "student": str(self.student_profile.id),
                "note_type": "positive",
                "note_text": "Outstanding project work.",
                "date_recorded": str(self.today),
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(BehavioralNote.objects.count(), 4)

    def test_faculty_creates_warning_note_dispatches_notification(self):
        response = self.client.post(
            "/api/v1/guidance/behavioral-notes/",
            {
                "student": str(self.student_profile.id),
                "note_type": "warning",
                "note_text": "Repeated tardiness.",
                "date_recorded": str(self.today),
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        # Check notifications dispatched to guidance users and the parent
        # linked to this student (TC-PAR-06: the parent audience is the
        # one FR-026 is about, so a warning that only reaches the office
        # is a warning the family never hears about).
        notifs = Notification.objects.filter(
            notification_type="BEHAVIORAL_WARNING"
        )
        self.assertEqual(notifs.count(), 3)  # 2 guidance users + 1 linked parent
        self.assertIn(self.guidance_user.id, notifs.values_list("recipient", flat=True))
        self.assertIn(self.guidance2_user.id, notifs.values_list("recipient", flat=True))
        self.assertIn(self.parent_user.id, notifs.values_list("recipient", flat=True))

    def test_faculty_creates_incident_note_dispatches_notification(self):
        response = self.client.post(
            "/api/v1/guidance/behavioral-notes/",
            {
                "student": str(self.student_profile.id),
                "note_type": "incident",
                "note_text": "Physical altercation with another student.",
                "date_recorded": str(self.today),
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        notifs = Notification.objects.filter(
            notification_type="BEHAVIORAL_INCIDENT"
        )
        self.assertEqual(notifs.count(), 3)  # 2 guidance users + 1 linked parent

    def test_positive_note_no_notification(self):
        response = self.client.post(
            "/api/v1/guidance/behavioral-notes/",
            {
                "student": str(self.student_profile.id),
                "note_type": "positive",
                "note_text": "Helped classmates.",
                "date_recorded": str(self.today),
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        # No notifications should be created for positive notes
        notifs = Notification.objects.filter(notification_type="BEHAVIORAL_WARNING")
        self.assertEqual(notifs.count(), 0)

    def test_faculty_creates_note_sets_recorded_by(self):
        response = self.client.post(
            "/api/v1/guidance/behavioral-notes/",
            {
                "student": str(self.student_profile.id),
                "note_type": "positive",
                "note_text": "Great teamwork.",
                "date_recorded": str(self.today),
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        note = BehavioralNote.objects.get(id=response.data["id"])
        self.assertEqual(note.recorded_by, self.faculty_profile)

    def test_faculty_cannot_create_for_non_enrolled_student(self):
        # student2 is in section_b, faculty is adviser of section_a
        # but faculty doesn't teach section_b, and student2 isn't enrolled there
        # Actually student2 IS in section_b. Faculty needs to be adviser or
        # subject-teacher for section_a only.
        # Create a student with no enrollment
        unenrolled_user = User.objects.create_user(
            email="unenrolled_guid@test.com", password="pass12345",
            first_name="Un", last_name="Enrolled", role="student",
        )
        unenrolled_profile = StudentProfile.objects.create(
            user=unenrolled_user, student_id="STU-GR-UN",
            enrollment_date="2025-06-01",
        )
        response = self.client.post(
            "/api/v1/guidance/behavioral-notes/",
            {
                "student": str(unenrolled_profile.id),
                "note_type": "warning",
                "note_text": "Test.",
                "date_recorded": str(self.today),
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_faculty_cannot_create_for_out_of_scope_student(self):
        # student2 is in section_b which faculty has no access to
        response = self.client.post(
            "/api/v1/guidance/behavioral-notes/",
            {
                "student": str(self.student2_profile.id),
                "note_type": "warning",
                "note_text": "Test.",
                "date_recorded": str(self.today),
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_future_date_accepted(self):
        response = self.client.post(
            "/api/v1/guidance/behavioral-notes/",
            {
                "student": str(self.student_profile.id),
                "note_type": "warning",
                "note_text": "Test.",
                "date_recorded": str(self.today + timedelta(days=5)),
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)


class BehavioralNoteImmutableTest(GuidanceTestBase):
    def setUp(self):
        super().setUp()
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.faculty_user)}"
        )

    def test_cannot_update_behavioral_note(self):
        response = self.client.patch(
            f"/api/v1/guidance/behavioral-notes/{self.behavioral_note1.id}/",
            {"note_text": "Modified text."},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)

    def test_cannot_delete_behavioral_note(self):
        response = self.client.delete(
            f"/api/v1/guidance/behavioral-notes/{self.behavioral_note1.id}/"
        )
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)


class BehavioralNoteReadScopedTest(GuidanceTestBase):
    def setUp(self):
        super().setUp()

    def test_guidance_reads_all_notes(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )
        response = self.client.get("/api/v1/guidance/behavioral-notes/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 3)

    def test_faculty_reads_own_section_notes(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.faculty_user)}"
        )
        response = self.client.get("/api/v1/guidance/behavioral-notes/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        ids = [r["id"] for r in response.data["results"]]
        self.assertIn(str(self.behavioral_note1.id), ids)
        self.assertIn(str(self.behavioral_note2.id), ids)
        self.assertNotIn(str(self.behavioral_note3.id), ids)

    def test_student_reads_own_notes(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.student_user)}"
        )
        response = self.client.get("/api/v1/guidance/behavioral-notes/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 2)

    def test_student_cannot_see_other_student_notes(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.student_user)}"
        )
        response = self.client.get(
            f"/api/v1/guidance/behavioral-notes/{self.behavioral_note3.id}/"
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_parent_reads_linked_child_notes(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.parent_user)}"
        )
        response = self.client.get("/api/v1/guidance/behavioral-notes/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 2)

    def test_parent_does_not_see_unlinked_student_notes(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.parent_user)}"
        )
        response = self.client.get(
            f"/api/v1/guidance/behavioral-notes/{self.behavioral_note3.id}/"
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_non_faculty_cannot_create_notes(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )
        response = self.client.post(
            "/api/v1/guidance/behavioral-notes/",
            {
                "student": str(self.student_profile.id),
                "note_type": "warning",
                "note_text": "Test.",
                "date_recorded": str(self.today),
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


# ===========================================================================
# ConsultationRecord API tests
# ===========================================================================


class ConsultationCreateTest(GuidanceTestBase):
    def setUp(self):
        super().setUp()
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )

    def test_guidance_creates_consultation(self):
        response = self.client.post(
            "/api/v1/guidance/consultations/",
            {
                "student": str(self.student_profile.id),
                "session_date": str(self.today),
                "session_time": "10:00:00",
                "session_type": "individual_counseling",
                "concern_categories": ["academic", "behavioral"],
                "session_notes": "Discussed academic concerns and behavior.",
                "priority_level": "high",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        rec = ConsultationRecord.objects.get(id=response.data["id"])
        self.assertEqual(rec.counselor, self.guidance_profile)

    def test_guidance_creates_with_next_session_dispatches_notification(self):
        response = self.client.post(
            "/api/v1/guidance/consultations/",
            {
                "student": str(self.student_profile.id),
                "session_date": str(self.today),
                "session_time": "10:00:00",
                "session_type": "follow_up",
                "concern_categories": ["emotional"],
                "session_notes": "Follow-up session scheduled.",
                "priority_level": "medium",
                "next_session_date": str(self.today + timedelta(days=7)),
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        notifs = Notification.objects.filter(
            notification_type="CONSULTATION_SCHEDULED"
        )
        # Student + parent = 2 notifications
        self.assertEqual(notifs.count(), 2)

    def test_guidance_cannot_create_for_other_counselor(self):
        response = self.client.post(
            "/api/v1/guidance/consultations/",
            {
                "student": str(self.student_profile.id),
                "counselor": str(self.guidance2_profile.id),
                "session_date": str(self.today),
                "session_time": "10:00:00",
                "session_type": "individual_counseling",
                "concern_categories": ["academic"],
                "session_notes": "Test.",
                "priority_level": "low",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        rec = ConsultationRecord.objects.get(id=response.data["id"])
        self.assertEqual(rec.counselor, self.guidance_profile)

    def test_non_guidance_cannot_create_consultation(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.faculty_user)}"
        )
        response = self.client.post(
            "/api/v1/guidance/consultations/",
            {
                "student": str(self.student_profile.id),
                "session_date": str(self.today),
                "session_time": "10:00:00",
                "session_type": "individual_counseling",
                "concern_categories": ["academic"],
                "session_notes": "Test.",
                "priority_level": "low",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


class ConsultationReadScopedTest(GuidanceTestBase):
    def setUp(self):
        super().setUp()
        self.consultation1 = ConsultationRecord.objects.create(
            student=self.student_profile,
            counselor=self.guidance_profile,
            session_date=self.today,
            session_time=time(10, 0),
            session_type="individual_counseling",
            concern_categories=["academic"],
            session_notes="Initial consultation.",
            priority_level="medium",
        )

    def test_guidance_reads_own_consultations(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )
        response = self.client.get("/api/v1/guidance/consultations/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)

    def test_student_reads_own_consultations(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.student_user)}"
        )
        response = self.client.get("/api/v1/guidance/consultations/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)

    def test_parent_reads_linked_child_consultations(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.parent_user)}"
        )
        response = self.client.get("/api/v1/guidance/consultations/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)

    def test_faculty_no_access_to_consultations(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.faculty_user)}"
        )
        response = self.client.get("/api/v1/guidance/consultations/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 0)

    def test_guidance_updates_own_consultation(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )
        response = self.client.patch(
            f"/api/v1/guidance/consultations/{self.consultation1.id}/",
            {"status": "completed", "recommendations": "Continue monitoring."},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.consultation1.refresh_from_db()
        self.assertEqual(self.consultation1.status, "completed")


# ===========================================================================
# RiskAlert API tests
# ===========================================================================


class RiskAlertCreateTest(GuidanceTestBase):
    def setUp(self):
        super().setUp()
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )

    def test_guidance_creates_manual_risk_alert(self):
        response = self.client.post(
            "/api/v1/guidance/risk-alerts/",
            {
                "student": str(self.student_profile.id),
                "risk_level": "high",
                "risk_factors": ["Frequent absences", "Declining grades"],
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        alert = RiskAlert.objects.get(id=response.data["id"])
        self.assertEqual(alert.source, "manual")
        self.assertEqual(alert.status, "active")

    def test_source_forced_to_manual(self):
        response = self.client.post(
            "/api/v1/guidance/risk-alerts/",
            {
                "student": str(self.student_profile.id),
                "risk_level": "low",
                "risk_factors": [],
                "source": "decision_tree",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        alert = RiskAlert.objects.get(id=response.data["id"])
        self.assertEqual(alert.source, "manual")

    def test_non_guidance_cannot_create_alert(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.faculty_user)}"
        )
        response = self.client.post(
            "/api/v1/guidance/risk-alerts/",
            {
                "student": str(self.student_profile.id),
                "risk_level": "high",
                "risk_factors": ["Test"],
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def _alert_recipients(self):
        return set(
            Notification.objects.filter(
                notification_type="RISK_ALERT_GENERATED"
            ).values_list("recipient__email", flat=True)
        )

    def test_manual_high_alert_notifies_guidance_adviser_and_parents(self):
        response = self.client.post(
            "/api/v1/guidance/risk-alerts/",
            {
                "student": str(self.student_profile.id),
                "risk_level": "high",
                "risk_factors": ["Frequent absences"],
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        recipients = self._alert_recipients()
        # Guidance staff always; the section adviser and the linked parents
        # are added on HIGH. The counselor who raised the alert is the sender,
        # so they are never told about their own action.
        self.assertNotIn(self.guidance_user.email, recipients)
        self.assertIn(self.guidance2_user.email, recipients)
        self.assertIn(self.faculty_user.email, recipients)
        self.assertIn(self.parent_user.email, recipients)

    def test_manual_low_alert_notifies_guidance_and_adviser_not_parents(self):
        response = self.client.post(
            "/api/v1/guidance/risk-alerts/",
            {
                "student": str(self.student_profile.id),
                "risk_level": "low",
                "risk_factors": ["Late once"],
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        recipients = self._alert_recipients()
        # Everyone but the sender, and the section adviser regardless of level;
        # parents only hear about HIGH.
        self.assertNotIn(self.guidance_user.email, recipients)
        self.assertIn(self.guidance2_user.email, recipients)
        self.assertIn(self.faculty_user.email, recipients)
        self.assertNotIn(self.parent_user.email, recipients)


class RiskAlertStatusTransitionTest(GuidanceTestBase):
    def setUp(self):
        super().setUp()
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )

    def test_acknowledge_active_alert(self):
        response = self.client.post(
            f"/api/v1/guidance/risk-alerts/{self.risk_alert1.id}/acknowledge/"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.risk_alert1.refresh_from_db()
        self.assertEqual(self.risk_alert1.status, "under_monitoring")

    def test_cannot_acknowledge_non_active_alert(self):
        self.risk_alert1.status = "resolved"
        self.risk_alert1.save()
        response = self.client.post(
            f"/api/v1/guidance/risk-alerts/{self.risk_alert1.id}/acknowledge/"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_escalate_active_alert(self):
        response = self.client.post(
            f"/api/v1/guidance/risk-alerts/{self.risk_alert1.id}/escalate/"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.risk_alert1.refresh_from_db()
        self.assertEqual(self.risk_alert1.status, "escalated")

    def test_escalate_under_monitoring_alert(self):
        self.risk_alert1.status = "under_monitoring"
        self.risk_alert1.save()
        response = self.client.post(
            f"/api/v1/guidance/risk-alerts/{self.risk_alert1.id}/escalate/"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.risk_alert1.refresh_from_db()
        self.assertEqual(self.risk_alert1.status, "escalated")

    def test_cannot_escalate_resolved_alert(self):
        self.risk_alert1.status = "resolved"
        self.risk_alert1.save()
        response = self.client.post(
            f"/api/v1/guidance/risk-alerts/{self.risk_alert1.id}/escalate/"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_resolve_active_alert(self):
        response = self.client.post(
            f"/api/v1/guidance/risk-alerts/{self.risk_alert1.id}/resolve/"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.risk_alert1.refresh_from_db()
        self.assertEqual(self.risk_alert1.status, "resolved")

    def test_resolve_under_monitoring_alert(self):
        self.risk_alert1.status = "under_monitoring"
        self.risk_alert1.save()
        response = self.client.post(
            f"/api/v1/guidance/risk-alerts/{self.risk_alert1.id}/resolve/"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.risk_alert1.refresh_from_db()
        self.assertEqual(self.risk_alert1.status, "resolved")

    def test_cannot_resolve_escalated_alert(self):
        self.risk_alert1.status = "escalated"
        self.risk_alert1.save()
        response = self.client.post(
            f"/api/v1/guidance/risk-alerts/{self.risk_alert1.id}/resolve/"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class RiskAlertReadScopedTest(GuidanceTestBase):
    def setUp(self):
        super().setUp()

    def test_faculty_reads_alerts_for_advisory_students(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.faculty_user)}"
        )
        response = self.client.get("/api/v1/guidance/risk-alerts/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)

    def test_student_reads_own_alerts(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.student_user)}"
        )
        response = self.client.get("/api/v1/guidance/risk-alerts/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)

    def test_student_cannot_see_other_student_alerts(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.student2_user)}"
        )
        response = self.client.get(
            f"/api/v1/guidance/risk-alerts/{self.risk_alert1.id}/"
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_parent_reads_linked_child_alerts(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.parent_user)}"
        )
        response = self.client.get("/api/v1/guidance/risk-alerts/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)


# ===========================================================================
# Intervention API tests
# ===========================================================================


class InterventionCreateTest(GuidanceTestBase):
    def setUp(self):
        super().setUp()
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )

    def test_guidance_creates_intervention(self):
        response = self.client.post(
            "/api/v1/guidance/interventions/",
            {
                "student": str(self.student_profile.id),
                "plan_start_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        intervention = Intervention.objects.get(id=response.data["id"])
        self.assertEqual(intervention.assigned_counselor, self.guidance_profile)
        self.assertEqual(intervention.status, "active")

    def test_guidance_creates_with_optional_risk_alert(self):
        response = self.client.post(
            "/api/v1/guidance/interventions/",
            {
                "student": str(self.student_profile.id),
                "risk_alert": str(self.risk_alert1.id),
                "plan_start_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_non_guidance_cannot_create_intervention(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.faculty_user)}"
        )
        response = self.client.post(
            "/api/v1/guidance/interventions/",
            {
                "student": str(self.student_profile.id),
                "plan_start_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


class InterventionCreateValidationTest(GuidanceTestBase):
    """Regression cover for intervention creation returning HTTP 500.

    ``assigned_counselor`` is non-nullable and is filled from the caller's
    GuidanceProfile. A guidance account without one used to reach
    ``Intervention.save()`` with ``assigned_counselor=None``; ``full_clean()``
    then raised a Django ValidationError, which DRF does not handle, so the
    request surfaced as a 500.
    """

    def setUp(self):
        super().setUp()

        # A guidance-role account deliberately created without a GuidanceProfile
        # row - the state provision_qa_accounts produces before the QA dataset
        # attaches one.
        self.profileless_user = User.objects.create_user(
            email="guidance_noprofile@test.com", password="pass12345",
            first_name="No", last_name="Profile", role="guidance",
        )

    def _payload(self, **overrides):
        payload = {
            "student": str(self.student_profile.id),
            "plan_start_date": str(self.today),
        }
        payload.update(overrides)
        return payload

    def test_guidance_without_profile_is_forbidden_not_a_server_error(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.profileless_user)}"
        )
        response = self.client.post(
            "/api/v1/guidance/interventions/",
            self._payload(),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            response.data["error"]["code"], "PERMISSION_DENIED"
        )
        self.assertEqual(
            response.data["error"]["message"], "No guidance profile found."
        )
        self.assertEqual(Intervention.objects.count(), 1)

    def test_reversed_review_date_is_a_bad_request(self):
        """The date-ordering rule must be a 400, not a model-level 500."""
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )
        response = self.client.post(
            "/api/v1/guidance/interventions/",
            self._payload(
                plan_start_date=str(self.today),
                target_review_date=str(self.yesterday),
            ),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["error"]["code"], "VALIDATION_ERROR")
        self.assertEqual(
            response.data["error"]["details"]["target_review_date"],
            ["Target review date cannot be before the plan start date."],
        )
        self.assertEqual(Intervention.objects.count(), 1)

    def test_review_date_on_the_start_date_is_accepted(self):
        """Equal dates are not "before" - the boundary stays valid."""
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )
        response = self.client.post(
            "/api/v1/guidance/interventions/",
            self._payload(
                plan_start_date=str(self.today),
                target_review_date=str(self.today),
            ),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_review_date_after_start_date_is_accepted(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )
        response = self.client.post(
            "/api/v1/guidance/interventions/",
            self._payload(
                plan_start_date=str(self.today),
                target_review_date=str(self.today + timedelta(days=30)),
            ),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        created = Intervention.objects.exclude(
            id=self.intervention1.id
        ).get()
        self.assertEqual(created.assigned_counselor, self.guidance_profile)
        self.assertEqual(created.status, Intervention.Status.ACTIVE)

    def test_valid_creation_without_review_date_is_unchanged(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )
        response = self.client.post(
            "/api/v1/guidance/interventions/",
            self._payload(),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        created = Intervention.objects.exclude(
            id=self.intervention1.id
        ).get()
        self.assertIsNone(created.target_review_date)

    def test_patching_to_a_reversed_review_date_is_a_bad_request(self):
        """The rule is enforced on update as well as create."""
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )
        response = self.client.patch(
            f"/api/v1/guidance/interventions/{self.intervention1.id}/",
            {"target_review_date": "2000-01-01"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.intervention1.refresh_from_db()
        self.assertIsNone(self.intervention1.target_review_date)


class InterventionStepsTest(GuidanceTestBase):
    def setUp(self):
        super().setUp()
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )

    def test_add_step_to_intervention(self):
        response = self.client.post(
            f"/api/v1/guidance/interventions/{self.intervention1.id}/steps/",
            {
                "title": "Initial Assessment",
                "description": "Conduct initial assessment.",
                "status": "pending",
                "order": 1,
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(InterventionStep.objects.count(), 1)

    def test_list_steps(self):
        InterventionStep.objects.create(
            intervention=self.intervention1,
            title="Step 1",
            description="First step.",
            order=1,
        )
        response = self.client.get(
            f"/api/v1/guidance/interventions/{self.intervention1.id}/steps/"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

    def test_update_step_status_dispatches_notification(self):
        step = InterventionStep.objects.create(
            intervention=self.intervention1,
            title="Parent Meeting",
            description="Meet with parents.",
            status="pending",
            order=1,
        )
        response = self.client.patch(
            f"/api/v1/guidance/interventions/{self.intervention1.id}/steps/{step.id}/",
            {"status": "in_progress"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        notifs = Notification.objects.filter(
            notification_type="INTERVENTION_UPDATE"
        )
        self.assertGreaterEqual(notifs.count(), 1)


class InterventionNotesTest(GuidanceTestBase):
    def setUp(self):
        super().setUp()
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )

    def test_add_progress_note(self):
        response = self.client.post(
            f"/api/v1/guidance/interventions/{self.intervention1.id}/notes/",
            {
                "note_text": "Student showed improvement in behavior.",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        note = ProgressNote.objects.get(id=response.data["id"])
        self.assertEqual(note.recorded_by, self.guidance_profile)

    def test_list_notes(self):
        ProgressNote.objects.create(
            intervention=self.intervention1,
            note_text="Initial note.",
            recorded_by=self.guidance_profile,
        )
        response = self.client.get(
            f"/api/v1/guidance/interventions/{self.intervention1.id}/notes/"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)


class InterventionCompleteTest(GuidanceTestBase):
    def setUp(self):
        super().setUp()
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )

    def test_complete_active_intervention(self):
        response = self.client.post(
            f"/api/v1/guidance/interventions/{self.intervention1.id}/complete/"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.intervention1.refresh_from_db()
        self.assertEqual(self.intervention1.status, "completed")

    def test_completing_intervention_resolves_linked_alert(self):
        response = self.client.post(
            f"/api/v1/guidance/interventions/{self.intervention1.id}/complete/"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.risk_alert1.refresh_from_db()
        self.assertEqual(self.risk_alert1.status, "resolved")

    def test_cannot_complete_non_active_intervention(self):
        self.intervention1.status = "completed"
        self.intervention1.save()
        response = self.client.post(
            f"/api/v1/guidance/interventions/{self.intervention1.id}/complete/"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_intervention_list_scoped_to_assigned_counselor(self):
        # guidance2 should not see intervention assigned to guidance
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance2_user)}"
        )
        response = self.client.get("/api/v1/guidance/interventions/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 0)


# ===========================================================================
# Guidance Report tests
# ===========================================================================


class GuidanceReportTest(GuidanceTestBase):
    def setUp(self):
        super().setUp()
        # Seed additional data for report
        ConsultationRecord.objects.create(
            student=self.student_profile,
            counselor=self.guidance_profile,
            session_date=self.today,
            session_time=time(10, 0),
            session_type="individual_counseling",
            concern_categories=["academic"],
            session_notes="Initial.",
            priority_level="medium",
        )
        InterventionStep.objects.create(
            intervention=self.intervention1,
            title="Assessment",
            description="Initial assessment.",
            status="completed",
            order=1,
        )

    def test_guidance_generates_report(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )
        response = self.client.get(
            f"/api/v1/guidance/reports/student/{self.student_profile.id}/"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["student_name"], "Stu Dent")
        self.assertEqual(response.data["student_id_code"], "STU-GR-001")

    def test_report_contains_behavioral_note_counts(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )
        response = self.client.get(
            f"/api/v1/guidance/reports/student/{self.student_profile.id}/"
        )
        counts = response.data["behavioral_note_counts"]
        self.assertEqual(counts["warning"], 1)
        self.assertEqual(counts["positive"], 1)
        self.assertEqual(counts["incident"], 0)

    def test_report_contains_consultation_summary(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )
        response = self.client.get(
            f"/api/v1/guidance/reports/student/{self.student_profile.id}/"
        )
        summary = response.data["consultation_summary"]
        self.assertEqual(summary["total"], 1)

    def test_report_contains_intervention_summary(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )
        response = self.client.get(
            f"/api/v1/guidance/reports/student/{self.student_profile.id}/"
        )
        summary = response.data["intervention_summary"]
        self.assertEqual(summary["total"], 1)
        self.assertEqual(summary["active"], 1)

    def test_report_contains_risk_alert_history(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )
        response = self.client.get(
            f"/api/v1/guidance/reports/student/{self.student_profile.id}/"
        )
        history = response.data["risk_alert_history"]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["risk_level"], "moderate")

    def test_non_guidance_cannot_access_report(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.faculty_user)}"
        )
        response = self.client.get(
            f"/api/v1/guidance/reports/student/{self.student_profile.id}/"
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


# ===========================================================================
# Guidance records are counselor-owned: read-only for every other role
# ===========================================================================
#
# ``ConsultationRecordViewSet`` and ``RiskAlertViewSet`` gate only
# create/update/partial_update on the counselor role and fall through to
# ``IsAuthenticated`` for everything else. That left ``destroy`` and the three
# RiskAlert status transitions reachable by any authenticated user whose
# queryset contained the row, so a parent could delete their own child's
# counseling record and drive their child's risk alert through the guidance
# workflow. These tests pin the read-only contract for non-counselor roles and
# keep the counselor's own capabilities intact.


class ConsultationWriteRestrictedTest(GuidanceTestBase):
    """Consultations are readable by the subject's parent/student, writable only by guidance."""

    def setUp(self):
        super().setUp()
        self.consultation = ConsultationRecord.objects.create(
            student=self.student_profile,
            counselor=self.guidance_profile,
            session_date=self.today,
            session_time=time(10, 0),
            session_type="individual_counseling",
            concern_categories=["academic"],
            session_notes="Initial consultation.",
            priority_level="medium",
        )
        self.url = f"/api/v1/guidance/consultations/{self.consultation.id}/"

    # -- the reported defect --------------------------------------------

    def test_parent_cannot_delete_own_childs_consultation(self):
        """The reported defect: parent DELETE returned 204 and removed the row."""
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.parent_user)}"
        )
        response = self.client.delete(self.url)

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertTrue(
            ConsultationRecord.objects.filter(pk=self.consultation.pk).exists()
        )

    def test_student_cannot_delete_own_consultation(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.student_user)}"
        )
        response = self.client.delete(self.url)

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertTrue(
            ConsultationRecord.objects.filter(pk=self.consultation.pk).exists()
        )

    def test_parent_cannot_update_childs_consultation(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.parent_user)}"
        )
        response = self.client.patch(
            self.url, {"status": "completed"}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.consultation.refresh_from_db()
        self.assertNotEqual(self.consultation.status, "completed")

    def test_parent_cannot_create_consultation(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.parent_user)}"
        )
        response = self.client.post(
            "/api/v1/guidance/consultations/",
            {
                "student": str(self.student_profile.id),
                "session_date": str(self.today),
                "session_time": "10:00:00",
                "session_type": "individual_counseling",
                "concern_categories": ["academic"],
                "session_notes": "Self-scheduled.",
                "priority_level": "low",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(ConsultationRecord.objects.count(), 1)

    def test_faculty_and_admin_cannot_delete_consultation(self):
        """Guidance has no faculty/admin read path either, so no write path."""
        for user in (self.faculty_user, self.admin_user):
            with self.subTest(role=user.role):
                self.client.credentials(
                    HTTP_AUTHORIZATION=f"Bearer {self._get_token(user)}"
                )
                response = self.client.delete(self.url)
                self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertTrue(
            ConsultationRecord.objects.filter(pk=self.consultation.pk).exists()
        )

    # -- parent read access is preserved --------------------------------

    def test_parent_can_still_read_linked_childs_consultation(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.parent_user)}"
        )
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["id"], str(self.consultation.id))

    def test_parent_cannot_reach_unlinked_students_consultation(self):
        """student2_profile has no ParentStudentLink to this parent."""
        other = ConsultationRecord.objects.create(
            student=self.student2_profile,
            counselor=self.guidance_profile,
            session_date=self.today,
            session_time=time(11, 0),
            session_type="individual_counseling",
            concern_categories=["behavioral"],
            session_notes="Another student.",
            priority_level="medium",
        )
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.parent_user)}"
        )
        response = self.client.get(
            f"/api/v1/guidance/consultations/{other.id}/"
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    # -- counselor capabilities are unchanged ----------------------------

    def test_guidance_can_still_delete_own_consultation(self):
        """DELETE is not removed from the counselor's authority; it is closed to others."""
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )
        response = self.client.delete(self.url)

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(
            ConsultationRecord.objects.filter(pk=self.consultation.pk).exists()
        )


class RiskAlertWriteRestrictedTest(GuidanceTestBase):
    """Risk alerts are readable by the subject's parent/student; only guidance transitions them."""

    def setUp(self):
        super().setUp()
        # GuidanceTestBase seeds risk_alert1 for student_profile. student2_profile
        # has no ParentStudentLink to this parent, so its alert is the out-of-scope
        # row used by the scoping tests below.
        self.unlinked_alert = RiskAlert.objects.create(
            student=self.student2_profile,
            risk_level="high",
            risk_factors=["Conflict with classmate"],
            source="manual",
            status="active",
            generated_at=timezone.now(),
        )
        self.url = f"/api/v1/guidance/risk-alerts/{self.risk_alert1.id}/"

    def _reset(self):
        RiskAlert.objects.filter(pk=self.risk_alert1.pk).update(status="active")

    def _transitions(self):
        return ("acknowledge", "escalate", "resolve")

    # -- the reported defect --------------------------------------------

    def test_parent_cannot_drive_risk_alert_status_transitions(self):
        """The reported defect: all three transitions returned 200 for a parent."""
        for transition in self._transitions():
            with self.subTest(transition=transition):
                self._reset()
                self.client.credentials(
                    HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.parent_user)}"
                )
                response = self.client.post(f"{self.url}{transition}/")

                self.assertEqual(
                    response.status_code, status.HTTP_403_FORBIDDEN
                )
                self.assertEqual(
                    RiskAlert.objects.get(pk=self.risk_alert1.pk).status,
                    "active",
                )

    def test_student_cannot_drive_risk_alert_status_transitions(self):
        for transition in self._transitions():
            with self.subTest(transition=transition):
                self._reset()
                self.client.credentials(
                    HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.student_user)}"
                )
                response = self.client.post(f"{self.url}{transition}/")

                self.assertEqual(
                    response.status_code, status.HTTP_403_FORBIDDEN
                )
                self.assertEqual(
                    RiskAlert.objects.get(pk=self.risk_alert1.pk).status,
                    "active",
                )

    def test_parent_cannot_delete_childs_risk_alert(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.parent_user)}"
        )
        response = self.client.delete(self.url)

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertTrue(RiskAlert.objects.filter(pk=self.risk_alert1.pk).exists())

    def test_parent_cannot_update_childs_risk_alert(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.parent_user)}"
        )
        response = self.client.patch(
            self.url, {"status": "resolved", "risk_level": "low"}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.risk_alert1.refresh_from_db()
        self.assertEqual(self.risk_alert1.status, "active")
        self.assertEqual(self.risk_alert1.risk_level, "moderate")

    def test_parent_cannot_create_risk_alert(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.parent_user)}"
        )
        response = self.client.post(
            "/api/v1/guidance/risk-alerts/",
            {
                "student": str(self.student_profile.id),
                "risk_level": "high",
                "risk_factors": ["Self-reported"],
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(RiskAlert.objects.count(), 2)

    def test_faculty_and_admin_cannot_transition_or_delete(self):
        """
        The counselor gate answers before the queryset, so these are 403 rather
        than the 404 a scoped queryset would produce for a role it excludes.
        """
        for user in (self.faculty_user, self.admin_user):
            for transition in self._transitions():
                with self.subTest(role=user.role, transition=transition):
                    self._reset()
                    self.client.credentials(
                        HTTP_AUTHORIZATION=f"Bearer {self._get_token(user)}"
                    )
                    response = self.client.post(f"{self.url}{transition}/")
                    self.assertEqual(
                        response.status_code, status.HTTP_403_FORBIDDEN
                    )
        self.assertTrue(RiskAlert.objects.filter(pk=self.risk_alert1.pk).exists())
        self.assertEqual(
            RiskAlert.objects.get(pk=self.risk_alert1.pk).status, "active"
        )

    # -- parent read access is preserved --------------------------------

    def test_parent_can_still_read_linked_childs_risk_alert(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.parent_user)}"
        )
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["id"], str(self.risk_alert1.id))

    def test_parent_cannot_reach_unlinked_students_risk_alert(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.parent_user)}"
        )
        response = self.client.get(
            f"/api/v1/guidance/risk-alerts/{self.unlinked_alert.id}/"
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_parent_does_not_see_unlinked_alert_in_the_list(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.parent_user)}"
        )
        response = self.client.get("/api/v1/guidance/risk-alerts/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(
            response.data["results"][0]["id"], str(self.risk_alert1.id)
        )

    # -- counselor capabilities are unchanged ----------------------------

    def test_guidance_can_still_drive_every_transition(self):
        expected = {
            "acknowledge": "under_monitoring",
            "escalate": "escalated",
            "resolve": "resolved",
        }
        for transition, target_status in expected.items():
            with self.subTest(transition=transition):
                self._reset()
                self.client.credentials(
                    HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
                )
                response = self.client.post(f"{self.url}{transition}/")

                self.assertEqual(response.status_code, status.HTTP_200_OK)
                self.assertEqual(
                    RiskAlert.objects.get(pk=self.risk_alert1.pk).status,
                    target_status,
                )

    def test_guidance_can_still_delete_risk_alert(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )
        response = self.client.delete(self.url)

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(RiskAlert.objects.filter(pk=self.risk_alert1.pk).exists())

    def test_anonymous_cannot_transition(self):
        self.client.credentials()
        response = self.client.post(f"{self.url}acknowledge/")

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class GuidanceReportExportTest(GuidanceTestBase):
    """
    FR-032 / TC-GUI-09: the guidance report as a downloadable file.

    The report endpoint predates this pass and returned JSON only. The
    properties worth pinning here are therefore the ones a second rendering
    can break: that the file agrees with the screen, that it is scoped the
    same way, and that an empty section says so rather than disappearing.
    """

    def setUp(self):
        super().setUp()
        ConsultationRecord.objects.create(
            student=self.student_profile,
            counselor=self.guidance_profile,
            session_date=self.today,
            session_time=time(10, 0),
            session_type="individual_counseling",
            concern_categories=["academic"],
            session_notes="Initial.",
            priority_level="medium",
        )
        self.url = (
            f"/api/v1/guidance/reports/student/{self.student_profile.id}/"
        )

    def _as_guidance(self):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self._get_token(self.guidance_user)}"
        )

    def test_csv_export_downloads_with_the_students_id_in_the_filename(self):
        self._as_guidance()

        response = self.client.get(self.url, {"file_format": "csv"})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("text/csv", response["Content-Type"])
        # The sanitizer lowercases and flattens `.` to `_`, so the school ID
        # arrives as `stu-gr-001`. Asserting the raw form would be asserting
        # that the filename guard is not doing its job.
        self.assertIn("stu-gr-001", response["Content-Disposition"])
        disposition = response["Content-Disposition"]
        self.assertTrue(disposition.startswith("attachment;"))
        self.assertIn('.csv"', disposition)
        # Also carries the RFC 5987 form, so it must not be asserted to *end*
        # with the quoted name.
        self.assertIn("filename*=UTF-8''", disposition)

    def test_xlsx_export_downloads(self):
        self._as_guidance()

        response = self.client.get(self.url, {"file_format": "xlsx"})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("spreadsheetml", response["Content-Type"])
        # The XLSX signature: a ZIP container.
        self.assertEqual(response.content[:2], b"PK")

    def test_pdf_export_downloads(self):
        self._as_guidance()

        response = self.client.get(self.url, {"file_format": "pdf"})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(response.content[:5], b"%PDF-")

    def test_the_file_carries_the_same_student_as_the_json(self):
        """
        The whole reason the rows are derived from `report_data` rather than
        re-queried: the file and the screen cannot disagree.
        """
        self._as_guidance()

        json_report = self.client.get(self.url).data
        csv_body = self.client.get(
            self.url, {"file_format": "csv"}
        ).content.decode("utf-8-sig")

        self.assertIn(json_report["student_name"], csv_body)
        self.assertIn(json_report["student_id_code"], csv_body)

    def test_the_file_carries_the_same_counts_as_the_json(self):
        self._as_guidance()

        json_report = self.client.get(self.url).data
        csv_body = self.client.get(
            self.url, {"file_format": "csv"}
        ).content.decode("utf-8-sig")

        self.assertEqual(json_report["consultation_summary"]["total"], 1)
        self.assertIn("Total consultations", csv_body)
        self.assertIn("1 positive, 1 warning, 0 incident", csv_body)

    def test_the_report_carries_both_wellness_and_behavioral_results(self):
        """
        TC-GUI-09: an assessment result the counselor can read must also be in
        the downloadable report. Guidance owns both types, so one file carries
        both rather than a per-type export existing for only one of them.
        """
        from apps.assessments.models import Assessment, AssessmentResult

        wellness = Assessment.objects.create(
            title="Wellness check",
            assessment_type="wellness",
            creator_role="guidance",
            created_by=self.guidance_user,
        )
        behavioral = Assessment.objects.create(
            title="Conduct check",
            assessment_type="behavioral",
            creator_role="guidance",
            created_by=self.guidance_user,
        )
        academic = Assessment.objects.create(
            title="Academic check",
            assessment_type="academic",
            creator_role="faculty",
            created_by=self.faculty_user,
        )
        for assessment, percentage in (
            (wellness, 80),
            (behavioral, 60),
            (academic, 90),
        ):
            AssessmentResult.objects.create(
                assessment=assessment,
                student=self.student_profile,
                status="completed",
                score=percentage // 10,
                total_possible=10,
                percentage=percentage,
                completed_at=timezone.now(),
            )

        self._as_guidance()
        report = self.client.get(self.url).data

        types = {row["assessment_type"] for row in report["assessment_results"]}
        self.assertEqual(types, {"wellness", "behavioral"})

        csv_body = self.client.get(
            self.url, {"file_format": "csv"}
        ).content.decode("utf-8-sig")

        self.assertIn("Assessments", csv_body)
        self.assertIn("Wellness check", csv_body)
        self.assertIn("Conduct check", csv_body)
        # Academic results are faculty's, not this report's.
        self.assertNotIn("Academic check", csv_body)

    def test_an_absent_risk_history_says_so_instead_of_vanishing(self):
        """
        A report with no risk-alerts section looks identical to one from a
        system that does not track them. Those mean very different things.

        The shared fixture creates one alert, so the test clears it rather
        than asserting on a state the fixture never produced.
        """
        RiskAlert.objects.filter(student=self.student_profile).delete()
        self._as_guidance()

        csv_body = self.client.get(
            self.url, {"file_format": "csv"}
        ).content.decode("utf-8-sig")

        self.assertIn("No risk alerts recorded", csv_body)

    def test_an_unsupported_format_is_refused(self):
        self._as_guidance()

        response = self.client.get(self.url, {"file_format": "docx"})

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            response.data["error"]["code"], "UNSUPPORTED_FORMAT"
        )

    def test_json_stays_the_default(self):
        """No `file_format` must not change the original contract."""
        self._as_guidance()

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["student_id_code"], "STU-GR-001")
        self.assertIn("behavioral_note_counts", response.data)

    def test_non_guidance_roles_are_refused_the_file_too(self):
        """Scope is the endpoint's, not a property of the representation."""
        for user in (
            self.student_user,
            self.parent_user,
            self.faculty_user,
            self.admin_user,
        ):
            self.client.credentials(
                HTTP_AUTHORIZATION=f"Bearer {self._get_token(user)}"
            )
            response = self.client.get(
                self.url, {"file_format": "csv"}
            )
            self.assertEqual(
                response.status_code,
                status.HTTP_403_FORBIDDEN,
                f"{user.role} must not export a guidance report",
            )

    def test_the_file_is_a_download(self):
        self._as_guidance()

        disposition = self.client.get(
            self.url, {"file_format": "csv"}
        )["Content-Disposition"]

        self.assertTrue(disposition.startswith("attachment;"))

    def test_every_report_section_is_represented(self):
        """Even the empty ones - see `guidance_report_rows`."""
        self._as_guidance()

        csv_body = self.client.get(
            self.url, {"file_format": "csv"}
        ).content.decode("utf-8-sig")

        for section in (
            "Student",
            "Behavioral notes",
            "Consultations",
            "Interventions",
            "Risk alerts",
        ):
            self.assertIn(section, csv_body, f"missing section: {section}")


class GuidanceStudentDirectoryTest(GuidanceTestBase):
    """
    The caseload directory, computed on the server.

    The page used to fetch five complete lists and add them up in the
    browser. These tests pin the answer the server now gives, and the
    visibility rules it has to keep: the counselor's own consultations and
    interventions, everyone's risk alerts, and the results of the
    assessments the counselor created.
    """

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.guidance_user)
        # The shared fixtures give the first student a risk alert and an
        # intervention. The counts here are about this endpoint, so the
        # fixtures' records are cleared and each test states its own.
        RiskAlert.objects.all().delete()
        ConsultationRecord.objects.all().delete()
        Intervention.objects.all().delete()
        BehavioralNote.objects.all().delete()

    def _directory(self):
        response = self.client.get("/api/v1/guidance/students/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return {row["id"]: row for row in response.data["students"]}

    def test_a_student_with_activity_is_listed_with_the_counts(self):
        RiskAlert.objects.create(
            student=self.student_profile,
            risk_level="high",
            risk_factors=[],
            source="manual",
            status="active",
            generated_at=timezone.now(),
        )
        ConsultationRecord.objects.create(
            student=self.student_profile,
            counselor=self.guidance_profile,
            session_date=self.today,
            session_time=time(10, 0),
            session_type="individual_counseling",
            concern_categories=["academic"],
            session_notes="Discussed academic performance.",
            priority_level="medium",
        )

        rows = self._directory()

        self.assertEqual(list(rows), [str(self.student_profile.id)])
        row = rows[str(self.student_profile.id)]
        self.assertEqual(row["name"], "Stu Dent")
        self.assertEqual(row["code"], "STU-GR-001")
        self.assertEqual(row["openAlertCount"], 1)
        self.assertEqual(row["consultationCount"], 1)
        self.assertEqual(row["interventionCount"], 0)
        self.assertEqual(row["resultCount"], 0)
        self.assertEqual(row["atRiskLevel"], "high")

    def test_section_and_grade_level_are_reported(self):
        RiskAlert.objects.create(
            student=self.student_profile,
            risk_level="high",
            risk_factors=[],
            source="manual",
            status="active",
            generated_at=timezone.now(),
        )

        row = self._directory()[str(self.student_profile.id)]

        self.assertEqual(row["section"], "Einstein")
        self.assertEqual(row["gradeLevel"], "Grade 7")

    def test_only_open_alerts_count(self):
        for status_value, level in (("active", "high"), ("resolved", "high")):
            RiskAlert.objects.create(
                student=self.student_profile,
                risk_level=level,
                risk_factors=[],
                source="manual",
                status=status_value,
                generated_at=timezone.now(),
            )

        row = self._directory()[str(self.student_profile.id)]

        self.assertEqual(row["openAlertCount"], 1)
        self.assertEqual(row["atRiskLevel"], "high")

    def test_high_risk_wins_over_moderate(self):
        for level in ("moderate", "high"):
            RiskAlert.objects.create(
                student=self.student_profile,
                risk_level=level,
                risk_factors=[],
                source="manual",
                status="active",
                generated_at=timezone.now(),
            )

        row = self._directory()[str(self.student_profile.id)]

        self.assertEqual(row["atRiskLevel"], "high")

    def test_a_low_alert_does_not_flag_the_student(self):
        RiskAlert.objects.create(
            student=self.student_profile,
            risk_level="low",
            risk_factors=[],
            source="manual",
            status="active",
            generated_at=timezone.now(),
        )

        row = self._directory()[str(self.student_profile.id)]

        self.assertIsNone(row["atRiskLevel"])

    def test_another_counselors_consultation_is_not_in_the_directory(self):
        ConsultationRecord.objects.create(
            student=self.student_profile,
            counselor=self.guidance2_profile,
            session_date=self.today,
            session_time=time(10, 0),
            session_type="individual_counseling",
            concern_categories=["academic"],
            session_notes="A colleague's session.",
            priority_level="medium",
        )

        # The student is in nobody's caseload as far as this counselor is
        # concerned: a colleague's session is not this counselor's activity.
        self.assertEqual(self._directory(), {})

    def test_a_student_with_only_a_behavioural_note_is_not_listed(self):
        BehavioralNote.objects.create(
            student=self.student_profile,
            recorded_by=self.faculty_profile,
            note_type="positive",
            note_text="Helped a classmate.",
            date_recorded=self.today,
        )

        # A note is not an activity type: it contributes to a student who
        # has activity, and on its own it is not a caseload entry.
        self.assertEqual(self._directory(), {})

    def test_the_latest_activity_is_the_latest_across_the_sources(self):
        RiskAlert.objects.create(
            student=self.student_profile,
            risk_level="high",
            risk_factors=[],
            source="manual",
            status="active",
            generated_at=timezone.now(),
        )
        ConsultationRecord.objects.create(
            student=self.student_profile,
            counselor=self.guidance_profile,
            session_date=self.today + timedelta(days=5),
            session_time=time(10, 0),
            session_type="individual_counseling",
            concern_categories=["academic"],
            session_notes="Later session.",
            priority_level="medium",
        )

        row = self._directory()[str(self.student_profile.id)]

        self.assertEqual(
            row["latestActivity"],
            (self.today + timedelta(days=5)).isoformat(),
        )

    def test_the_endpoint_is_guidance_only(self):
        self.client.force_authenticate(self.faculty_user)

        response = self.client.get("/api/v1/guidance/students/")

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


class GuidanceInterventionStrategiesTest(GuidanceTestBase):
    """The guidance-facing recommendation list built from recorded patterns."""

    URL = "/api/v1/guidance/intervention-strategies/"

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.guidance_user)

    def _make_student(self, code, first="Test", last="Student"):
        user = User.objects.create_user(
            email=f"{code.lower()}@test.com",
            password="pass12345",
            first_name=first,
            last_name=last,
            role="student",
        )
        profile = StudentProfile.objects.create(
            user=user,
            student_id=code,
            enrollment_date="2025-06-01",
            section=self.section_a,
            grade_level=self.g7,
        )
        Enrollment.objects.create(
            student=profile,
            section=self.section_a,
            academic_year=self.ay,
            date_enrolled="2025-06-01",
        )
        return profile

    def _recommendations(self, **params):
        response = self.client.get(self.URL, params)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return response.data

    def test_guidance_gets_patterns_and_strategies_without_writing(self):
        before = (
            RiskAlert.objects.count(),
            Intervention.objects.count(),
            BehavioralNote.objects.count(),
        )

        payload = self._recommendations()

        rows = {row["student_id"]: row for row in payload["recommendations"]}
        self.assertEqual(
            set(rows), {"STU-GR-001", "STU-GR-002"}
        )
        row = rows["STU-GR-001"]
        self.assertEqual(row["id"], str(self.student_profile.id))
        self.assertEqual(row["name"], "Stu Dent")
        self.assertEqual(row["section"], "Einstein")
        self.assertEqual(row["grade_level"], "Grade 7")
        self.assertEqual(row["priority"], "moderate")
        self.assertEqual(row["review_in_days"], 14)
        self.assertIn("address the moderate risk alert", row["goal"])
        self.assertTrue(
            all(
                {"order", "owner", "timeframe"}.issubset(strategy)
                for strategy in row["strategies"]
            )
        )
        self.assertEqual(row["strategies"][0]["order"], 1)
        self.assertEqual(
            {pattern["kind"] for pattern in row["patterns"]},
            {"risk", "behavior"},
        )
        titles = [strategy["title"] for strategy in row["strategies"]]
        self.assertIn("Same-week check-in and family contact", titles)
        self.assertIn(
            "Classroom check-in/check-out and a behavior contract", titles
        )
        self.assertIn("Review the existing active intervention first", titles)
        for strategy in row["strategies"]:
            if strategy["title"].startswith("Review the existing"):
                self.assertEqual(strategy["owner"], "Assigned counselor")
                self.assertEqual(strategy["timeframe"], "Before next review")
        self.assertEqual(
            before,
            (
                RiskAlert.objects.count(),
                Intervention.objects.count(),
                BehavioralNote.objects.count(),
            ),
        )

    def test_other_roles_cannot_read_recommendations(self):
        for user in (
            self.faculty_user,
            self.student_user,
            self.parent_user,
            self.admin_user,
        ):
            self.client.force_authenticate(user)
            response = self.client.get(self.URL)
            self.assertEqual(
                response.status_code,
                status.HTTP_403_FORBIDDEN,
                user.role,
            )

    def test_post_is_not_allowed(self):
        response = self.client.post(self.URL, {})
        self.assertEqual(
            response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED
        )

    def test_attendance_alone_is_not_a_recommendation(self):
        student = self._make_student("STU-GR-003")
        AttendanceRecord.objects.create(
            student=student,
            section=self.section_a,
            date=self.today,
            status="absent",
            recorded_by=self.faculty_profile,
        )

        rows = {
            row["student_id"] for row in self._recommendations()["recommendations"]
        }

        self.assertNotIn("STU-GR-003", rows)

    def test_attendance_supports_a_student_flagged_another_way(self):
        AttendanceRecord.objects.create(
            student=self.student_profile,
            section=self.section_a,
            date=self.today,
            status="late",
            recorded_by=self.faculty_profile,
        )

        rows = {
            row["student_id"]: row
            for row in self._recommendations()["recommendations"]
        }

        row = rows["STU-GR-001"]
        kinds = {pattern["kind"] for pattern in row["patterns"]}
        self.assertIn("attendance", kinds)
        titles = [strategy["title"] for strategy in row["strategies"]]
        self.assertIn("Attendance monitoring", titles)

    def test_a_low_alert_alone_is_not_listed(self):
        student = self._make_student("STU-GR-004")
        RiskAlert.objects.create(
            student=student,
            risk_level="low",
            risk_factors=[],
            source="manual",
            status="active",
            generated_at=timezone.now(),
        )

        rows = {
            row["student_id"] for row in self._recommendations()["recommendations"]
        }

        self.assertNotIn("STU-GR-004", rows)

    def test_a_failing_finalized_grade_is_recommended_and_marks_high_priority(self):
        student = self._make_student("STU-GR-005", first="Grace", last="Hopper")
        period = GradingPeriod.objects.create(
            academic_year=self.ay,
            name="1st Quarter",
            order=1,
            start_date="2025-06-01",
            end_date="2025-08-31",
        )
        Grade.objects.create(
            student=student,
            subject_assignment=self.sa_math,
            grading_period=period,
            score=60,
            status="finalized",
            encoded_by=self.faculty_profile,
        )

        rows = self._recommendations()["recommendations"]
        row = next(row for row in rows if row["student_id"] == "STU-GR-005")

        self.assertEqual(row["priority"], "high")
        academic = next(
            pattern for pattern in row["patterns"] if pattern["kind"] == "academic"
        )
        self.assertEqual(academic["subjects"], ["Mathematics"])
        self.assertEqual(rows[0]["student_id"], "STU-GR-005")
        self.assertEqual(rows[0]["review_in_days"], 7)
        self.assertIn("raise grades in Mathematics", row["goal"])

    def test_a_high_alert_ranks_above_a_moderate_one(self):
        student = self._make_student("STU-GR-006", first="Alan", last="Turing")
        RiskAlert.objects.create(
            student=student,
            risk_level="high",
            risk_factors=[],
            source="manual",
            status="active",
            generated_at=timezone.now(),
        )

        rows = self._recommendations()["recommendations"]

        self.assertEqual(rows[0]["student_id"], "STU-GR-006")
        self.assertEqual(rows[0]["priority"], "high")

    def test_term_filter_scopes_and_echoes_the_term(self):
        past_term = AcademicTerm.objects.create(
            name="Past Term",
            academic_year="2024-2025",
            start_date=self.today - timedelta(days=365),
            end_date=self.today - timedelta(days=300),
        )

        payload = self._recommendations(term_id=str(past_term.id))

        self.assertEqual(payload["term"], "Past Term")
        # The behavioral incident is outside the past term, so student 2 has no
        # substantive pattern in scope. The untagged open alert still applies.
        rows = {row["student_id"]: row for row in payload["recommendations"]}
        self.assertEqual(set(rows), {"STU-GR-001"})
        self.assertNotIn(
            "behavior", {pattern["kind"] for pattern in rows["STU-GR-001"]["patterns"]}
        )

    def test_invalid_or_unknown_term_is_rejected(self):
        for raw in ("not-a-uuid", "00000000-0000-0000-0000-000000000000"):
            response = self.client.get(self.URL, {"term_id": raw})
            self.assertEqual(
                response.status_code, status.HTTP_400_BAD_REQUEST, raw
            )


class GuidanceInterventionDraftTest(GuidanceInterventionStrategiesTest):
    """
    The optional assistant wording for one student's plan.

    Same reviewed steps; only each reason may be reworded, from a de-identified
    summary of the recorded patterns. Nothing is written.
    """

    def _draft_url(self, student=None):
        student = student or self.student_profile
        return f"{self.URL}{student.id}/draft/"

    def test_draft_returns_the_assistant_wording_without_the_record(self):
        from apps.chatbot import interventions

        captured = {}

        def fake_generate_json(*, prompt, schema, system_instruction):
            captured["prompt"] = prompt
            captured["schema"] = schema
            return {
                "strategies": [
                    {
                        "rule": "risk",
                        "reason": "the moderate alert has been open a while",
                    },
                    # Not justified by the records: dropped, not added.
                    {"rule": "attendance", "reason": "absences on record"},
                ]
            }

        with mock.patch.object(interventions, "gemini_client") as fake_gemini:
            fake_gemini.configured.return_value = True
            fake_gemini.generate_json.side_effect = fake_generate_json
            response = self.client.post(self._draft_url())

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["source"], "gemini")
        by_rule = {row["rule"]: row for row in response.data["strategies"]}

        self.assertEqual(
            by_rule["risk"]["reason"],
            "the moderate alert has been open a while",
        )
        self.assertEqual(
            by_rule["risk"]["title"], "Same-week check-in and family contact"
        )
        self.assertEqual(by_rule["risk"]["owner"], "Guidance counselor")
        self.assertEqual(by_rule["risk"]["timeframe"], "Within 7 days")
        self.assertNotIn("attendance", by_rule)

        # What left the server: counts, a level and subject names only.
        prompt = captured["prompt"]
        self.assertIn("moderate", prompt)
        for secret in (
            "Stu Dent",
            "STU-GR-001",
            "Disruptive behavior in class.",
            "Guid Ance",
        ):
            self.assertNotIn(secret, prompt)

    def test_draft_falls_back_to_the_reviewed_wording(self):
        from apps.chatbot import interventions

        with mock.patch.object(interventions, "gemini_client") as fake_gemini:
            fake_gemini.configured.return_value = False
            response = self.client.post(self._draft_url())

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["source"], "deterministic")
        self.assertTrue(response.data["strategies"])
        self.assertTrue(
            all(
                row["source"] == "deterministic"
                for row in response.data["strategies"]
            )
        )

    def test_draft_writes_nothing(self):
        before = (
            RiskAlert.objects.count(),
            Intervention.objects.count(),
            BehavioralNote.objects.count(),
        )

        self.client.post(self._draft_url())

        self.assertEqual(
            before,
            (
                RiskAlert.objects.count(),
                Intervention.objects.count(),
                BehavioralNote.objects.count(),
            ),
        )

    def test_draft_is_guidance_only(self):
        for user in (
            self.faculty_user,
            self.student_user,
            self.parent_user,
            self.admin_user,
        ):
            self.client.force_authenticate(user)
            response = self.client.post(self._draft_url())
            self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_unknown_student_is_not_found(self):
        response = self.client.post(
            f"{self.URL}00000000-0000-0000-0000-000000000000/draft/"
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_unknown_term_is_rejected(self):
        response = self.client.post(f"{self._draft_url()}?term_id=not-a-uuid")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
