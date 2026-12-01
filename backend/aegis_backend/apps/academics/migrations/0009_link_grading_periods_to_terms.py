"""
Tie every grading period to the global term it belongs to, and tag its grades.

``GradingPeriod.academic_term`` was added with the global term feature
(``0005``) but nothing ever filled it: ``0006`` seeded the ``AcademicTerm``
rows on their own, and the client-school seeding created its grading periods
without the link.  ``Grade.save()`` derives a grade's term from that link, so
the CLI import -- whose job carries no term -- wrote grades with ``term``
NULL.  The header term filter then showed nothing for them, and reopening a
term matched none of the rows that were actually finalized.

Two repairs, both idempotent:

* each grading period is linked to the ``AcademicTerm`` of the same name in
  its academic year;
* every untagged grade takes the term of its grading period.

Grading periods without a matching term (a school that still uses quarters)
are left alone: guessing which term a "1st Quarter" belongs to would mis-tag
real records.
"""

from django.db import migrations


def link_terms_and_tag_grades(apps, schema_editor):
    AcademicTerm = apps.get_model("academics", "AcademicTerm")
    GradingPeriod = apps.get_model("academics", "GradingPeriod")
    Grade = apps.get_model("academics", "Grade")

    for period in GradingPeriod.objects.filter(
        academic_term__isnull=True
    ).select_related("academic_year"):
        term = AcademicTerm.objects.filter(
            name=period.name, academic_year=period.academic_year.name
        ).first()
        if term is None:
            continue
        period.academic_term = term
        period.save(update_fields=["academic_term"])

    for period in GradingPeriod.objects.exclude(
        academic_term__isnull=True
    ).iterator():
        Grade.objects.filter(
            grading_period=period, term__isnull=True
        ).update(term_id=period.academic_term_id)


def untag_grades(apps, schema_editor):
    # The term tag is what the dashboards filter by, so a rollback keeps it.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("academics", "0008_seed_client_school"),
    ]

    operations = [
        migrations.RunPython(link_terms_and_tag_grades, untag_grades),
    ]
