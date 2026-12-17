"""
End-to-end proof that the client's Electronic Class Record workbooks are
accepted in full.

The school sends one workbook per class at the repository root
(``GRADE-7-LATEST-SEPTEMBER-4-2026.xlsx`` and its siblings).  Each workbook is
a multi-sheet form: a roster, three term summaries and the teacher's remarks.
It is uploaded *as the form it is* -- no CSV side door -- and translated by
``deped_forms`` into the flat rows the importers validate.

Two things make this dataset different from the QA SF2/SF9 workbooks, and
both are proved here:

* the learner is identified by **LRN**, not by the school's own code, so the
  ECR reader and the legacy SF9 reader are told apart by the workbook's
  sheets;
* one workbook carries **several datasets**, so the import type decides which
  one the upload reads.

The file's own contents are asserted, not assumed: the row counts below are
what the September 2026 workbooks hold, and a school file that changes shape
should fail here rather than import half of itself.

Two generated sample sets complete the client data, and both are imported here
too: one SF2 attendance file per class and term
(``generate_client_attendance.py``) and one grades workbook per class for Terms
2 and 3 (``generate_client_grades.py``), since the school's own set stops at
Term 1.
"""

import os
from datetime import date, timedelta
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db.models import Q
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from apps.accounts.models import StudentProfile, User
from apps.academics.models import AcademicTerm, Grade, Section
from apps.attendance.models import AttendanceRecord
from apps.data_import import deped_forms
from apps.data_import.constants import ImportType, JobStatus
from apps.data_import.management.commands import import_client_datasets
from apps.data_import.models import ImportJob

REPO_ROOT = Path(__file__).resolve().parents[4]
CLIENT_WORKBOOKS = {
    7: "GRADE-7-LATEST-SEPTEMBER-4-2026.xlsx",
    8: "GRADE-8-LATEST-SEPTEMBER-4-2026.xlsx",
    9: "GRADE-9-LATEST-SEPTEMBER-4-2026.xlsx",
    10: "GRADE-10-LATEST-SEPTEMBER-4-2026.xlsx",
}

#: The workbook the school sends for each class: (section name, learners on
#: the roster, learners carrying grades, grade rows).
CLIENT_CLASSES = (
    (7, "Timothy", 30, 21, 166),
    (8, "Ephesians", 32, 17, 128),
    (9, "Daniel", 17, 5, 40),
    (10, "Daniel", 18, 10, 79),
)

#: Everything the four workbooks hold: 97 learners, 53 of them with grades,
#: 413 grade rows.
TOTAL_ROSTER = 97
TOTAL_GRADE_ROWS = 413

#: The client attendance samples, generated from the same workbooks'
#: rosters (``docs/client-datasets/generate_client_attendance.py``).  The ECR
#: carries no daily marks, so these are the only attendance the client classes
#: have.  One recorded school week per term, the same weeks the QA files use.
CLIENT_ATTENDANCE_DIR = REPO_ROOT / "docs" / "client-datasets"
ATTENDANCE_FILE = "attendance-sf2-client-grade-{level}-term-{number}.xlsm"
ATTENDANCE_WEEKS = {
    1: date(2026, 9, 7),
    2: date(2026, 10, 5),
    3: date(2027, 1, 4),
}
#: Learners per section on the INPUT DATA roster, the count the generator writes.
CLIENT_ROSTERS = {7: 30, 8: 32, 9: 17, 10: 18}
WEEKDAYS = 5

#: The generated Term 2 and Term 3 grade samples, written from the same
#: workbooks by ``docs/client-datasets/generate_client_grades.py``.  The
#: school's own set stops at Term 1, so these are what make the later terms
#: demoable on the client classes.
CLIENT_GRADES_FILE = "grades-ecr-client-grade-{level}-term-{number}.xlsx"
GENERATED_TERMS = (2, 3)
#: Learners each class's term summaries list: the male block only, the shape
#: the school's own form has.  Eight learning areas per learner.
SUMMARY_LEARNER_COUNTS = {7: 21, 8: 17, 9: 5, 10: 10}
AREA_COUNT = 8
GRADE_ROWS_PER_TERM = {
    level: count * AREA_COUNT for level, count in SUMMARY_LEARNER_COUNTS.items()
}

_XLSX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
)
_XLSM_CONTENT_TYPE = "application/vnd.ms-excel.sheet.macroEnabled.12"


def _workbook(level):
    return REPO_ROOT / CLIENT_WORKBOOKS[level]


class EcrReaderTest(SimpleTestCase):
    """The reader, against the workbooks the school actually sends."""

    def test_the_client_workbooks_are_recognised_as_ecr(self):
        for level in CLIENT_WORKBOOKS:
            workbook = self._open(level)
            self.assertEqual(
                deped_forms.detect(workbook.sheetnames),
                "ecr",
                f"GRADE-{level} is not recognised",
            )

    def test_the_legacy_sf9_template_is_still_an_sf9(self):
        """The ECR rules must not reach the QA workbooks."""
        import openpyxl

        from apps.data_import.tests_deped_forms import DATA, SF9_TEMPLATE

        workbook = openpyxl.load_workbook(
            DATA / SF9_TEMPLATE, read_only=True, data_only=True
        )
        self.assertEqual(deped_forms.detect(workbook.sheetnames), "sf9")

    def test_grade_rows_carry_the_lrn_not_the_name(self):
        for level, section, _roster, _graded, grade_rows in CLIENT_CLASSES:
            workbook = self._open(level)
            _headers, rows = deped_forms.read(workbook, "grades")
            workbook.close()

            self.assertEqual(len(rows), grade_rows, f"GRADE-{level} row count")

            for row in rows:
                self.assertTrue(
                    row["student_id"].isdigit(),
                    f"the learner key must be the LRN: {row['student_id']!r}",
                )
                self.assertEqual(row["section"], f"Grade {level} - {section}")
                self.assertEqual(row["grading_period"], "Term 1")
                self.assertRegex(row["subject_code"], r"^[A-Z]+-\d+$")

    def test_a_learner_without_an_area_has_no_row_for_it(self):
        """Galvez has no Filipino and no English; those rows simply are not there."""
        workbook = self._open(7)
        _headers, rows = deped_forms.read(workbook, "grades")
        workbook.close()

        galvez = [row for row in rows if row["student_id"] == "107718180080"]
        subjects = {row["subject_code"] for row in galvez}
        self.assertNotIn("FIL-7", subjects)
        self.assertNotIn("ENG-7", subjects)
        self.assertIn("SCI-7", subjects)

    def test_a_learner_with_no_grade_at_all_has_no_row(self):
        """Buban is on the Grade 8 roster with no mark in any area."""
        workbook = self._open(8)
        _headers, rows = deped_forms.read(workbook, "grades")
        workbook.close()

        self.assertFalse(
            [row for row in rows if row["student_id"] == "107718170032"],
            "a learner with no mark must not import a row",
        )

    def test_the_roster_carries_every_learner(self):
        for level, section, roster, _graded, _grade_rows in CLIENT_CLASSES:
            workbook = self._open(level)
            _headers, rows = deped_forms.read(workbook, "students")
            workbook.close()

            self.assertEqual(len(rows), roster, f"GRADE-{level} roster size")
            for row in rows:
                self.assertTrue(row["student_id"].isdigit())
                self.assertEqual(row["grade_level"], str(level))
                self.assertEqual(row["section"], section)
                self.assertEqual(row["academic_year"], "2026-2027")
                self.assertTrue(row["first_name"])
                self.assertTrue(row["last_name"])
                self.assertEqual(
                    row["email"], f"{row['student_id']}@students.aegis.local"
                )

    def test_a_name_without_a_comma_is_still_a_learner(self):
        """The Grade 8 roster carries 'Garate. Denisse Maxine D.'."""
        workbook = self._open(8)
        _headers, rows = deped_forms.read(workbook, "students")
        workbook.close()

        garate = [row for row in rows if row["last_name"] == "Garate"]
        self.assertEqual(len(garate), 1, "the learner is on the roster")
        self.assertEqual(garate[0]["first_name"], "Denisse Maxine D.")

    def test_a_name_with_a_stray_comma_keeps_one_name(self):
        """The Grade 8 roster carries 'Mendoza, Marcjoey C,'."""
        workbook = self._open(8)
        _headers, rows = deped_forms.read(workbook, "students")
        workbook.close()

        mendoza = [row for row in rows if row["last_name"] == "Mendoza"]
        self.assertEqual(len(mendoza), 1)
        self.assertEqual(mendoza[0]["first_name"], "Marcjoey C")

    def test_the_teachers_remarks_ride_with_the_grade(self):
        """Grade 7's COMMENT sheet reaches the grade rows of that term."""
        workbook = self._open(7)
        _headers, rows = deped_forms.read(workbook, "grades")
        workbook.close()

        remarked = [row for row in rows if row.get("remarks")]
        self.assertEqual(len(remarked), 166)
        self.assertIn("Nagpapakita", remarked[0]["remarks"])

    def test_a_remark_sheet_laid_out_one_column_left_is_still_read(self):
        """
        Grades 9 and 10 name the learner in column A, not column B.

        The reader located no remark for those two classes while it read the
        name from a fixed column: the name cell it found held the remark, and
        the term columns beside it were empty.
        """
        for level in (9, 10):
            workbook = self._open(level)
            _headers, rows = deped_forms.read(workbook, "grades")
            workbook.close()

            remarked = [row for row in rows if row.get("remarks")]
            self.assertEqual(
                len(remarked),
                len(rows),
                f"every graded row of GRADE-{level} carries the remark",
            )
            self.assertTrue(remarked[0]["remarks"].strip())

    def test_the_generated_terms_carry_their_own_term_only(self):
        """
        The Term 2 and Term 3 samples hold one term each, with remarks.

        A generated file is a copy of the school's workbook with the other two
        summaries cleared: uploading the Term 2 file as a Term 2 job must not
        touch the client's real Term 1 grades.
        """
        for level in CLIENT_WORKBOOKS:
            for number in GENERATED_TERMS:
                workbook = self._open_generated(level, number)
                _headers, rows = deped_forms.read(workbook, "grades")
                workbook.close()

                self.assertEqual(
                    len(rows),
                    GRADE_ROWS_PER_TERM[level],
                    f"GRADE-{level} term {number} row count",
                )
                self.assertEqual(
                    {row["grading_period"] for row in rows}, {f"Term {number}"}
                )
                self.assertEqual(
                    {row["section"] for row in rows},
                    {f"Grade {level} - {CLIENT_CLASSES[level - 7][1]}"},
                )
                for row in rows:
                    self.assertTrue(row["student_id"].isdigit())
                    self.assertTrue(
                        row.get("remarks"), "a generated grade carries a remark"
                    )

    def test_a_workbook_with_no_marks_is_not_read_as_an_attendance_file(self):
        """The ECR carries no daily attendance marks; saying so beats 0 rows."""
        for level in CLIENT_WORKBOOKS:
            workbook = self._open(level)
            with self.assertRaises(deped_forms.DepedFormError) as caught:
                deped_forms.read(workbook, "attendance")
            workbook.close()
            self.assertIn("attendance", caught.exception.message)

    def test_a_workbook_with_no_sessions_is_not_read_as_guidance(self):
        for level in CLIENT_WORKBOOKS:
            workbook = self._open(level)
            with self.assertRaises(deped_forms.DepedFormError) as caught:
                deped_forms.read(workbook, "guidance_records")
            workbook.close()
            self.assertIn("guidance", caught.exception.message)

    # ------------------------------------------------------------------ #

    def _open(self, level):
        import openpyxl

        return openpyxl.load_workbook(_workbook(level), data_only=True)

    def _open_generated(self, level, number):
        import openpyxl

        return openpyxl.load_workbook(
            CLIENT_ATTENDANCE_DIR / CLIENT_GRADES_FILE.format(level=level, number=number),
            data_only=True,
        )


class ClientEcrImportTest(TestCase):
    """The workbooks uploaded through the API, into a freshly seeded school."""

    @classmethod
    def setUpTestData(cls):
        with mock.patch.dict(os.environ, {"QA_SHARED_PASSWORD": "Tmp-Qa-Pass-1"}):
            call_command("provision_qa_accounts", stdout=mock.MagicMock())
            call_command("provision_client_school", stdout=mock.MagicMock())
        call_command("seed_qa_dataset", stdout=mock.MagicMock())

    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.get(email="hiscarechristiantanauan1+admin@gmail.com")
        self.client.force_authenticate(user=self.admin)

    # ------------------------------------------------------------------ #

    def _upload(self, level, import_type, term=None):
        """Upload one client workbook and let the request finish the job."""
        return self._upload_file(_workbook(level), import_type, term)

    def _upload_file(self, path, import_type, term=None):
        """Upload any dataset file; ``term`` tags the rows as the form does."""
        from apps.data_import import views as views_module

        upload = SimpleUploadedFile(
            path.name,
            path.read_bytes(),
            content_type=(
                _XLSM_CONTENT_TYPE if path.suffix == ".xlsm" else _XLSX_CONTENT_TYPE
            ),
        )
        payload = {"file": upload, "import_type": import_type}
        if term is not None:
            payload["term_id"] = str(term.pk)
        # A class's grade workbook is over the 200-row sync limit, and the
        # in-process worker deadlocks a TestCase's transaction.  The queued
        # path is covered by BackgroundImportTest in apps/data_import/tests.py.
        with mock.patch.object(views_module, "IMPORT_SYNC_ROW_LIMIT", 10_000):
            response = self.client.post(
                "/api/v1/data-import/jobs/", payload, format="multipart"
            )
        self.assertEqual(response.status_code, 201, response.data)
        job = ImportJob.objects.get(pk=response.data["id"])
        job.refresh_from_db()
        return job

    def _upload_all(self, import_type, term=None):
        return [self._upload(level, import_type, term) for level in CLIENT_WORKBOOKS]

    def _term_1(self):
        """The academic term the client's own grade workbooks belong to."""
        return AcademicTerm.objects.get(name="Term 1", academic_year="2026-2027")

    def _client_grades(self):
        """Every client grade workbook, tagged with its own term.

        The workbooks are the school's Term 1 set. Leaving the term blank
        tags the job with whatever is active today (Term 2 today), and every
        row is then refused as a term mismatch, so the tests name the term
        the way the import form's selector does.
        """
        return self._upload_all("grades", self._term_1())

    # ------------------------------------------------------------------ #

    def test_the_roster_imports_cleanly(self):
        jobs = self._upload_all("students")

        self.assertEqual(
            [(job.processed_rows, job.error_rows) for job in jobs],
            [(30, 0), (32, 0), (17, 0), (18, 0)],
        )
        self.assertEqual(StudentProfile.objects.filter(section__name="Timothy").count(), 30)

    def test_the_grades_import_cleanly(self):
        """The roster first: a grade resolves its learner through an enrollment."""
        self._upload_all("students")
        jobs = self._client_grades()

        self.assertEqual(
            [(job.processed_rows, job.error_rows) for job in jobs],
            [(166, 0), (128, 0), (40, 0), (79, 0)],
        )
        self.assertEqual(
            Grade.objects.filter(
                subject_assignment__section__name="Timothy"
            ).count(),
            166,
        )

    def test_the_remarks_reach_the_imported_grade(self):
        """The COMMENT sheet is read on the upload path, not only in the reader."""
        self._upload_all("students")
        self._client_grades()

        grade = Grade.objects.get(
            student__student_id="136884180155",
            subject_assignment__subject__code="FIL-7",
        )
        self.assertIn("Nagpapakita", grade.remarks)
        self.assertEqual(grade.score, 87)

    def test_a_learner_is_keyed_by_their_lrn(self):
        self._upload_all("students")
        self._client_grades()

        profile = StudentProfile.objects.get(student_id="136884180155")
        self.assertEqual(profile.user.get_full_name(), "Gabriel Andaya")
        self.assertEqual(profile.section.name, "Timothy")
        self.assertEqual(profile.grade_level.level_number, 7)

    def test_re_uploading_updates_the_record_in_place(self):
        self._upload_all("students")
        self._client_grades()
        before = Grade.objects.count()

        jobs = self._client_grades()

        self.assertEqual(
            [(job.processed_rows, job.error_rows) for job in jobs],
            [(166, 0), (128, 0), (40, 0), (79, 0)],
        )
        self.assertEqual(Grade.objects.count(), before)

    def test_the_client_sections_are_readable_by_the_api(self):
        self._upload_all("students")
        self._client_grades()

        response = self.client.get("/api/v1/academics/sections/")
        self.assertEqual(response.status_code, 200)
        names = {row["name"] for row in response.data["results"]}
        self.assertIn("Timothy", names)
        self.assertIn("Ephesians", names)
        self.assertIn("Daniel", names)

    def test_the_adviser_sees_the_advisees_grades(self):
        """The adviser of a client section reads that section's grades."""
        self._upload_all("students")
        self._client_grades()

        adviser = User.objects.get(email="gerald.gutierrez@hccsi.aegis.local")
        self.client.force_authenticate(user=adviser)

        response = self.client.get("/api/v1/academics/grades/")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["results"])

    def test_the_risk_features_read_the_client_grades(self):
        """The risk engine's features are computed from the client's marks."""
        from datetime import date

        from ai_engine.feature_engine import compute_student_features

        from apps.academics.models import AcademicYear, GradingPeriod

        self._upload_all("students")
        self._client_grades()

        # An imported grade is draft; finalizing is an administrator action.
        Grade.objects.filter(
            subject_assignment__section__name="Timothy"
        ).update(status="finalized")

        academic_year = AcademicYear.objects.get(name="2026-2027")
        # The engine reads the periods that have closed, as the scheduled run does.
        periods = list(
            GradingPeriod.objects.filter(
                academic_year=academic_year, end_date__lte=date.today()
            ).order_by("order")
        )
        profile = StudentProfile.objects.get(student_id="136884180155")

        features = compute_student_features(profile, periods, academic_year)

        self.assertEqual(features["computation_status"], "ready")
        self.assertEqual(float(features["current_term_grade_average"]), 87.0)
        self.assertEqual(float(features["lowest_subject_grade"]), 82.0)
        self.assertEqual(features["weak_subject_count"], 0)

    def test_the_client_grades_export_round_trip(self):
        """The re-importable export of a client class uploads back unchanged."""
        self._upload_all("students")
        self._client_grades()
        section = Section.objects.get(name="Timothy", grade_level__level_number=7)

        response = self.client.get(
            "/api/v1/data-import/exports/grades/",
            {"file_format": "csv", "schema": "reimport", "section": str(section.pk)},
        )
        self.assertEqual(response.status_code, 200)

        lines = [
            line for line in response.content.decode().splitlines() if line.strip()
        ]
        self.assertEqual(len(lines) - 1, 166, "one row per grade")
        self.assertIn("student_id", lines[0])
        self.assertTrue(
            any("136884180155" in line for line in lines[1:]),
            "the learner's own grade is in the export",
        )

        upload = SimpleUploadedFile(
            "timothy-grades.csv",
            response.content,
            content_type="text/csv",
        )
        reimport = self.client.post(
            "/api/v1/data-import/jobs/",
            {
                "file": upload,
                "import_type": "grades",
                "term_id": str(self._term_1().pk),
            },
            format="multipart",
        )
        self.assertEqual(reimport.status_code, 201, reimport.data)
        job = ImportJob.objects.get(pk=reimport.data["id"])
        self.assertEqual(job.error_rows, 0)
        self.assertEqual(job.processed_rows, 166)
        self.assertEqual(
            Grade.objects.filter(
                subject_assignment__section__name="Timothy"
            ).count(),
            166,
            "the round trip updates the same records",
        )

    def test_an_attendance_upload_of_the_workbook_is_refused(self):
        """The workbook carries no attendance; the job says so."""
        response = self.client.post(
            "/api/v1/data-import/jobs/",
            {
                "file": SimpleUploadedFile(
                    CLIENT_WORKBOOKS[7],
                    _workbook(7).read_bytes(),
                    content_type=_XLSX_CONTENT_TYPE,
                ),
                "import_type": "attendance",
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, 201, response.data)
        job = ImportJob.objects.get(pk=response.data["id"])
        self.assertEqual(job.status, JobStatus.FAILED)
        self.assertIn("attendance", job.error_log[0]["message"])

    def test_the_client_attendance_samples_import_cleanly(self):
        """
        The generated SF2 samples give every client class a week per term.

        The ECR workbooks carry no marks, so these samples are the client
        classes' only attendance.  The roster goes first: an attendance row
        resolves its learner through an active enrollment.
        """
        self._upload_all("students")
        terms = {
            name: AcademicTerm.objects.get(name=name, academic_year="2026-2027")
            for name in ("Term 1", "Term 2", "Term 3")
        }
        per_term = sum(CLIENT_ROSTERS.values()) * WEEKDAYS

        for number, term_name in ((1, "Term 1"), (2, "Term 2"), (3, "Term 3")):
            jobs = [
                self._upload_file(
                    CLIENT_ATTENDANCE_DIR
                    / ATTENDANCE_FILE.format(level=level, number=number),
                    "attendance",
                    terms[term_name],
                )
                for level in CLIENT_WORKBOOKS
            ]
            errors = [job.error_log for job in jobs]
            self.assertEqual(
                sum(job.processed_rows for job in jobs), per_term, errors
            )
            self.assertEqual(sum(job.error_rows for job in jobs), 0, errors)

            monday = ATTENDANCE_WEEKS[number]
            days = {monday + timedelta(days=offset) for offset in range(WEEKDAYS)}
            stored = AttendanceRecord.objects.filter(
                term=terms[term_name], date__in=days
            )
            self.assertEqual(stored.count(), per_term)
            self.assertEqual({record.date for record in stored}, days)
            # Every learner was keyed by their LRN, and every row found its
            # section: 97 learners across the four client classes (two are
            # both named Daniel, so the section id, not the name, is the key).
            self.assertEqual(
                stored.values("student_id").distinct().count(), TOTAL_ROSTER
            )
            self.assertEqual(stored.values("section_id").distinct().count(), 4)

        # A named learner's week landed on that learner, in that class.
        andaya = AttendanceRecord.objects.filter(student__student_id="136884180155")
        self.assertEqual(andaya.count(), 3 * WEEKDAYS)
        self.assertEqual({record.section.name for record in andaya}, {"Timothy"})

    def test_the_generated_terms_import_into_their_own_term(self):
        """
        The Term 2 and Term 3 samples land in the term their file is for.

        The client's own workbooks stop at Term 1, so these generated terms are
        what makes the term filter and the analytics trend demoable on the
        client classes.  They are the same workbooks' layout and roster, with
        one summary written and the other two cleared.
        """
        terms = {
            name: AcademicTerm.objects.get(name=name, academic_year="2026-2027")
            for name in ("Term 1", "Term 2", "Term 3")
        }

        # The term selector: the header term the operator picks for each upload
        # is what tags its rows.  Leaving it blank tags the active term (Term 2
        # today), which would misfile the school's own Term 1 set.
        self._upload_all("students")
        self.assertEqual(
            [
                job.error_rows
                for job in (
                    self._upload_file(_workbook(level), "grades", terms["Term 1"])
                    for level in CLIENT_WORKBOOKS
                )
            ],
            [0, 0, 0, 0],
        )

        # Only the client classes: the QA seed writes grades of its own, in the
        # same database and for the same terms.
        client = Q()
        for level, section, *_rest in CLIENT_CLASSES:
            client |= Q(
                subject_assignment__section__name=section,
                subject_assignment__section__grade_level__level_number=level,
            )
        term_1_rows = Grade.objects.filter(client, term=terms["Term 1"]).count()
        self.assertEqual(term_1_rows, TOTAL_GRADE_ROWS)

        for number, term_name in ((2, "Term 2"), (3, "Term 3")):
            jobs = [
                self._upload_file(
                    CLIENT_ATTENDANCE_DIR
                    / CLIENT_GRADES_FILE.format(level=level, number=number),
                    "grades",
                    terms[term_name],
                )
                for level in CLIENT_WORKBOOKS
            ]
            errors = [job.error_log for job in jobs]
            self.assertEqual(
                [job.processed_rows for job in jobs],
                [GRADE_ROWS_PER_TERM[level] for level in CLIENT_WORKBOOKS],
                errors,
            )
            self.assertEqual(sum(job.error_rows for job in jobs), 0, errors)

            stored = Grade.objects.filter(client, term=terms[term_name])
            self.assertEqual(stored.count(), sum(GRADE_ROWS_PER_TERM.values()))
            self.assertEqual(
                set(stored.values_list("grading_period__name", flat=True)),
                {term_name},
                "the file's own term is the only grading period it writes",
            )
            self.assertFalse(
                stored.filter(remarks__isnull=True).exists(),
                "every imported row carries its term's remark",
            )

        # A later term does not re-write the client's real Term 1 grades.
        self.assertEqual(
            Grade.objects.filter(client, grading_period__name="Term 1").count(),
            term_1_rows,
        )
        self.assertEqual(
            set(
                Grade.objects.filter(client).values_list(
                    "grading_period__name", flat=True
                )
            ),
            {"Term 1", "Term 2", "Term 3"},
        )


class ClientDatasetManifestTest(SimpleTestCase):
    """The loader names exactly the 28 shipped client uploads, in load order."""

    def test_the_manifest_is_rosters_then_grades_then_attendance(self):
        entries = import_client_datasets.build_manifest()

        self.assertEqual(len(entries), 28)
        self.assertEqual(
            [entry.import_type for entry in entries],
            ["students"] * 4 + ["grades"] * 12 + ["attendance"] * 12,
        )
        # The roster is a separate upload per class, before any grade or
        # attendance file, because those resolve a learner via enrollment.
        self.assertEqual([entry.level for entry in entries[:4]], [7, 8, 9, 10])
        self.assertEqual(
            [entry.term_name for entry in entries[4:8]], ["Term 1"] * 4
        )
        self.assertEqual(
            [entry.term_name for entry in entries[8:16]], ["Term 2"] * 4 + ["Term 3"] * 4
        )
        self.assertEqual(
            [entry.term_name for entry in entries[16:]],
            ["Term 1"] * 4 + ["Term 2"] * 4 + ["Term 3"] * 4,
        )

    def test_every_manifest_file_exists(self):
        missing = [
            entry.path
            for entry in import_client_datasets.build_manifest()
            if not entry.path.is_file()
        ]
        self.assertEqual(missing, [], "a shipped dataset file is not on disk")


class ClientDatasetLoaderTest(TestCase):
    """`import_client_datasets` loads all 28 uploads into the right term."""

    @classmethod
    def setUpTestData(cls):
        with mock.patch.dict(os.environ, {"QA_SHARED_PASSWORD": "Tmp-Qa-Pass-1"}):
            call_command("provision_qa_accounts", stdout=mock.MagicMock())
        call_command("provision_client_school", stdout=mock.MagicMock())

    def _run(self, *paths):
        """Run the loader with the attendance backfill stubbed.

        The backfill has its own tests; here it would write tens of thousands
        of rows and tell us nothing about file routing, so it is mocked and
        only the call itself is asserted.
        """
        out = StringIO()
        with mock.patch.object(
            import_client_datasets, "call_command"
        ) as backfill:
            call_command("import_client_datasets", *paths, stdout=out)
        return out.getvalue(), backfill

    def _entry(self, label, level, term_name=None):
        for entry in import_client_datasets.build_manifest():
            if (
                entry.label == label
                and entry.level == level
                and entry.term_name == term_name
            ):
                return entry
        raise AssertionError(f"no manifest entry {label} level {level} {term_name}")

    def _term(self, name):
        return AcademicTerm.objects.get(name=name, academic_year="2026-2027")

    def test_the_command_loads_every_dataset_with_no_row_errors(self):
        out, backfill = self._run()

        jobs = list(ImportJob.objects.all())
        self.assertEqual(len(jobs), 28)
        self.assertEqual(
            [job.import_type for job in jobs].count("students"), 4
        )
        self.assertEqual([job.import_type for job in jobs].count("grades"), 12)
        self.assertEqual(
            [job.import_type for job in jobs].count("attendance"), 12
        )
        self.assertEqual(
            [(job.status, job.error_rows) for job in jobs],
            [("completed", 0)] * 28,
        )

        # The client grades land in the term their file names, and only there.
        self.assertEqual(
            Grade.objects.filter(term=self._term("Term 1")).count(),
            TOTAL_GRADE_ROWS,
        )
        for name in ("Term 2", "Term 3"):
            self.assertEqual(
                Grade.objects.filter(term=self._term(name)).count(),
                sum(GRADE_ROWS_PER_TERM.values()),
            )

        # The attendance samples land in their own term, before any backfill.
        for name in ("Term 1", "Term 2", "Term 3"):
            self.assertEqual(
                AttendanceRecord.objects.filter(term=self._term(name)).count(),
                sum(CLIENT_ROSTERS.values()) * WEEKDAYS,
            )

        # Every generated term's rows are tagged with that term's period, so
        # the header-term filter and the analytics trends find them.
        self.assertEqual(
            set(
                Grade.objects.filter(term=self._term("Term 2")).values_list(
                    "grading_period__name", flat=True
                )
            ),
            {"Term 2"},
        )

        self.assertNotIn("SKIP", out)
        self.assertIn("COVERAGE Term 1", out)
        self.assertIn("COVERAGE Term 2", out)
        self.assertIn("COVERAGE Term 3", out)
        self.assertEqual(backfill.call_count, 1)
        self.assertEqual(backfill.call_args.args[0], "backfill_attendance")

    def test_a_finalized_grade_file_is_skipped_not_reimported(self):
        roster = self._entry("roster", 7)
        grade_two = self._entry("grades", 7, "Term 2")

        self._run("--path", str(roster.path), "--path", str(grade_two.path))
        term_two = self._term("Term 2")
        Grade.objects.filter(
            term=term_two,
            subject_assignment__section__grade_level__level_number=7,
        ).update(status=Grade.StatusChoices.FINALIZED)

        before = ImportJob.objects.count()
        out, _backfill = self._run("--path", str(grade_two.path))

        self.assertIn("SKIP", out)
        self.assertIn(grade_two.path.name, out)
        self.assertEqual(ImportJob.objects.count(), before)
        # The finalized rows survive: they are a signed academic record.
        self.assertEqual(
            Grade.objects.filter(
                term=term_two, status=Grade.StatusChoices.FINALIZED
            ).count(),
            GRADE_ROWS_PER_TERM[7],
        )

    def test_another_sections_finalized_grade_does_not_skip_the_client_file(self):
        """
        The deployed database carries the QA seed next to the client data.

        Both have Term 2 grades for grade 7, so a skip test that matched the
        grade level alone skipped the client's own Term 2 workbook before it
        ever loaded. The skip must key on the client section.
        """
        from apps.academics.models import (
            AcademicYear,
            Enrollment,
            GradeLevel,
            GradingPeriod,
            Section,
            Subject,
            SubjectAssignment,
        )
        from apps.accounts.models import FacultyProfile

        roster = self._entry("roster", 7)
        grade_two = self._entry("grades", 7, "Term 2")
        self._run("--path", str(roster.path))

        year = AcademicYear.objects.get(name="2026-2027")
        level = GradeLevel.objects.get(level_number=7)
        qa_section = Section.objects.create(
            name="Rizal", grade_level=level, academic_year=year
        )
        subject = Subject.objects.create(
            name="QA Math", code="QAM-7", grade_level=level
        )
        faculty = FacultyProfile.objects.first()
        assignment = SubjectAssignment.objects.create(
            subject=subject, section=qa_section, academic_year=year, faculty=faculty
        )
        user = User.objects.create_user(
            email="qa.seed.7@test.com", password="pass12345", role="student"
        )
        profile = StudentProfile.objects.create(
            user=user,
            student_id="QASEED7",
            grade_level=level,
            section=qa_section,
            enrollment_date=year.start_date,
        )
        Enrollment.objects.create(
            student=profile,
            section=qa_section,
            academic_year=year,
            date_enrolled=year.start_date,
            is_active=True,
        )
        Grade.objects.create(
            student=profile,
            subject_assignment=assignment,
            grading_period=GradingPeriod.objects.get(
                academic_year=year, name="Term 2"
            ),
            score=90,
            status=Grade.StatusChoices.FINALIZED,
            encoded_by=faculty,
        )

        before = ImportJob.objects.count()
        out, _backfill = self._run("--path", str(grade_two.path))

        self.assertNotIn("SKIP", out)
        self.assertEqual(ImportJob.objects.count(), before + 1)
        job = ImportJob.objects.latest("created_at")
        self.assertEqual(job.status, "completed")
        self.assertEqual(job.error_rows, 0)
        self.assertEqual(job.processed_rows, GRADE_ROWS_PER_TERM[7])

    def test_a_path_outside_the_manifest_is_refused(self):
        outside = REPO_ROOT / "not-a-client-dataset.xlsx"
        with self.assertRaises(CommandError):
            self._run("--path", str(outside))

    def test_an_unknown_uploader_is_refused(self):
        with self.assertRaises(CommandError):
            self._run("--email", "nobody@example.invalid")
