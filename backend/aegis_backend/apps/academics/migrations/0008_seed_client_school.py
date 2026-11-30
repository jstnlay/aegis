"""
The client school's own structure, present before its first workbook upload.

The Render build runs ``manage.py migrate`` on every deploy but deliberately
does not run ``seed_qa_dataset`` (it writes a whole synthetic school) or
``provision_client_school`` (a management command, i.e. a shell on the host).
An Electronic Class Record import, however, resolves the section, the subject
assignment and the learner's enrollment against the database -- the import
never invents a section, because a name that matches nothing would otherwise
become a silent new row rather than an error.  So the structure the school's
workbooks name has to be here before the first upload, and a migration is the
only place guaranteed to run on the deployed service without anyone running a
command.

This seeds configuration, not learner data: the academic year, its calendar,
the grade levels, the eight learning areas per level, one section per client
class, its adviser account, and one subject assignment per learning area per
section.  It writes no learner, grade, remark or attendance row -- those
arrive only through the import pipeline, which is the path the school uses.

It mirrors ``apps/accounts/management/commands/provision_client_school.py``,
which stays as the interactive way to (re)apply the same structure on a shell.
The two must be kept in step; the values below are inlined rather than
imported, as a migration must not depend on application code that moves.

Re-running is a no-op: every row is matched on its natural key.  The adviser
accounts take the password from ``QA_SHARED_PASSWORD`` when the build's
environment supplies one (the same variable ``provision_qa_accounts`` reads),
and are otherwise left without a usable password -- a correct staff record with
no credential yet.

The test suite sets ``SEED_CLIENT_SCHOOL`` off, so this does not run when the
test database is built: those fixtures count over an empty academic database.
``apps/academics/tests_client_school.py`` calls the seeding function below
directly, so the logic stays covered.
"""

import os

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.db import migrations

#: The SY the client's workbooks cover and the official calendar inside it.
#: Kept in step with ``seed_qa_dataset`` and the terms seeded by
#: ``0006_seed_default_academic_terms``.
ACADEMIC_YEAR_NAME = "2026-2027"
ACADEMIC_YEAR_START = (2026, 6, 8)
ACADEMIC_YEAR_END = (2027, 4, 8)
GRADING_PERIODS = (
    ("Term 1", 1, (2026, 6, 8), (2026, 9, 15)),
    ("Term 2", 2, (2026, 9, 16), (2026, 12, 18)),
    ("Term 3", 3, (2027, 1, 4), (2027, 4, 8)),
)

#: (level number, level name).
GRADE_LEVELS = ((7, "Grade 7"), (8, "Grade 8"), (9, "Grade 9"), (10, "Grade 10"))

#: The eight DepEd JHS core learning areas: (code, name).  The subject codes
#: are what the ECR reader emits (``FIL-7`` and its siblings).
LEARNING_AREAS = (
    ("FIL", "Filipino"),
    ("ENG", "English"),
    ("MATH", "Mathematics"),
    ("AP", "Araling Panlipunan"),
    ("SCI", "Science"),
    ("TLE", "Technology and Livelihood Education"),
    ("MAPEH", "MAPEH"),
    ("ESP", "Edukasyon sa Pagpapakatao"),
)

#: The client school: (section name, level number, adviser first, adviser last,
#: employee id, email local part).  The adviser names are the ones the
#: workbooks carry in their summary header.
CLIENT_SECTIONS = (
    ("Timothy", 7, "Gerald", "Gutierrez", "CLT-F001", "gerald.gutierrez"),
    ("Ephesians", 8, "Cirila", "Cuevas", "CLT-F002", "cirila.cuevas"),
    ("Daniel", 9, "Brian Jasper", "Garcia", "CLT-F003", "brian.garcia"),
    ("Daniel", 10, "Gihan Myles", "Gupong", "CLT-F004", "gihan.gupong"),
)

#: Mail domain for the adviser accounts.  Not routable: these are demo logins.
CLIENT_EMAIL_DOMAIN = "hccsi.aegis.local"

#: The shared password variable the build already sets for the QA logins.
PASSWORD_ENV_VAR = "QA_SHARED_PASSWORD"


def seed_client_school(apps, schema_editor):
    from datetime import date

    # The test suite sets this off (see config/settings/test.py): its fixtures
    # count over an empty academic database.  A deployed build leaves it on.
    if not getattr(settings, "SEED_CLIENT_SCHOOL", True):
        return

    AcademicYear = apps.get_model("academics", "AcademicYear")
    GradingPeriod = apps.get_model("academics", "GradingPeriod")
    GradeLevel = apps.get_model("academics", "GradeLevel")
    Section = apps.get_model("academics", "Section")
    Subject = apps.get_model("academics", "Subject")
    SubjectAssignment = apps.get_model("academics", "SubjectAssignment")
    User = apps.get_model("accounts", "User")
    FacultyProfile = apps.get_model("accounts", "FacultyProfile")

    academic_year, _created = AcademicYear.objects.get_or_create(
        name=ACADEMIC_YEAR_NAME,
        defaults={
            "start_date": date(*ACADEMIC_YEAR_START),
            "end_date": date(*ACADEMIC_YEAR_END),
            "is_current": True,
        },
    )

    for name, order, start, end in GRADING_PERIODS:
        GradingPeriod.objects.get_or_create(
            academic_year=academic_year,
            name=name,
            defaults={
                "order": order,
                "start_date": date(*start),
                "end_date": date(*end),
            },
        )

    grade_levels = {}
    for level_number, level_name in GRADE_LEVELS:
        level, created = GradeLevel.objects.get_or_create(
            level_number=level_number, defaults={"name": level_name}
        )
        if not created and level.name != level_name:
            level.name = level_name
            level.save(update_fields=["name"])
        grade_levels[level_number] = level

    subjects = {}
    for level_number, grade_level in grade_levels.items():
        for code, subject_name in LEARNING_AREAS:
            subject, _created = Subject.objects.get_or_create(
                code=f"{code}-{level_number}",
                defaults={"name": subject_name, "grade_level": grade_level},
            )
            subjects[(level_number, code)] = subject

    # The build sets the same shared secret the QA logins use.  Without it the
    # accounts are created without a usable password rather than a blank one.
    shared_password = os.environ.get(PASSWORD_ENV_VAR)

    for name, level_number, first, last, employee_id, email_local in CLIENT_SECTIONS:
        user, _created = User.objects.get_or_create(
            email=f"{email_local}@{CLIENT_EMAIL_DOMAIN}",
            defaults={
                "first_name": first,
                "last_name": last,
                "role": "faculty",
                "is_active": True,
                # Hashed per account, so no two share a salt.
                "password": make_password(shared_password or None),
            },
        )

        profile, _created = FacultyProfile.objects.get_or_create(
            user=user,
            defaults={"employee_id": employee_id, "department": "Junior High School"},
        )

        section, _created = Section.objects.get_or_create(
            name=name,
            grade_level=grade_levels[level_number],
            academic_year=academic_year,
            defaults={"adviser": profile},
        )
        if section.adviser_id != profile.id:
            section.adviser = profile
            section.save(update_fields=["adviser"])
        if not profile.is_adviser or profile.advisory_section_id != section.id:
            profile.is_adviser = True
            profile.advisory_section = section
            profile.save(update_fields=["is_adviser", "advisory_section"])

        for code, _subject_name in LEARNING_AREAS:
            SubjectAssignment.objects.get_or_create(
                subject=subjects[(level_number, code)],
                section=section,
                academic_year=academic_year,
                defaults={"faculty": profile},
            )


def unseed_client_school(apps, schema_editor):
    # Learners, grades and enrollments point at these rows with on_delete
    # PROTECT, so a rollback leaves the structure in place rather than failing
    # mid-migrate.  The command that mirrors this migration can rebuild it.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("academics", "0007_alter_grade_remarks"),
    ]

    operations = [
        migrations.RunPython(seed_client_school, unseed_client_school),
    ]
