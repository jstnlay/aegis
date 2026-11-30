"""
The client school is seeded by the migration, in step with the command.

The ECR import refuses to invent a section, so the structure the client's
workbooks name has to be present before the first upload.  It arrives through
``academics/0008_seed_client_school`` -- the deploy's own ``migrate`` step --
because the build never runs ``provision_client_school`` (a shell on the host)
or ``seed_qa_dataset`` (a synthetic school).

The migration inlines its data, as a migration must not import application
code that moves, so it duplicates constants that live in two other modules.
The duplication is the risk: a section renamed in one place and not the other
would seed a school the workbooks cannot resolve into.  The drift test below
is the guard.

``config.settings.test`` sets ``SEED_CLIENT_SCHOOL`` off, so the migration does
not run when the test database is built -- the suite's other fixtures count
over an empty academic database.  This module calls the migration's own seeding
function instead, which is the same code the deploy runs.
"""

import importlib
import os
from datetime import date
from unittest import mock

from django.apps import apps as global_apps
from django.test import TestCase, override_settings

from apps.academics.models import AcademicYear, Section, SubjectAssignment
from apps.accounts.management.commands import provision_client_school as command
from apps.accounts.management.commands import seed_qa_dataset as seed
from apps.accounts.management.commands.provision_qa_accounts import PASSWORD_ENV_VAR
from apps.accounts.models import StudentProfile

#: The migration's own module, not a copy of its logic.
MIGRATION = importlib.import_module("apps.academics.migrations.0008_seed_client_school")

VALID_SHARED_PASSWORD = "QaShared-9xKq-2026"

#: One subject assignment per learning area per class.
LEARNING_AREA_COUNT = 8


class ClientSchoolSeedingTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        # The test settings keep the flag off (see config/settings/test.py);
        # this test is the one that exercises the seeding, so it turns it on.
        with override_settings(SEED_CLIENT_SCHOOL=True), mock.patch.dict(
            os.environ, {PASSWORD_ENV_VAR: VALID_SHARED_PASSWORD}, clear=False
        ):
            MIGRATION.seed_client_school(global_apps, None)

    def test_it_creates_a_section_per_class_with_its_adviser(self):
        academic_year = AcademicYear.objects.get(name=seed.ACADEMIC_YEAR_NAME)
        self.assertTrue(academic_year.is_current)

        for name, level_number, first, last, _employee_id, email_local in (
            command.CLIENT_SECTIONS
        ):
            section = Section.objects.get(
                name=name,
                grade_level__level_number=level_number,
                academic_year=academic_year,
            )
            self.assertIsNotNone(section.adviser)
            self.assertEqual(section.adviser.user.first_name, first)
            self.assertEqual(section.adviser.user.last_name, last)
            self.assertEqual(
                section.adviser.user.email,
                f"{email_local}@{command.CLIENT_EMAIL_DOMAIN}",
            )
            self.assertTrue(section.adviser.is_adviser)
            self.assertEqual(section.adviser.advisory_section_id, section.id)

    def test_every_learning_area_is_taught_in_every_class(self):
        for name, level_number, *_rest in command.CLIENT_SECTIONS:
            assignments = SubjectAssignment.objects.filter(
                section__name=name,
                section__grade_level__level_number=level_number,
            )
            self.assertEqual(assignments.count(), LEARNING_AREA_COUNT)
            for assignment in assignments:
                self.assertEqual(
                    assignment.faculty_id,
                    assignment.section.adviser_id,
                    "a class is taught by its own adviser",
                )

    def test_it_writes_no_learner_record(self):
        self.assertEqual(StudentProfile.objects.count(), 0)

    def test_the_adviser_can_sign_in_with_the_shared_password(self):
        adviser = command.CLIENT_SECTIONS[0]
        user = Section.objects.get(
            name=adviser[0], grade_level__level_number=adviser[1]
        ).adviser.user
        self.assertTrue(user.has_usable_password())
        self.assertTrue(user.check_password(VALID_SHARED_PASSWORD))

    def test_running_twice_changes_nothing(self):
        """A redeploy re-runs every migration; the second pass is a no-op."""
        before = (
            Section.objects.count(),
            SubjectAssignment.objects.count(),
            AcademicYear.objects.count(),
        )
        with override_settings(SEED_CLIENT_SCHOOL=True):
            MIGRATION.seed_client_school(global_apps, None)
        self.assertEqual(
            (
                Section.objects.count(),
                SubjectAssignment.objects.count(),
                AcademicYear.objects.count(),
            ),
            before,
        )


class ClientSchoolSeedingDisabledTest(TestCase):
    """With the flag off -- the test default -- the seeding writes nothing."""

    def test_it_does_nothing_when_the_flag_is_off(self):
        MIGRATION.seed_client_school(global_apps, None)

        self.assertFalse(Section.objects.exists())
        self.assertFalse(AcademicYear.objects.exists())


class ClientSchoolDataDriftTest(TestCase):
    """The migration's inlined data still matches the command and the seed."""

    def test_the_sections_and_their_advisers_match(self):
        self.assertEqual(MIGRATION.CLIENT_SECTIONS, command.CLIENT_SECTIONS)
        self.assertEqual(
            MIGRATION.CLIENT_EMAIL_DOMAIN, command.CLIENT_EMAIL_DOMAIN
        )

    def test_the_grade_levels_match(self):
        self.assertEqual(MIGRATION.GRADE_LEVELS, command.CLIENT_GRADE_LEVELS)

    def test_the_learning_areas_match(self):
        self.assertEqual(MIGRATION.LEARNING_AREAS, seed.LEARNING_AREAS)

    def test_the_calendar_matches(self):
        self.assertEqual(MIGRATION.ACADEMIC_YEAR_NAME, seed.ACADEMIC_YEAR_NAME)
        self.assertEqual(
            date(*MIGRATION.ACADEMIC_YEAR_START), seed.ACADEMIC_YEAR_START
        )
        self.assertEqual(date(*MIGRATION.ACADEMIC_YEAR_END), seed.ACADEMIC_YEAR_END)

        migration_periods = [
            (name, order) for name, order, _start, _end in MIGRATION.GRADING_PERIODS
        ]
        seed_periods = [
            (name, order) for name, order, _start, _end in seed.GRADING_PERIODS
        ]
        self.assertEqual(migration_periods, seed_periods)

        for name, _order, start, end in MIGRATION.GRADING_PERIODS:
            expected = next(
                period for period in seed.GRADING_PERIODS if period[0] == name
            )
            self.assertEqual(date(*start), expected[2])
            self.assertEqual(date(*end), expected[3])
