"""
The three global terms every dashboard filters by, present out of the box.

Without them the header term selector has nothing to offer and every page falls
back to "all terms" -- it cannot be pinned to a term, and an import cannot be
tagged.  The build runs ``manage.py migrate`` on every deploy but does not run
``seed_qa_dataset`` (that command writes a whole synthetic school, which must
not land on a real client), so the calendar belongs here: configuration, not
QA data.

This is the same SY 2026-2027 three-term calendar ``seed_qa_dataset`` and
``provision_client_school`` already use.  Re-running is a no-op: the rows are
matched on (name, academic_year).
"""

from datetime import date

from django.db import migrations

#: (name, start_date, end_date) -- the official SY 2026-2027 basic education
#: calendar.  Kept in step with ``seed_qa_dataset.GRADING_PERIODS``.
TERMS = (
    ("Term 1", date(2026, 6, 8), date(2026, 9, 15)),
    ("Term 2", date(2026, 9, 16), date(2026, 12, 18)),
    ("Term 3", date(2027, 1, 4), date(2027, 4, 8)),
)
ACADEMIC_YEAR = "2026-2027"


def seed_terms(apps, schema_editor):
    AcademicTerm = apps.get_model("academics", "AcademicTerm")

    today = date.today()
    active_name = next(
        (name for name, start, end in TERMS if start <= today <= end),
        next(
            (name for name, start, _end in TERMS if start > today),
            TERMS[-1][0],
        ),
    )

    for name, start, end in TERMS:
        AcademicTerm.objects.update_or_create(
            name=name,
            academic_year=ACADEMIC_YEAR,
            defaults={"start_date": start, "end_date": end},
        )

    # Exactly one term is active.  The historical model has no save() of its
    # own, so the flag is set directly; an active term an administrator has
    # already chosen is left alone.
    if not AcademicTerm.objects.filter(is_active=True).exists():
        AcademicTerm.objects.filter(
            name=active_name, academic_year=ACADEMIC_YEAR
        ).update(is_active=True)


def unseed_terms(apps, schema_editor):
    # Terms are referenced by grades and enrollments (on_delete=PROTECT), so a
    # rollback leaves the rows in place rather than failing mid-migrate.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("academics", "0005_academicterm_enrollment_term_grade_term_and_more"),
    ]

    operations = [
        migrations.RunPython(seed_terms, unseed_terms),
    ]
