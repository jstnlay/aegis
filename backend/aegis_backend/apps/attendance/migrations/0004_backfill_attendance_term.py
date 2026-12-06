"""Backfill the term column on attendance rows written before it existed.

The column was added nullable so the migration could not fail on existing
data. Every record is dated, and the academic terms carry their calendars, so
the tag the model now derives on save can be derived once for the old rows.
Rows outside every term stay null: an arbitrary term would be a guess.
"""

from django.db import migrations


def backfill_terms(apps, schema_editor):
    AttendanceRecord = apps.get_model("attendance", "AttendanceRecord")
    AcademicTerm = apps.get_model("academics", "AcademicTerm")

    terms = [
        term
        for term in AcademicTerm.objects.exclude(start_date=None).exclude(
            end_date=None
        )
    ]
    if not terms:
        return

    pending = list(
        AttendanceRecord.objects.filter(term__isnull=True).only("id", "date")
    )
    for record in pending:
        for term in terms:
            if term.start_date <= record.date <= term.end_date:
                record.term_id = term.id
                break
    if pending:
        AttendanceRecord.objects.bulk_update(pending, ["term"])


def noop(apps, schema_editor):
    """Nothing to reverse: a derived tag is safe to leave in place."""


class Migration(migrations.Migration):
    dependencies = [
        ("attendance", "0003_attendancerecord_term"),
        ("academics", "0009_link_grading_periods_to_terms"),
    ]

    operations = [
        migrations.RunPython(backfill_terms, noop),
    ]
