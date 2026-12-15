"""Tests for the ``backfill_attendance`` management command."""

from datetime import date
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from apps.academics.models import (
    AcademicTerm,
    AcademicYear,
    Enrollment,
    GradeLevel,
    Section,
    Subject,
    SubjectAssignment,
)
from apps.accounts.models import FacultyProfile, StudentProfile
from apps.attendance.models import AttendanceRecord

User = get_user_model()


class BackfillAttendanceTest(TestCase):
    def setUp(self):
        self.ay = AcademicYear.objects.create(
            name="2024-2025",
            start_date=date(2024, 6, 3),
            end_date=date(2024, 8, 30),
            is_current=True,
        )
        self.term = AcademicTerm.objects.create(
            name="Term 1",
            academic_year=self.ay.name,
            start_date=date(2024, 6, 3),
            end_date=date(2024, 8, 30),
            is_active=True,
        )
        self.level = GradeLevel.objects.create(name="Grade 7", level_number=7)

        faculty_user = User.objects.create_user(
            email="faculty_bf@test.com",
            password="pass12345",
            first_name="Fac",
            last_name="Bf",
            role="faculty",
        )
        self.faculty = FacultyProfile.objects.create(
            user=faculty_user, employee_id="EMP-BF-001"
        )
        second_user = User.objects.create_user(
            email="faculty_bf2@test.com",
            password="pass12345",
            first_name="Fac",
            last_name="Bf2",
            role="faculty",
        )
        self.second_faculty = FacultyProfile.objects.create(
            user=second_user, employee_id="EMP-BF-002"
        )

        self.section = Section.objects.create(
            name="Einstein",
            grade_level=self.level,
            academic_year=self.ay,
            adviser=self.faculty,
        )
        self.student = self._student("BF-001", "Student One", self.section)

        self.unadvised = Section.objects.create(
            name="Newton",
            grade_level=self.level,
            academic_year=self.ay,
        )
        subject = Subject.objects.create(
            name="Mathematics", code="MATH-BF-7", grade_level=self.level
        )
        SubjectAssignment.objects.create(
            subject=subject,
            faculty=self.second_faculty,
            section=self.unadvised,
            academic_year=self.ay,
        )
        self.student_two = self._student("BF-002", "Student Two", self.unadvised)

        self.orphan = Section.objects.create(
            name="Curie",
            grade_level=self.level,
            academic_year=self.ay,
        )
        self.student_three = self._student("BF-003", "Student Three", self.orphan)

    def _student(self, student_id, first_name, section):
        user = User.objects.create_user(
            email=f"{student_id}@test.com",
            password="pass12345",
            first_name=first_name,
            last_name="Test",
            role="student",
        )
        profile = StudentProfile.objects.create(
            user=user,
            student_id=student_id,
            grade_level=self.level,
            section=section,
            enrollment_date=date(2024, 6, 3),
        )
        Enrollment.objects.create(
            student=profile,
            section=section,
            academic_year=self.ay,
            date_enrolled=date(2024, 6, 3),
        )
        return profile

    def _run(self):
        out = StringIO()
        call_command("backfill_attendance", stdout=out)
        return out.getvalue()

    def test_backfills_every_weekday_month_and_preserves_existing(self):
        # Same learner is also enrolled in the advised section: one row per day.
        Enrollment.objects.create(
            student=self.student,
            section=self.unadvised,
            academic_year=self.ay,
            date_enrolled=date(2024, 6, 3),
        )
        existing = AttendanceRecord.objects.create(
            student=self.student,
            section=self.section,
            date=date(2024, 6, 3),
            status=AttendanceRecord.Status.ABSENT,
            recorded_by=self.faculty,
        )

        self._run()

        term_days = [
            day
            for day in AttendanceRecord.objects.filter(
                student=self.student, term=self.term
            ).values_list("date", flat=True)
        ]
        self.assertEqual(len(term_days), len(set(term_days)))
        self.assertEqual(
            {day.strftime("%Y-%m") for day in term_days},
            {"2024-06", "2024-07", "2024-08"},
        )
        self.assertTrue(all(day.weekday() < 5 for day in term_days))
        self.assertEqual(
            AttendanceRecord.objects.get(pk=existing.pk).status,
            AttendanceRecord.Status.ABSENT,
        )
        # Two enrolled learners; the unstaffed section is skipped.
        self.assertEqual(
            AttendanceRecord.objects.filter(student=self.student_three).count(),
            0,
        )
        # A learner with two sections gets exactly one row per date, preferring
        # the section that has an adviser.
        first_day = date(2024, 6, 3)
        dual = AttendanceRecord.objects.get(
            student=self.student, date=first_day
        )
        self.assertEqual(dual.section, self.section)
        # Unadvised section falls back to its assigned faculty member.
        fallback = AttendanceRecord.objects.get(
            student=self.student_two, date=first_day
        )
        self.assertEqual(fallback.section, self.unadvised)
        self.assertEqual(fallback.recorded_by, self.second_faculty)

        created = AttendanceRecord.objects.count()
        self._run()
        self.assertEqual(AttendanceRecord.objects.count(), created)

    def test_statuses_are_deterministic(self):
        self._run()
        statuses = dict(
            AttendanceRecord.objects.filter(student=self.student).values_list(
                "date", "status"
            )
        )
        AttendanceRecord.objects.filter(student=self.student).delete()
        self._run()
        again = dict(
            AttendanceRecord.objects.filter(student=self.student).values_list(
                "date", "status"
            )
        )
        self.assertEqual(statuses, again)
