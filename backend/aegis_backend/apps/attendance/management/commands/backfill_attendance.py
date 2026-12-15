"""
Fill missing school-day attendance for every active enrollment and term.

The shipped attendance files cover only one sample week per term, so the
monthly trend charts show gaps for the rest of each term. This command creates
a deterministic synthetic record for every missing weekday inside each dated
AcademicTerm, using the enrollment's section and the section's adviser (or
first assigned faculty member) as ``recorded_by``. Existing records are never
changed; re-running the command is a no-op once the calendar is covered.

Usage:
    python manage.py backfill_attendance
"""

import random
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.academics.models import AcademicTerm, Enrollment, SubjectAssignment
from apps.attendance.models import AttendanceRecord

#: Attendance mix matching seed_qa_dataset.
ATTENDANCE_PRESENT_CUTOFF = 0.82
ATTENDANCE_LATE_CUTOFF = 0.90

#: Namespace so statuses stay stable across runs and independent of other seeds.
RANDOM_SEED = "aegis-attendance-backfill"


def _weekdays(start, end):
    day = start
    while day <= end:
        if day.weekday() < 5:
            yield day
        day += timedelta(days=1)


def _status(student_key, day):
    rng = random.Random(f"{RANDOM_SEED}|{student_key}|{day.isoformat()}")
    roll = rng.random()
    if roll < ATTENDANCE_PRESENT_CUTOFF:
        return AttendanceRecord.Status.PRESENT
    if roll < ATTENDANCE_LATE_CUTOFF:
        return AttendanceRecord.Status.LATE
    return AttendanceRecord.Status.ABSENT


class Command(BaseCommand):
    help = (
        "Backfill deterministic synthetic attendance for every missing "
        "weekday in each dated academic term."
    )

    def handle(self, *args, **options):
        terms = AcademicTerm.objects.order_by("start_date", "name")
        total_created = 0
        total_existing = 0

        with transaction.atomic():
            for term in terms:
                if not term.start_date or not term.end_date:
                    self.stdout.write(
                        f"SKIP {term}: term has no start or end date"
                    )
                    continue

                enrollments = (
                    Enrollment.objects.filter(
                        academic_year__name=term.academic_year,
                        is_active=True,
                        section__academic_year__name=term.academic_year,
                    )
                    .select_related("student", "section", "section__adviser")
                    .order_by("student_id", "section__name")
                )

                # One section per learner per year: (student, date) is unique.
                chosen = {}
                for enrollment in enrollments:
                    current = chosen.get(enrollment.student_id)
                    if current is None or (
                        current.section.adviser_id is None
                        and enrollment.section.adviser_id is not None
                    ):
                        chosen[enrollment.student_id] = enrollment

                days = list(_weekdays(term.start_date, term.end_date))
                existing = set(
                    AttendanceRecord.objects.filter(
                        date__gte=term.start_date,
                        date__lte=term.end_date,
                    ).values_list("student_id", "date")
                )

                recorders = {}
                rows = []
                term_existing = 0
                skipped_sections = set()
                for enrollment in chosen.values():
                    section = enrollment.section
                    if section.id not in recorders:
                        recorder = section.adviser
                        if recorder is None:
                            assignment = (
                                SubjectAssignment.objects.filter(
                                    section=section,
                                    academic_year=enrollment.academic_year,
                                )
                                .select_related("faculty")
                                .first()
                            )
                            recorder = assignment.faculty if assignment else None
                        recorders[section.id] = recorder
                    recorder = recorders[section.id]
                    if recorder is None:
                        skipped_sections.add(str(section))
                        continue

                    student = enrollment.student
                    student_key = student.student_id or str(student.pk)
                    for day in days:
                        if (student.pk, day) in existing:
                            term_existing += 1
                            continue
                        rows.append(
                            AttendanceRecord(
                                student=student,
                                section=section,
                                date=day,
                                status=_status(student_key, day),
                                term=term,
                                recorded_by=recorder,
                            )
                        )

                if rows:
                    AttendanceRecord.objects.bulk_create(rows, batch_size=2000)
                total_created += len(rows)
                total_existing += term_existing
                months = sorted({row.date.strftime("%Y-%m") for row in rows})
                self.stdout.write(
                    f"OK   {term}: created={len(rows)} "
                    f"existing={term_existing} students={len(chosen)} "
                    f"months={','.join(months) if months else 'none'}"
                )
                for section in sorted(skipped_sections):
                    self.stdout.write(
                        f"     SKIP {section}: no adviser or assigned faculty"
                    )

        self.stdout.write(
            f"Done: created={total_created} existing={total_existing}"
        )
