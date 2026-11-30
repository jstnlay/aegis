"""
The per-term import datasets import cleanly into the term they belong to.

``docs/test-data`` ships one attendance dataset and one grades dataset per
term, alongside the older combined files.  This module uploads them through the
real HTTP API against a freshly seeded school and checks two things the file
names alone cannot: every row stores with no error, and the rows are tagged
with the term the file targets (``seed_qa_dataset``'s calendar:

    Term 1  2026-06-08 .. 2026-09-15
    Term 2  2026-09-16 .. 2026-12-18
    Term 3  2027-01-04 .. 2027-04-08

The seed writes both the ``GradingPeriod`` rows and the ``AcademicTerm`` rows
the import form selects a term from, so the test reads the seeded terms rather
than creating its own; that is the same term a Tester picks in a manual run.
"""

import os
import time
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.academics.models import AcademicTerm, Grade
from apps.attendance.models import AttendanceRecord
from apps.data_import.constants import JobStatus
from apps.data_import.models import ImportJob

DATA = Path(__file__).resolve().parents[4] / "docs" / "test-data"

SECTION_SLUGS = ("bonifacio", "mabini")
#: The same two sections by ``Section.name``.  The files carry the school form
#: ("Grade 8 - Bonifacio"); the importer resolves it to the stored section name.
SECTION_NAMES = ("Bonifacio", "Mabini")
ATTENDANCE_TERM_FILE = "attendance-sf2-term-{number}-{slug}.xlsm"
GRADES_TERM_FILE = "grades-sf9-term-{number}-{slug}.xlsx"

_XLSX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
)
_XLSM_CONTENT_TYPE = "application/vnd.ms-excel.sheet.macroEnabled.12"

#: (term name, term number, start, end) -- the seeded SY 2026-2027 calendar.
SEEDED_TERMS = (
    ("Term 1", 1, date(2026, 6, 8), date(2026, 9, 15)),
    ("Term 2", 2, date(2026, 9, 16), date(2026, 12, 18)),
    ("Term 3", 3, date(2027, 1, 4), date(2027, 4, 8)),
)

#: The recorded school week each per-term attendance file carries.
ATTENDANCE_WEEKS = {
    2: date(2026, 10, 5),
    3: date(2027, 1, 4),
}

#: Rows the generator writes: one section is 25 learners x 5 days (attendance)
#: or 25 learners x 8 learning areas (grades).
ATTENDANCE_ROWS_PER_SECTION = 125
GRADE_ROWS_PER_SECTION = 200
LEARNERS = 50


def _file(name):
    path = DATA / name
    return SimpleUploadedFile(
        name,
        path.read_bytes(),
        content_type=(
            _XLSM_CONTENT_TYPE if name.endswith(".xlsm") else _XLSX_CONTENT_TYPE
        ),
    )


def _totals(jobs):
    """``(processed, errors)`` summed over a dataset's per-section jobs."""
    return (sum(job.processed_rows for job in jobs), sum(job.error_rows for job in jobs))


class TermDatasetsTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        with mock.patch.dict(os.environ, {"QA_SHARED_PASSWORD": "Tmp-Qa-Pass-1"}):
            call_command("provision_qa_accounts", stdout=mock.MagicMock())
        call_command("seed_qa_dataset", stdout=mock.MagicMock())

        # The seed creates the AcademicTerm rows the import form selects a term
        # from, one per grading period; look them up rather than writing a
        # parallel calendar.
        cls.terms = {
            name: AcademicTerm.objects.get(
                name=name, academic_year="2026-2027"
            )
            for name, _number, _start, _end in SEEDED_TERMS
        }

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(
            user=User.objects.get(email="hiscarechristiantanauan1+admin@gmail.com")
        )

    def _upload(self, name, import_type, term=None):
        from apps.data_import import views as views_module

        path = DATA / name
        self.assertTrue(path.exists(), f"missing shipped dataset {name}")
        payload = {"file": _file(name), "import_type": import_type}
        if term is not None:
            payload["term_id"] = str(term.pk)

        # A per-term grades workbook is 200 rows, at ``IMPORT_SYNC_ROW_LIMIT``;
        # lift the limit for the POST so the job runs on this test's own
        # connection instead of a worker's, exactly as
        # ``tests_datasets_pipeline`` does.
        with mock.patch.object(views_module, "IMPORT_SYNC_ROW_LIMIT", 10_000):
            resp = self.client.post(
                "/api/v1/data-import/jobs/", payload, format="multipart"
            )
        self.assertEqual(resp.status_code, 201, resp.data)

        job = ImportJob.objects.get(pk=resp.data["id"])
        deadline = time.monotonic() + 30
        while job.status in (JobStatus.PENDING, JobStatus.PROCESSING):
            self.assertLess(time.monotonic(), deadline, "job never finished")
            time.sleep(0.05)
            job.refresh_from_db()
        return job

    def test_term_2_attendance_lands_in_term_2(self):
        term = self.terms["Term 2"]
        jobs = [
            self._upload(
                ATTENDANCE_TERM_FILE.format(number=2, slug=slug), "attendance", term
            )
            for slug in SECTION_SLUGS
        ]
        self.assertEqual(
            _totals(jobs),
            (2 * ATTENDANCE_ROWS_PER_SECTION, 0),
            [job.error_log for job in jobs],
        )

        monday = ATTENDANCE_WEEKS[2]
        expected_days = {monday + timedelta(days=offset) for offset in range(5)}

        # The seed tags its own three school weeks to Term 2 too, so scope to
        # the week this file records: only the upload can put rows there.
        stored = AttendanceRecord.objects.filter(term=term, date__in=expected_days)
        self.assertEqual(stored.count(), 2 * ATTENDANCE_ROWS_PER_SECTION)
        self.assertEqual(stored.values("student_id").distinct().count(), LEARNERS)

        dates = {record.date for record in stored}
        self.assertEqual(dates, expected_days)
        self.assertTrue(all(monday <= day <= monday + timedelta(days=4) for day in dates))
        self.assertTrue(
            all(day.weekday() < 5 for day in dates), "attendance fell on a weekend"
        )
        self.assertTrue(
            set(stored.values_list("status", flat=True))
            <= {"present", "late", "absent"}
        )

    def test_term_2_and_term_3_grades_store_in_their_terms(self):
        # The seed already holds a grade per learner and subject for every term,
        # so these files update seeded rows.  Clear the tag on the two sections
        # the files carry, so the upload is the only writer that can put it
        # back -- which is what the assertion then proves.
        Grade.objects.filter(
            grading_period__name__in=("Term 2", "Term 3"),
            subject_assignment__section__name__in=SECTION_NAMES,
        ).update(term=None)

        jobs = {}
        for number, term_name in ((2, "Term 2"), (3, "Term 3")):
            for slug in SECTION_SLUGS:
                jobs[(number, slug)] = self._upload(
                    GRADES_TERM_FILE.format(number=number, slug=slug),
                    "grades",
                    self.terms[term_name],
                )

        self.assertEqual(
            _totals(jobs.values()),
            (4 * GRADE_ROWS_PER_SECTION, 0),
            [job.error_log for job in jobs.values()],
        )

        for number, term_name in ((2, "Term 2"), (3, "Term 3")):
            stored = Grade.objects.filter(
                term=self.terms[term_name],
                grading_period__name=term_name,
                subject_assignment__section__name__in=SECTION_NAMES,
            )
            self.assertEqual(stored.count(), 2 * GRADE_ROWS_PER_SECTION)
            self.assertEqual(
                stored.values("student__student_id").distinct().count(), LEARNERS
            )

    def test_term_3_attendance_uploads_in_its_term(self):
        """
        A date ahead of today is not a barrier: Term 3's attendance imports now,
        tagged with Term 3, even though the term has not begun.
        """
        term = self.terms["Term 3"]
        jobs = [
            self._upload(
                ATTENDANCE_TERM_FILE.format(number=3, slug=slug), "attendance", term
            )
            for slug in SECTION_SLUGS
        ]
        self.assertEqual(
            _totals(jobs),
            (2 * ATTENDANCE_ROWS_PER_SECTION, 0),
            [job.error_log for job in jobs],
        )

        monday = ATTENDANCE_WEEKS[3]
        stored = AttendanceRecord.objects.filter(term=term)
        self.assertEqual(stored.count(), 2 * ATTENDANCE_ROWS_PER_SECTION)
        self.assertEqual(stored.values("student_id").distinct().count(), LEARNERS)

        start, end = SEEDED_TERMS[2][2:]
        dates = {record.date for record in stored}
        self.assertEqual(dates, {monday + timedelta(days=offset) for offset in range(5)})
        self.assertTrue(all(start <= day <= end for day in dates))
        self.assertTrue(
            all(day.weekday() < 5 for day in dates), "attendance fell on a weekend"
        )
